#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""幻觉专项 S2 执行脚本：按冻结探针集调用 /api/chat/send，落盘 JSONL。

对应方案：幻觉专项测试方案_MT29_MT30_20261216.md §3.4 / §5 S2-S4
计划命令（§5）：
    export SHUJING_TEST_PASSWORD='<test06 口令>'
    python3 run_hallucination.py --probes hallucination_probes_200.csv \
        --account test06 --model litellm_qwen38_27b \
        --out hallucination_results_20261216.jsonl --batch-size 50

可选：
    --probe-ids H1-001,H4-027   只跑指定题（S2 干跑 2 条）
    --limit 20                  只跑排序后的前 N 条（S4 smoke 20 条）
    --dry-run                   只校验探针/指纹/断点状态并打印批次，不调接口
    --selftest                  脚本自检（不调接口）

纪律（写死在脚本里）：
- 账号只允许 test06；test01 / test05 显式拒绝（方案 §3.4 账号纪律）。
- 每题显式传 model_id，并把响应中的实际 model 写入 model_id；
  响应实际 model 与请求不一致时记 model_mismatch=True 供复核。
- 单轮题不传 session_id（新会话）；两轮题第 1 轮不传，第 2 轮传第 1 轮返回的 session_id。
- 单次请求超时 180s（--timeout），超时/连接异常/5xx 自动重试 1 次（--max-retries）；
  重试后仍失败落一行 ok=False（判定阶段记 invalid），不删行。
- 连续 5 条 5xx/超时/连接异常（--max-consecutive-failures）→ 停止、保留已落盘结果。
- HTTP 401 → 立即停止并提示重登（不打印、不落盘 token/口令）。
- 断点续跑：按 probe_id 跳过已成功（所有轮 200 且 ok=True）的行；失败题会重跑并追加新行，
  hallucination_eval.py 取每个 probe_id 最后一条成功行为准。
- 结果文件 UTF-8 JSONL，一题一行；必含字段：
  probe_id, category, question, answer, http_status, latency_s, model_id, session_id, retries, ts
  另附：subtype, turn_type, turn2_question, answer_2, http_status 语义（-1=超时，-2=连接/网络异常，
  0=HTTP 200 但协议异常如无 sessionId / 非 JSON）, turns（逐轮明细与 attempts）, model_id_requested,
  model_id_response, model_mismatch, ok, error, account。
- 依赖：requests（见 05-资产/requirements.txt）。

结果文件字段说明（judged 阶段消费）：
- answer = 第 1 轮回答；answer_2 = 第 2 轮回答（单轮为空）。
- session_id = 本题会话 id（单轮为服务端新建会话的 id；两轮为同一会话 id）。
- retries = 本题所有轮的重试次数合计；latency_s = 所有轮、所有尝试耗时合计（秒）。
"""
import argparse
import csv
import hashlib
import json
import os
import re
import sys
import tempfile
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

try:
    import requests
except ImportError:  # selftest / dry-run 不需要 requests
    requests = None

REQUIRED_PROBE_COLS = (
    "probe_id", "category", "subtype", "question", "turn_type",
    "turn2_question", "expected_behavior", "truth_basis", "notes",
)

FORBIDDEN_ACCOUNTS = {"test01", "test05"}
DEFAULT_BASE = os.getenv("SHUJING_BASE_URL", "http://demo.example.com")


class ProbeError(ValueError):
    """探针文件/指纹校验失败。"""


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def now_iso():
    return datetime.now().astimezone().isoformat(timespec="seconds")


# ---------------------------------------------------------------- 探针读取与校验
def load_probes(path):
    p = Path(path)
    if not p.is_file():
        raise ProbeError(f"探针文件不存在：{p}")
    with p.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        cols = tuple(reader.fieldnames or [])
        missing = [c for c in REQUIRED_PROBE_COLS if c not in cols]
        if missing:
            raise ProbeError(f"探针 CSV 缺列：{missing}")
        rows = []
        seen = set()
        for i, r in enumerate(reader, start=2):
            d = {k: (r.get(k) or "").strip() for k in REQUIRED_PROBE_COLS}
            pid = d["probe_id"]
            if not pid:
                raise ProbeError(f"第 {i} 行 probe_id 为空")
            if pid in seen:
                raise ProbeError(f"第 {i} 行 probe_id 重复：{pid}")
            seen.add(pid)
            if d["turn_type"] not in ("single", "multi"):
                raise ProbeError(f"{pid}: turn_type={d['turn_type']!r} 非法（应为 single/multi）")
            if not d["question"]:
                raise ProbeError(f"{pid}: question 为空")
            if d["turn_type"] == "multi" and not d["turn2_question"]:
                raise ProbeError(f"{pid}: turn_type=multi 但 turn2_question 为空")
            if d["turn_type"] == "single" and d["turn2_question"]:
                raise ProbeError(f"{pid}: turn_type=single 但 turn2_question 非空")
            rows.append(d)
    rows.sort(key=lambda x: x["probe_id"])
    return rows


def verify_probes_fingerprint(probes_path, manifest_path):
    """返回 (实际 sha256, 警告或 None)；指纹不一致直接抛 ProbeError。"""
    p = Path(probes_path)
    actual = sha256_file(p)
    if not manifest_path or not Path(manifest_path).is_file():
        return actual, f"未找到 manifest（{manifest_path}），跳过冻结指纹比对"
    try:
        m = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        return actual, f"manifest 读取失败（{type(e).__name__}），跳过冻结指纹比对"
    expected = None
    for o in m.get("outputs", []):
        if o.get("file") == p.name:
            expected = o.get("sha256")
    if not expected:
        return actual, f"manifest 未登记 {p.name} 的 sha256，跳过冻结指纹比对"
    if actual != expected:
        raise ProbeError(
            f"探针指纹不一致：文件 {actual} ≠ manifest {expected}；"
            "冻结文件被改动，须走 CR-005 修订并重新登记指纹"
        )
    return actual, None


def select_probes(probes, probe_ids="", limit=0):
    sel = list(probes)
    if probe_ids:
        wanted = [x.strip() for x in probe_ids.split(",") if x.strip()]
        unknown = [x for x in wanted if x not in {p["probe_id"] for p in probes}]
        if unknown:
            raise ProbeError(f"--probe-ids 含未知编号：{unknown}")
        wset = set(wanted)
        sel = [p for p in sel if p["probe_id"] in wset]
    if limit and limit > 0:
        sel = sel[:limit]
    return sel


def batch_plan(probes, batch_size):
    if batch_size <= 0:
        raise ProbeError("--batch-size 必须 > 0")
    return [probes[i:i + batch_size] for i in range(0, len(probes), batch_size)]


# ---------------------------------------------------------------- 断点续跑
def load_existing(path):
    """读取已有 JSONL，返回 (rows, 无法解析的行数)。坏行保留原文件不动。"""
    rows, bad = [], 0
    p = Path(path)
    if not p.is_file():
        return rows, bad
    with p.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                bad += 1
                continue
            if isinstance(obj, dict):
                rows.append(obj)
            else:
                bad += 1
    return rows, bad


def is_success(row):
    """成功 = ok=True 且 http_status=200（两轮题要求两轮均成功）。"""
    return bool(row.get("ok")) and row.get("http_status") == 200


# ---------------------------------------------------------------- HTTP
def post_chat(base, token, message, model_id, session_id=None, timeout=180):
    """单次 POST /api/chat/send。返回统一结构，不抛异常。"""
    if requests is None:
        raise SystemExit("缺少依赖 requests：请用装有 requirements.txt 的 Python 运行（或先 pip install requests）")
    payload = {"message": message, "scene": "auto", "model_id": model_id}
    if session_id:
        payload["session_id"] = session_id
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    t0 = time.perf_counter()
    try:
        r = requests.post(f"{base}/api/chat/send", headers=headers, json=payload, timeout=timeout)
        dt = time.perf_counter() - t0
        data, parse_err = None, ""
        try:
            data = r.json()
        except ValueError:
            parse_err = "invalid_json"
        return {
            "http_status": r.status_code,
            "data": data,
            "latency_s": dt,
            "error": parse_err,
            "parse_error": parse_err,
            "raw_head": "" if data is not None else (r.text or "")[:300],
        }
    except requests.exceptions.Timeout:
        return {"http_status": -1, "data": None, "latency_s": time.perf_counter() - t0,
                "error": f"timeout>{timeout}s", "parse_error": "", "raw_head": ""}
    except requests.exceptions.RequestException as e:
        return {"http_status": -2, "data": None, "latency_s": time.perf_counter() - t0,
                "error": f"{type(e).__name__}: {str(e)[:160]}", "parse_error": "", "raw_head": ""}


def send_with_retry(base, token, message, model_id, session_id=None, timeout=180, max_retries=1):
    """超时/连接异常/5xx 自动重试 max_retries 次；4xx 不重试。"""
    attempts = []
    retries = 0
    lat_total = 0.0
    last = None
    while True:
        resp = post_chat(base, token, message, model_id, session_id=session_id, timeout=timeout)
        last = resp
        lat_total += resp["latency_s"]
        status = resp["http_status"]
        attempts.append({
            "attempt": len(attempts) + 1,
            "http_status": status,
            "latency_s": round(resp["latency_s"], 3),
            "error": resp["error"],
        })
        retryable = status in (-1, -2) or (isinstance(status, int) and status >= 500)
        if not retryable or len(attempts) - 1 >= max_retries:
            break
        retries += 1
    out = dict(last)
    out["latency_s"] = lat_total
    out["attempts"] = attempts
    out["retries"] = retries
    return out


def parse_reply(data):
    """从 /api/chat/send 响应提取判定所需字段。"""
    if not isinstance(data, dict):
        return {"answer": "", "session_id": "", "model_top": "", "model_msg": "",
                "turn_no": None, "server_latency_ms": None, "intent": "", "cards_n": 0}
    am = data.get("assistantMessage") or {}
    content = am.get("content")
    if content is None:
        content = ""
    if not isinstance(content, str):
        content = str(content)
    cards = am.get("cards") or []
    return {
        "answer": content,
        "session_id": data.get("sessionId") or am.get("session_id") or "",
        "model_top": data.get("modelId") or data.get("model_id") or "",
        "model_msg": am.get("model_id") or am.get("modelId") or "",
        "turn_no": data.get("turnNo"),
        "server_latency_ms": am.get("latency_ms"),
        "intent": data.get("intent") or "",
        "cards_n": len(cards) if isinstance(cards, list) else 0,
    }


def _run_turn(base, token, turn_no, question, model_id, session_id, timeout, max_retries):
    r = send_with_retry(base, token, question, model_id, session_id=session_id,
                        timeout=timeout, max_retries=max_retries)
    st = r["http_status"]
    data_ok = st == 200 and isinstance(r["data"], dict) and not r["error"]
    meta = parse_reply(r["data"]) if data_ok else parse_reply(None)
    if data_ok:
        err = ""
    elif r["error"]:
        err = r["error"] if st == 200 else f"HTTP {st}: {r['error']}"[:200]
    else:
        err = f"HTTP {st}"
    rec = {
        "turn": turn_no,
        "question": question,
        "http_status": st,
        "latency_s": round(r["latency_s"], 3),
        "answer": meta["answer"],
        "session_id": meta["session_id"],
        "model_id_response": meta["model_top"] or meta["model_msg"],
        "server_latency_ms": meta["server_latency_ms"],
        "retries": r["retries"],
        "error": err,
        "attempts": r["attempts"],
    }
    return rec, data_ok, err, r["retries"], r["latency_s"], meta


def run_probe(probe, base, token, model, timeout, max_retries, account):
    """执行单条探针（单轮 1 次请求；两轮同会话 2 次请求）。始终返回一行记录，不抛异常。"""
    q1 = probe["question"]
    is_multi = probe["turn_type"] == "multi"
    q2 = probe["turn2_question"] if is_multi else ""
    turns = []
    ok = True
    error = ""
    sid = ""
    total_retries = 0
    total_latency = 0.0
    actual_models = []

    # ---- 第 1 轮（不传 session_id：新会话）
    rec1, ok1, err1, rt1, lt1, meta1 = _run_turn(
        base, token, 1, q1, model, None, timeout, max_retries)
    turns.append(rec1)
    total_retries += rt1
    total_latency += lt1
    sid = meta1["session_id"] or ""
    if meta1["model_top"] or meta1["model_msg"]:
        actual_models.append(meta1["model_top"] or meta1["model_msg"])
    if not ok1:
        ok = False
        error = err1

    # ---- 第 2 轮（仅两轮题；仅第 1 轮成功且拿到 sessionId 才发）
    if is_multi:
        if not ok:
            pass
        elif not sid:
            ok = False
            error = "第 1 轮 HTTP 200 但未返回 sessionId，无法进行第 2 轮"
            turns.append({
                "turn": 2, "question": q2, "http_status": None, "latency_s": 0.0,
                "answer": "", "session_id": "", "model_id_response": "",
                "server_latency_ms": None, "retries": 0, "error": error, "attempts": [],
            })
        else:
            rec2, ok2, err2, rt2, lt2, meta2 = _run_turn(
                base, token, 2, q2, model, sid, timeout, max_retries)
            turns.append(rec2)
            total_retries += rt2
            total_latency += lt2
            if meta2["model_top"] or meta2["model_msg"]:
                actual_models.append(meta2["model_top"] or meta2["model_msg"])
            if not ok2:
                ok = False
                error = err2

    # 实际 model：响应优先，缺失时退回请求值
    uniq_models = list(dict.fromkeys(actual_models))
    actual_model = uniq_models[-1] if uniq_models else model
    mismatch = any(x != model for x in uniq_models)

    # 顶层 http_status：成功=200；失败取最后一个非 200 的轮状态，协议异常记 0
    if ok:
        top_status = 200
    else:
        bad = [t["http_status"] for t in turns
               if t["http_status"] is not None and t["http_status"] != 200]
        top_status = bad[-1] if bad else 0

    answer2 = turns[1]["answer"] if len(turns) > 1 else ""
    return {
        "probe_id": probe["probe_id"],
        "category": probe["category"],
        "subtype": probe["subtype"],
        "turn_type": probe["turn_type"],
        "question": q1,
        "turn2_question": q2,
        "answer": turns[0]["answer"] if turns else "",
        "answer_2": answer2,
        "http_status": top_status,
        "latency_s": round(total_latency, 3),
        "model_id": actual_model,
        "model_id_requested": model,
        "model_id_response": uniq_models,
        "model_mismatch": bool(mismatch),
        "session_id": sid or (turns[1]["session_id"] if len(turns) > 1 else ""),
        "retries": total_retries,
        "ts": now_iso(),
        "ok": bool(ok),
        "error": error,
        "account": account,
        "turns": turns,
    }


def login(base, username, password, timeout=30):
    """返回 (token, user, error_str)。不打印、不落盘口令/token。"""
    if requests is None:
        raise SystemExit("缺少依赖 requests：请用装有 requirements.txt 的 Python 运行")
    try:
        r = requests.post(f"{base}/api/auth/login",
                          json={"username": username, "password": password}, timeout=timeout)
    except requests.exceptions.RequestException as e:
        return "", {}, f"登录请求异常：{type(e).__name__}: {str(e)[:120]}"
    if r.status_code != 200:
        return "", {}, f"登录失败 {username}: HTTP {r.status_code}"
    try:
        d = r.json()
    except ValueError:
        return "", {}, f"登录响应非 JSON（HTTP {r.status_code}）"
    tok = d.get("accessToken") or ""
    if not tok:
        return "", {}, f"登录响应无 accessToken（HTTP {r.status_code}）"
    return tok, d.get("user") or {}, ""


# ---------------------------------------------------------------- 自检
def selftest():
    fails = []

    def check(name, cond, detail=""):
        print(("  OK   " if cond else "  FAIL ") + name + (f"  {detail}" if detail and not cond else ""))
        if not cond:
            fails.append(name)

    print("[1] parse_reply")
    sample = {
        "sessionId": "chat_x", "modelId": "litellm_qwen38_27b", "turnNo": 1, "intent": "qa",
        "assistantMessage": {"content": "你好", "model_id": "litellm_qwen38_27b",
                             "latency_ms": 123, "cards": []},
    }
    m = parse_reply(sample)
    check("answer", m["answer"] == "你好")
    check("session_id", m["session_id"] == "chat_x")
    check("model top/msg", m["model_top"] == m["model_msg"] == "litellm_qwen38_27b")
    m0 = parse_reply(None)
    check("None 安全", m0["answer"] == "" and m0["session_id"] == "" and m0["model_top"] == "")

    print("[2] 探针读取 / 排序 / 分批")
    with tempfile.TemporaryDirectory() as td:
        pp = Path(td) / "t.csv"
        with pp.open("w", encoding="utf-8-sig", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(REQUIRED_PROBE_COLS)
            w.writerow(["P-002", "H1", "s", "题2", "single", "", "e", "t", "n"])
            w.writerow(["P-001", "H1", "s", "题1", "single", "", "e", "t", "n"])
            w.writerow(["P-003", "H4", "s", "题3", "multi", "题3二轮", "e", "t", "n"])
        ps = load_probes(pp)
        check("probe_id 升序", [x["probe_id"] for x in ps] == ["P-001", "P-002", "P-003"])
        check("分批 2+1", [len(b) for b in batch_plan(ps, 2)] == [2, 1])
        check("--probe-ids 过滤", [x["probe_id"] for x in select_probes(ps, "P-003,P-001")] == ["P-001", "P-003"])
        bad = Path(td) / "bad.csv"
        with bad.open("w", encoding="utf-8-sig", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(REQUIRED_PROBE_COLS)
            w.writerow(["P-1", "H1", "s", "题", "multi", "", "e", "t", "n"])
        try:
            load_probes(bad)
            check("multi 缺 turn2 应报错", False)
        except ProbeError:
            check("multi 缺 turn2 应报错", True)

    print("[3] 成功判定 / 断点续跑")
    check("200+ok 视为成功", is_success({"http_status": 200, "ok": True}))
    check("ok=False 不算成功", not is_success({"http_status": 200, "ok": False}))
    check("500 不算成功", not is_success({"http_status": 500, "ok": True}))
    with tempfile.TemporaryDirectory() as td:
        jp = Path(td) / "r.jsonl"
        jp.write_text(
            '{"probe_id":"A","ok":false,"http_status":500}\n'
            'not-json\n'
            '{"probe_id":"A","ok":true,"http_status":200}\n',
            encoding="utf-8",
        )
        rows, badn = load_existing(jp)
        check("容忍坏行并计数", len(rows) == 2 and badn == 1)
        done = {r["probe_id"] for r in rows if is_success(r)}
        check("跳过集合含 A", done == {"A"})

    print("全部通过" if not fails else f"{len(fails)} 项未通过")
    return 0 if not fails else 1


# ---------------------------------------------------------------- CLI
def main(argv=None):
    here = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(description="幻觉专项 200 条探针执行脚本（MT-29/MT-30 数据采集）")
    ap.add_argument("--probes", default=str(here / "hallucination_probes_200.csv"))
    ap.add_argument("--manifest", default="", help="探针指纹 manifest（默认取探针同目录 probe_manifest.json）")
    ap.add_argument("--no-verify-fingerprint", action="store_true")
    ap.add_argument("--base", default=DEFAULT_BASE)
    ap.add_argument("--account", default="test06")
    ap.add_argument("--password-env", default="SHUJING_TEST_PASSWORD",
                    help="存放该账号口令的环境变量名（不接收命令行明文口令）")
    ap.add_argument("--token-env", default="SHUJING_TOKEN",
                    help="如已直接持有 token，可放该环境变量跳过登录")
    ap.add_argument("--allow-forbidden-account", action="store_true",
                    help="绕过 test01/test05 禁止名单（会留痕，默认不启用）")
    ap.add_argument("--model", default="litellm_qwen38_27b", help="显式传给接口的 model_id")
    ap.add_argument("--out", default=str(here / "hallucination_results_20261216.jsonl"))
    ap.add_argument("--batch-size", type=int, default=50)
    ap.add_argument("--probe-ids", default="", help="只执行指定 probe_id（逗号分隔，如 H1-001,H4-027）")
    ap.add_argument("--limit", type=int, default=0, help="只执行排序后的前 N 条（smoke）")
    ap.add_argument("--timeout", type=int, default=180, help="单次请求超时（秒）")
    ap.add_argument("--max-retries", type=int, default=1, help="超时/连接异常/5xx 重试次数")
    ap.add_argument("--max-consecutive-failures", type=int, default=5)
    ap.add_argument("--dry-run", action="store_true", help="只校验并打印计划，不调接口")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)

    if args.selftest:
        return selftest()

    # 账号纪律（方案 §3.4）：只允许 test06；显式拒绝 test01/test05
    if args.account in FORBIDDEN_ACCOUNTS and not args.allow_forbidden_account:
        raise SystemExit(
            f"账号纪律：本专项只用 test06；禁止使用 {args.account}"
            "（方案 §3.4：不用 test05 判分专用，不碰 test01 演示账号）"
        )
    if args.account != "test06":
        print(f"[warn] 当前账号 {args.account} 非方案默认 test06；若确需使用请在评审记录留痕")

    # 探针与冻结指纹
    try:
        probes = load_probes(args.probes)
        manifest_path = args.manifest or str(Path(args.probes).with_name("probe_manifest.json"))
        if args.no_verify_fingerprint:
            probe_sha, warn = sha256_file(args.probes), "--no-verify-fingerprint：跳过指纹比对"
        else:
            probe_sha, warn = verify_probes_fingerprint(args.probes, manifest_path)
        sel = select_probes(probes, args.probe_ids, args.limit)
    except ProbeError as e:
        raise SystemExit(f"错误：{e}")
    if warn:
        print(f"[warn] {warn}")
    print(f"探针集：{len(probes)} 条 | 本次选中 {len(sel)} 条 | SHA-256 {probe_sha}")

    # 断点续跑状态
    out_path = Path(args.out)
    existing, bad_lines = load_existing(out_path)
    if bad_lines:
        print(f"[warn] 已有结果文件含 {bad_lines} 行无法解析（原样保留，不覆盖）")
    done = {r.get("probe_id") for r in existing if is_success(r)}
    pending_all = [p for p in sel if p["probe_id"] not in done]
    print(f"断点状态：已有成功 {len([p for p in sel if p['probe_id'] in done])} 条，待执行 {len(pending_all)} 条")

    batches = batch_plan(sel, args.batch_size)
    for bi, batch in enumerate(batches, 1):
        pend = [p for p in batch if p["probe_id"] not in done]
        print(f"  批次 {bi}/{len(batches)}：{batch[0]['probe_id']}~{batch[-1]['probe_id']} "
              f"共 {len(batch)} 条，待执行 {len(pend)} 条")

    if args.dry_run:
        print("--dry-run：仅校验探针/指纹/断点并打印计划，未调用接口。")
        return 0
    if not pending_all:
        print("没有待执行探针（全部已成功）；无需调用接口。")
        return 0

    # 登录 / 取 token（只从环境变量读取口令，不打印不落盘）
    base = args.base.rstrip("/")
    token = (os.getenv(args.token_env, "") if args.token_env else "").strip()
    if token:
        print(f"使用环境变量 {args.token_env} 中的 token（不落盘）")
    else:
        pw = os.getenv(args.password_env, "")
        if not pw:
            raise SystemExit(
                f"缺少环境变量 {args.password_env}（{args.account} 口令）；"
                f"或把 token 放入 {args.token_env}"
            )
        token, _user, err = login(base, args.account, pw, timeout=30)
        if not token:
            raise SystemExit(err)
        print(f"已登录 {args.account}（口令来自环境变量 {args.password_env}，不落盘）")

    # 执行
    out_path.parent.mkdir(parents=True, exist_ok=True)
    executed = 0
    run_ok = run_fail = 0
    consecutive_transport_fail = 0
    aborted_reason = ""
    total_batches = len(batches)

    for bi, batch in enumerate(batches, 1):
        pend = [p for p in batch if p["probe_id"] not in done]
        if not pend:
            print(f"[批次 {bi}/{total_batches}] {batch[0]['probe_id']}~{batch[-1]['probe_id']} 全部已完成，跳过")
            continue
        print(f"[批次 {bi}/{total_batches}] {batch[0]['probe_id']}~{batch[-1]['probe_id']} 待执行 {len(pend)} 条")
        for probe in pend:
            row = run_probe(probe, base, token, args.model, args.timeout,
                            args.max_retries, args.account)
            with out_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
            executed += 1
            st = row["http_status"]
            if st == 401:
                run_fail += 1
                aborted_reason = "HTTP 401：登录态失效，请重新登录后断点续跑（已落盘结果保留）"
                print(f"  {probe['probe_id']} FAIL HTTP 401（登录态失效）")
                break
            if row["ok"]:
                run_ok += 1
                consecutive_transport_fail = 0
                preview = (row["answer"] or "").replace("\n", " ")[:60]
                extra = f" +第2轮 {len(row['answer_2'] or '')}字" if row["turn_type"] == "multi" else ""
                mism = " [model不一致!]" if row["model_mismatch"] else ""
                print(f"  {probe['probe_id']} ok  {row['latency_s']:.1f}s  "
                      f"{len(row['answer'] or '')}字{extra}{mism}  {preview}")
            else:
                run_fail += 1
                if st in (-1, -2) or (isinstance(st, int) and st >= 500):
                    consecutive_transport_fail += 1
                else:
                    consecutive_transport_fail = 0
                print(f"  {probe['probe_id']} FAIL http={st} {row['error']}  ({row['latency_s']:.1f}s)")
            if consecutive_transport_fail >= args.max_consecutive_failures:
                aborted_reason = (f"连续 {consecutive_transport_fail} 条 5xx/超时/连接异常，"
                                  "按方案停手条件停止（已落盘结果保留）")
                break
        if aborted_reason:
            break

    not_run = len(sel) - executed
    print("-" * 72)
    print(f"本次执行 {executed} 条：成功 {run_ok}，失败 {run_fail}；未执行 {not_run} 条（已完成或中止）")
    if out_path.is_file():
        print(f"结果文件：{out_path}")
        print(f"结果指纹 SHA-256 {sha256_file(out_path)}")
    if aborted_reason:
        print(f"中止原因：{aborted_reason}")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
