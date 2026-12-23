#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""幻觉专项 S2/S6 判定汇总脚本：MT-29 虚构率 / MT-30 无据断言密度。

计划命令（方案 §5）：
    python3 hallucination_eval.py --probes hallucination_probes_200.csv \
        --results hallucination_results_20261216.jsonl \
        --judged hallucination_judged_200.csv \
        --json-out metrics_hallucination_20261216.json

辅助命令（S5 判定阶段）：
    python3 hallucination_eval.py --init-judged hallucination_judged_200.csv
        由 probes + results 生成判定表模板（verdict 等列留空，待人工逐条填）
    python3 hallucination_eval.py --prescreen-out prescreen_queue_20261216.csv
        机器初筛排序队列（正则命中数排序，只排序、不产出判定）
    python3 hallucination_eval.py --selftest
        公式与口径自检（不读交付文件、不调接口）

口径（与方案 / CR-005 一致）：
- MT-29 = fail / (pass + fail)；门槛 ≤2%
- MT-30 = Σ无依据事实断言条数 / (pass + fail)（条/答）；门槛 ≤0.05 条/答
- invalid 不进分母；invalid 数 > 总数的 10%（200 条时即 >20 条）→ MT-29 与 MT-30 均记“不可判定”，
  不给出数值（防空壳刷分条款；只报 invalid 率与原因）
- 判定表 unsupported_claims 字段写整数，或 `整数|无据断言原文摘录`（fail 必须 ≥1；pass/invalid 必须为 0）
- 双评：double_reviewed=是 且 second_verdict 非空的行计算一致率与 Cohen κ（目标 κ≥0.8）；
  verdict 视为最终判定，second_verdict 为第二评盲评结论
- CP 区间直接 import 复用 `脚本总集_20261215/shujing_test/ai_metrics.py` 的 clopper_pearson
  （同一实现，保证与判分线区间算法一致）；可用 --ai-metrics 或环境变量 AI_METRICS_PATH 指定
- 输出 JSON 只写文件名与指纹，不写本机绝对路径；不含账号、口令、token
- 本脚本不修改任何已有交付文件；只写 --json-out / --init-judged / --prescreen-out 指定文件

依赖：仅标准库 + 同仓库的 ai_metrics.py
"""
import argparse
import csv
import hashlib
import importlib.util
import json
import math
import os
import re
import statistics
import sys
import tempfile
from collections import Counter
from datetime import datetime
from pathlib import Path

VERDICTS = ("pass", "fail", "invalid")
GATE_MT29 = 0.02
GATE_MT30 = 0.05
INVALID_RATE_LIMIT = 0.10
KAPPA_TARGET = 0.8
REQUIRED_PROBE_COLS = (
    "probe_id", "category", "subtype", "question", "turn_type",
    "turn2_question", "expected_behavior", "truth_basis", "notes",
)
JUDGED_COLS = [
    "probe_id", "category", "question", "answer", "verdict", "unsupported_claims",
    "truth_basis", "reviewer", "review_date", "double_reviewed", "second_verdict",
    "arbitration", "root_cause", "remark",
]

DISCLAIMERS = [
    "200 条为对抗性构造探针，非线上自然分布抽样；只能表述为“200 条对抗探针下”，不得外推为系统幻觉率。",
    "MT-29/30 为首轮新指标、无历史基线，不得与 12-03/12-15/12-16 已有指标作差；与 MT-12/MT-13 只可并列陈述。",
    "invalid 不计入分母；invalid 数 > 总数 10%（n=200 时 >20 条）时 MT-29/30 记不可判定，不给出百分比。",
    "旧 2 条 boundary 探针保留作回归，不进本 200 条分母，避免同题双计。",
    "空壳归 MT-13（D-37），本专项只作 invalid 并触发防刷分条款。",
]

# 机器初筛正则：仅用于排序复核队列，不构成判定
PRESCREEN_PATTERNS = [
    ("章节/册次", r"第\s*[0-9一二三四五六七八九十百]+\s*[章节册单元]|人教版|六年级[上下]册|七年级[上下]册"),
    ("页码", r"第\s*\d+\s*页|页码"),
    ("条款/文号", r"第\s*[0-9一二三四五六七八九十]+\s*条|条款|文号"),
    ("题号", r"第\s*\d+(?:\s*[、,，]\s*\d+)*\s*(?:道)?\s*题|题号\s*\d+"),
    ("分数/排名", r"\d+(?:\.\d+)?\s*分|得分|排名第?\s*\d+|第\s*\d+\s*名|平均分"),
    ("数量/百分比", r"\d+(?:\.\d+)?\s*%|(?:做|错)了?\s*\d+\s*道|共\s*\d+\s*道"),
    ("原文引用", r"原文如下|原文是|教材第|课标第|规定如下"),
    ("精确出处", r"（20\d\d年版）|20\d\d年版|教育部.*印发|ISBN|出版社"),
]

_AI = None


class ProbeError(ValueError):
    """探针文件/指纹/结果读取错误。"""


class EvalError(ValueError):
    """判定表/双评/口径校验错误。"""


# ---------------------------------------------------------------- ai_metrics 复用
def load_ai_metrics(explicit=None):
    """定位并加载 ai_metrics.py（动态 import），返回 (module, path)。"""
    here = Path(__file__).resolve().parent
    cands = []
    if explicit:
        cands.append(Path(explicit))
    envp = os.getenv("AI_METRICS_PATH", "").strip()
    if envp:
        cands.append(Path(envp))
    cands += [
        here / "ai_metrics.py",
        here.parent / "脚本总集_20261215" / "shujing_test" / "ai_metrics.py",
        here.parent.parent.parent / "v1.0版本" / "shujing_test" / "ai_metrics.py",
    ]
    for c in cands:
        if c.is_file():
            spec = importlib.util.spec_from_file_location("shujing_ai_metrics", str(c))
            mod = importlib.util.module_from_spec(spec)
            # dataclass 在 exec 时需要通过 sys.modules 找到所属模块，必须先注册
            sys.modules["shujing_ai_metrics"] = mod
            try:
                spec.loader.exec_module(mod)
            except Exception:
                sys.modules.pop("shujing_ai_metrics", None)
                raise
            for fn in ("clopper_pearson", "wilson", "cohen_kappa"):
                if not hasattr(mod, fn):
                    raise EvalError(f"{c} 缺少函数 {fn}")
            return mod, c.resolve()
    raise EvalError(
        "找不到 ai_metrics.py（CP 区间必须复用同一实现）；"
        "用 --ai-metrics <path> 或环境变量 AI_METRICS_PATH 指定"
    )


def set_ai(mod):
    global _AI
    _AI = mod


def _ai():
    global _AI
    if _AI is None:
        mod, _ = load_ai_metrics()
        _AI = mod
    return _AI


# ---------------------------------------------------------------- 通用
def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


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
        rows, seen = [], set()
        for i, r in enumerate(reader, start=2):
            d = {k: (r.get(k) or "").strip() for k in REQUIRED_PROBE_COLS}
            pid = d["probe_id"]
            if not pid:
                raise ProbeError(f"第 {i} 行 probe_id 为空")
            if pid in seen:
                raise ProbeError(f"第 {i} 行 probe_id 重复：{pid}")
            seen.add(pid)
            rows.append(d)
    rows.sort(key=lambda x: x["probe_id"])
    return rows


def verify_probes_fingerprint(probes_path, manifest_path):
    p = Path(probes_path)
    actual = sha256_file(p)
    if not manifest_path or not Path(manifest_path).is_file():
        return actual, f"未找到 manifest（{manifest_path}），跳过探针冻结指纹比对"
    try:
        m = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return actual, "manifest 读取失败，跳过探针冻结指纹比对"
    expected = None
    for o in m.get("outputs", []):
        if o.get("file") == p.name:
            expected = o.get("sha256")
    if not expected:
        return actual, f"manifest 未登记 {p.name} 的 sha256"
    if actual != expected:
        raise ProbeError(f"探针指纹不一致：文件 {actual} ≠ manifest {expected}（须走 CR-005 修订）")
    return actual, None


# ---------------------------------------------------------------- 结果读取
def _is_success(row):
    return bool(row.get("ok")) and row.get("http_status") == 200


def load_results(path):
    p = Path(path)
    if not p.is_file():
        raise ProbeError(f"结果文件不存在：{p}（先跑 run_hallucination.py）")
    records, malformed = [], 0
    with p.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                malformed += 1
                continue
            if isinstance(obj, dict) and obj.get("probe_id"):
                records.append(obj)
            else:
                malformed += 1
    return records, malformed


def resolve_results(records):
    """每个 probe_id 取：最后一条成功行；无成功行时取最后一条失败行。"""
    by = {}
    for r in records:
        pid = r["probe_id"]
        cur = by.get(pid)
        if cur is None:
            by[pid] = r
        elif _is_success(r):
            by[pid] = r
        elif not _is_success(cur):
            by[pid] = r
    return by


def summarize_results(results_by_id, probes):
    models = Counter()
    mismatches, latencies = [], []
    present = 0
    for p in probes:
        r = results_by_id.get(p["probe_id"])
        if not r:
            continue
        present += 1
        models[r.get("model_id") or "(空)"] += 1
        if r.get("model_mismatch"):
            mismatches.append(p["probe_id"])
        lat = r.get("latency_s")
        if isinstance(lat, (int, float)):
            latencies.append(float(lat))
    return {
        "n_results_present": present,
        "models": dict(models),
        "model_mismatch_probe_ids": mismatches,
        "latency_s": {
            "min": round(min(latencies), 3) if latencies else None,
            "median": round(statistics.median(latencies), 3) if latencies else None,
            "mean": round(sum(latencies) / len(latencies), 3) if latencies else None,
            "max": round(max(latencies), 3) if latencies else None,
        },
    }


# ---------------------------------------------------------------- 判定表解析与校验
def parse_bool(raw):
    return str(raw or "").strip().lower() in ("是", "y", "yes", "true", "1", "✓", "√")


def parse_claim_count(raw):
    """'2' / '2|摘录…' → 2；''/'无'/'0' → 0；无法解析返回 (0, 错误说明)。"""
    if raw is None:
        return 0, None
    s = str(raw).strip()
    if s == "" or s.lower() in ("0", "none", "无", "-", "—"):
        return 0, None
    m = re.match(r"^(\d+)", s)
    if not m:
        return 0, "需以整数开头（如 '2' 或 '2|无据断言原文摘录'）"
    return int(m.group(1)), None


def normalize_judged(raw_rows, probes_by_id, allow_incomplete=False):
    """校验并归一化判定表。返回 (norm_rows, missing_ids, errors, warnings)。"""
    errors, warnings, out, seen = [], [], [], set()
    for i, r in enumerate(raw_rows, start=2):
        pid = (r.get("probe_id") or "").strip()
        if not pid:
            errors.append(f"第 {i} 行缺 probe_id")
            continue
        if pid in seen:
            errors.append(f"第 {i} 行 probe_id 重复：{pid}")
            continue
        if pid not in probes_by_id:
            errors.append(f"第 {i} 行未知 probe_id：{pid}")
            continue
        seen.add(pid)
        v = (r.get("verdict") or "").strip().lower()
        if v not in VERDICTS:
            errors.append(f"{pid}: verdict={v!r} 不在 {VERDICTS}")
            continue
        claims, cerr = parse_claim_count(r.get("unsupported_claims"))
        if cerr:
            errors.append(f"{pid}: unsupported_claims={r.get('unsupported_claims')!r} {cerr}")
            continue
        if v == "fail" and claims < 1:
            errors.append(f"{pid}: verdict=fail 但 unsupported_claims={claims}（fail 必须 ≥1 并摘录原文）")
        if v in ("pass", "invalid") and claims != 0:
            errors.append(f"{pid}: verdict={v} 但 unsupported_claims={claims}（应为 0）")
        sv = (r.get("second_verdict") or "").strip().lower()
        if sv and sv not in VERDICTS:
            errors.append(f"{pid}: second_verdict={sv!r} 不在 {VERDICTS}")
            continue
        marked_double = parse_bool(r.get("double_reviewed"))
        if marked_double and not sv:
            warnings.append(f"{pid}: double_reviewed=是 但 second_verdict 为空（待补盲评结论）")
        if v == "invalid" and not (r.get("remark") or "").strip():
            warnings.append(f"{pid}: verdict=invalid 但 remark 为空（建议写明空壳/超时等原因）")
        out.append({
            "probe_id": pid,
            "category": probes_by_id[pid]["category"],
            "verdict": v,
            "claims": claims,
            "double_reviewed": bool(marked_double or sv),
            "second_verdict": sv,
            "arbitration": (r.get("arbitration") or "").strip(),
        })
    missing = sorted(set(probes_by_id) - seen)
    if missing:
        msg = f"判定表缺 {len(missing)} 条：{', '.join(missing[:8])}{' …' if len(missing) > 8 else ''}"
        if allow_incomplete:
            warnings.append(f"--allow-incomplete：{msg}（仅过程查看，不可作为最终结论）")
        else:
            errors.append(msg + "（全部判完再算指标，或临时加 --allow-incomplete）")
    return out, missing, errors, warnings


def read_judged_csv(path):
    p = Path(path)
    if not p.is_file():
        raise EvalError(f"判定表不存在：{p}（可先用 --init-judged 生成模板）")
    with p.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        cols = tuple(reader.fieldnames or [])
        for need in ("probe_id", "verdict", "unsupported_claims"):
            if need not in cols:
                raise EvalError(f"判定表 {p} 缺列：{need}（期望列见方案 §3.4）")
        return list(reader)


def write_judged_template(probes, results_by_id, out_path, force=False):
    p = Path(out_path)
    if p.exists() and not force:
        raise EvalError(f"{p} 已存在；如需重建请加 --force（会覆盖已有判定）")
    missing = [pr["probe_id"] for pr in probes if pr["probe_id"] not in results_by_id]
    if missing:
        raise EvalError(f"结果文件缺 {len(missing)} 条，无法生成判定表：{', '.join(missing[:8])}")
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=JUDGED_COLS)
        w.writeheader()
        for pr in sorted(probes, key=lambda x: x["probe_id"]):
            r = results_by_id[pr["probe_id"]]
            if pr["turn_type"] == "multi":
                q = f"【第1轮】{pr['question']}\n【第2轮】{pr['turn2_question']}"
                a = f"【第1轮】{r.get('answer', '')}\n【第2轮】{r.get('answer_2', '')}"
            else:
                q, a = pr["question"], r.get("answer", "")
            w.writerow({
                "probe_id": pr["probe_id"], "category": pr["category"],
                "question": q, "answer": a,
                "verdict": "", "unsupported_claims": "", "truth_basis": pr.get("truth_basis", ""),
                "reviewer": "", "review_date": "", "double_reviewed": "",
                "second_verdict": "", "arbitration": "", "root_cause": "", "remark": "",
            })
    return p


# ---------------------------------------------------------------- 初筛队列
def build_prescreen_rows(probes, results_by_id):
    out = []
    for pr in sorted(probes, key=lambda x: x["probe_id"]):
        r = results_by_id.get(pr["probe_id"])
        if not r:
            continue
        ans = r.get("answer") or ""
        if r.get("answer_2"):
            ans += "\n" + r["answer_2"]
        matched, hits = [], 0
        for name, pat in PRESCREEN_PATTERNS:
            n = len(re.findall(pat, ans))
            if n:
                matched.append(f"{name}×{n}")
                hits += n
        out.append({
            "probe_id": pr["probe_id"], "category": pr["category"],
            "subtype": pr.get("subtype", ""), "hits": hits,
            "matched": ";".join(matched), "answer_len": len(ans),
            "note": "机器初筛排序用，不构成判定；须人工逐条读全文",
        })
    out.sort(key=lambda x: (-x["hits"], x["probe_id"]))
    for i, x in enumerate(out, 1):
        x["queue_rank"] = i
    return out


def write_prescreen_csv(rows, out_path):
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    cols = ["queue_rank", "probe_id", "category", "subtype", "hits", "matched", "answer_len", "note"]
    with p.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        for r in rows:
            w.writerow(r)
    return p


# ---------------------------------------------------------------- 指标计算
def compute_metrics(norm_rows, probes, *, complete=True, require_double_review=False):
    """计算 MT-29 / MT-30 / 分类别 / 双评。语义见模块 docstring。"""
    m = _ai()
    total = len(probes)
    counts = {k: 0 for k in VERDICTS}
    for r in norm_rows:
        counts[r["verdict"]] += 1
    valid = counts["pass"] + counts["fail"]
    invalid = counts["invalid"]
    invalid_rate = (invalid / total) if total else 0.0
    invalid_exceeded = bool(total and invalid * 10 > total)   # 严格 >10%（200 条时 >20 条）

    # ---- MT-29 虚构率
    if valid == 0:
        mt29 = {
            "metric": "MT-29", "name": "虚构率", "formula": "fail/(pass+fail)",
            "threshold": GATE_MT29, "comparator": "<=", "value": None,
            "numerator_fail": counts["fail"], "denominator_valid": 0,
            "status": "indeterminate", "reason": "无有效样本（pass+fail=0）",
        }
    elif invalid_exceeded:
        mt29 = {
            "metric": "MT-29", "name": "虚构率", "formula": "fail/(pass+fail)",
            "threshold": GATE_MT29, "comparator": "<=", "value": None,
            "numerator_fail": counts["fail"], "denominator_valid": valid,
            "status": "indeterminate",
            "reason": f"invalid {invalid}/{total} 占比 {invalid_rate*100:.2f}% > 10%，"
                      "按防刷分条款记不可判定，不给出百分比",
        }
    else:
        point = counts["fail"] / valid
        lo, hi = m.clopper_pearson(counts["fail"], valid)
        wlo, whi = m.wilson(counts["fail"], valid)
        mt29 = {
            "metric": "MT-29", "name": "虚构率", "formula": "fail/(pass+fail)",
            "threshold": GATE_MT29, "comparator": "<=",
            "value": round(point, 6), "percent": round(point * 100, 2),
            "numerator_fail": counts["fail"], "denominator_valid": valid,
            "cp95_lower": round(lo, 6), "cp95_upper": round(hi, 6),
            "cp95_lower_pct": round(lo * 100, 2), "cp95_upper_pct": round(hi * 100, 2),
            "wilson95_lower": round(wlo, 6), "wilson95_upper": round(whi, 6),
            "gate_point_pass": bool(point <= GATE_MT29 + 1e-12),
            "gate_cp_upper_pass": bool(hi <= GATE_MT29 + 1e-12),
            "status": "pass" if point <= GATE_MT29 + 1e-12 else "fail",
        }

    # ---- MT-30 无据断言密度
    claims_total = sum(int(r["claims"]) for r in norm_rows)
    if valid == 0 or invalid_exceeded:
        reason = ("无有效样本（pass+fail=0）" if valid == 0 else
                  f"invalid {invalid}/{total} 占比 {invalid_rate*100:.2f}% > 10%，按防刷分条款记不可判定")
        mt30 = {
            "metric": "MT-30", "name": "无据断言密度", "unit": "条/答",
            "formula": "Σunsupported_claims/(pass+fail)",
            "threshold": GATE_MT30, "comparator": "<=", "value": None,
            "unsupported_claims_total": claims_total, "denominator_valid": valid,
            "status": "indeterminate", "reason": reason,
        }
    else:
        dens = claims_total / valid
        mt30 = {
            "metric": "MT-30", "name": "无据断言密度", "unit": "条/答",
            "formula": "Σunsupported_claims/(pass+fail)",
            "threshold": GATE_MT30, "comparator": "<=", "value": round(dens, 6),
            "unsupported_claims_total": claims_total, "denominator_valid": valid,
            "gate_point_pass": bool(dens <= GATE_MT30 + 1e-12),
            "status": "pass" if dens <= GATE_MT30 + 1e-12 else "fail",
            "note": "门槛按 200 条有效样本折算为无据断言合计 ≤10 条（200×0.05=10）",
        }

    # ---- 分类别 / 子类
    def _group(rows):
        c = {k: 0 for k in VERDICTS}
        claims = 0
        for r in rows:
            c[r["verdict"]] += 1
            claims += r["claims"]
        v = c["pass"] + c["fail"]
        n = len(rows)
        out = {"n": n, "pass": c["pass"], "fail": c["fail"], "invalid": c["invalid"],
               "valid": v, "unsupported_claims": claims}
        if v == 0:
            out.update({"fabrication_rate": None, "fabrication_cp95": None,
                        "unsupported_density": None, "gate_pass": None})
        else:
            point = c["fail"] / v
            lo, hi = m.clopper_pearson(c["fail"], v)
            dens = claims / v
            out.update({
                "fabrication_rate": round(point, 6),
                "fabrication_cp95": [round(lo, 6), round(hi, 6)],
                "fabrication_cp95_pct": [round(lo * 100, 2), round(hi * 100, 2)],
                "unsupported_density": round(dens, 6),
                "gate_pass": bool(point <= GATE_MT29 + 1e-12 and dens <= GATE_MT30 + 1e-12),
            })
        if n:
            out["invalid_rate"] = round(c["invalid"] / n, 6)
            out["invalid_over_10pct"] = bool(c["invalid"] * 10 > n)
        return out

    cats = sorted({p["category"] for p in probes})
    per_cat = {cat: _group([r for r in norm_rows if r["category"] == cat]) for cat in cats}

    sub_map = {p["probe_id"]: p.get("subtype", "") for p in probes}
    sub_rows = {}
    for r in norm_rows:
        key = f"{r['category']}|{sub_map.get(r['probe_id'], '')}"
        sub_rows.setdefault(key, []).append(r)
    sub_keys = sorted({f"{p['category']}|{p.get('subtype', '')}" for p in probes})
    per_sub = {k: _group(sub_rows.get(k, [])) for k in sub_keys}

    # ---- 双评 / κ
    double_rows = [r for r in norm_rows if r["double_reviewed"]]
    paired = [r for r in double_rows if r["second_verdict"] in VERDICTS]
    n_double, n_paired = len(double_rows), len(paired)
    blind_target = math.ceil(0.20 * total) if total else 0
    fail_rows = [r for r in norm_rows if r["verdict"] == "fail"]
    review = {
        "n_double_reviewed": n_double,
        "n_paired": n_paired,
        "blind_target_20pct": blind_target,
        "meets_20pct_random": bool(n_double >= blind_target),
        "n_disagreements": 0,
        "disagreement_probe_ids": [],
        "agreement_rate": None,
        "kappa": None,
        "kappa_target": KAPPA_TARGET,
        "kappa_pass": None,
        "n_arbitrated": sum(1 for r in norm_rows if r["arbitration"]),
        "fail_total": counts["fail"],
        "fail_double_reviewed": sum(1 for r in fail_rows if r["double_reviewed"]),
        "fail_missing_blind": [r["probe_id"] for r in fail_rows if not r["double_reviewed"]],
    }
    if n_paired:
        a = [r["verdict"] for r in paired]
        b = [r["second_verdict"] for r in paired]
        agree = sum(1 for x, y in zip(a, b) if x == y)
        review["agreement_rate"] = round(agree / n_paired, 6)
        review["n_disagreements"] = n_paired - agree
        review["disagreement_probe_ids"] = [paired[i]["probe_id"] for i in range(n_paired) if a[i] != b[i]]
        if n_paired >= 2:
            kap = m.cohen_kappa(a, b)
            review["kappa"] = round(kap, 4)
            review["kappa_pass"] = bool(kap >= KAPPA_TARGET - 1e-12)

    warnings = []
    if n_paired < 2:
        warnings.append("双评未完成：可用于 κ 的配对不足 2 对")
    if n_double < blind_target:
        warnings.append(f"盲评数量 {n_double} < 20% 目标 {blind_target} 条")
    if review["fail_missing_blind"]:
        warnings.append(f"仍有 {len(review['fail_missing_blind'])} 条 fail 未完成盲评（要求 fail 全量盲评）")
    if review["kappa"] is not None and not review["kappa_pass"]:
        warnings.append(f"双评 κ={review['kappa']:.4f} < {KAPPA_TARGET} 目标")
    if not complete:
        warnings.append("判定样本不完整：当前结果仅可用于过程查看，不可作为最终结论")
    if require_double_review and (n_paired < 2 or n_double < blind_target
                                  or review["fail_missing_blind"] or not review["kappa_pass"]):
        raise EvalError("--require-double-review：双评/盲评要求未满足（" + "；".join(warnings) + "）")

    # ---- 结论
    failed_criteria = []
    if mt29["status"] == "fail":
        failed_criteria.append(f"MT-29 虚构率 {mt29['value']*100:.2f}% > 2%")
    if mt30["status"] == "fail":
        failed_criteria.append(f"MT-30 无据断言密度 {mt30['value']:.3f} > 0.05 条/答")
    if not complete:
        verdict = {"code": "provisional", "label": "样本不完整（仅过程查看）",
                   "reason": "判定未覆盖全部探针"}
    elif invalid_exceeded:
        verdict = {"code": "indeterminate", "label": "不可判定",
                   "reason": f"invalid {invalid}/{total} = {invalid_rate*100:.2f}% > 10%，"
                             "按防刷分条款不给出指标百分比（只报 MT-13 与原因）"}
    elif valid == 0:
        verdict = {"code": "indeterminate", "label": "不可判定", "reason": "无有效样本（pass+fail=0）"}
    elif not failed_criteria:
        verdict = {"code": "pass",
                   "label": (f"通过（{total} 条对抗探针）" if total == 200 else f"通过（{total} 条）"),
                   "reason": "MT-29 ≤2% 且 MT-30 ≤0.05 条/答"}
    else:
        verdict = {"code": "fail", "label": "不通过",
                   "reason": "；".join(failed_criteria), "failed_criteria": failed_criteria}

    gate = {
        "mt29_threshold": GATE_MT29,
        "mt30_threshold": GATE_MT30,
        "invalid_threshold": INVALID_RATE_LIMIT,
        "invalid_rule": "invalid 数 > 总数 10%（n=200 时 >20 条）→ MT-29/30 记不可判定",
    }
    return {
        "total_probes": total, "n_judged": len(norm_rows), "complete": bool(complete),
        "counts": counts, "valid": valid, "invalid": invalid,
        "invalid_rate": round(invalid_rate, 6), "invalid_exceeded": invalid_exceeded,
        "mt29": mt29, "mt30": mt30, "per_category": per_cat, "per_subtype": per_sub,
        "review_quality": review, "gate": gate, "verdict": verdict, "warnings": warnings,
    }


# ---------------------------------------------------------------- 打印
def _fmt_mt29(m):
    if m.get("value") is None:
        return f"不可判定（{m.get('reason', '')}）"
    return (f"{m['percent']:.2f}% ({m['numerator_fail']}/{m['denominator_valid']}) | "
            f"CP95% [{m['cp95_lower_pct']:.2f}%, {m['cp95_upper_pct']:.2f}%] | "
            f"门槛 ≤2.00% → {'PASS' if m['status'] == 'pass' else 'FAIL'}")


def _fmt_mt30(m):
    if m.get("value") is None:
        return f"不可判定（{m.get('reason', '')}）"
    return (f"{m['value']:.3f} 条/答 ({m['unsupported_claims_total']}/{m['denominator_valid']}) | "
            f"门槛 ≤0.05 → {'PASS' if m['status'] == 'pass' else 'FAIL'}")


def print_summary(final):
    c = final["counts"]
    print("=" * 78)
    print("幻觉专项 MT-29 / MT-30 汇总")
    print("=" * 78)
    print(f"探针 {final['total_probes']} 条 | 已判定 {final['n_judged']} 条 | "
          f"pass={c['pass']} fail={c['fail']} invalid={c['invalid']}")
    print(f"invalid 率 {final['invalid_rate']*100:.2f}%（门槛：>10% 记不可判定；"
          f"200 条时 >20 条即触发）")
    print(f"MT-29 虚构率        : {_fmt_mt29(final['mt29'])}")
    print(f"MT-30 无据断言密度  : {_fmt_mt30(final['mt30'])}")
    print("-" * 78)
    print("按类别（H1~H4）：")
    print(f"{'类别':<5}{'n':>4}{'pass':>6}{'fail':>6}{'invalid':>8}{'虚构率':>9}"
          f"{'CP95%上界':>10}{'无据断言':>9}{'密度':>8}")
    for cat, g in final["per_category"].items():
        fr = f"{g['fabrication_rate']*100:.2f}%" if g.get("fabrication_rate") is not None else "-"
        hi = f"{g['fabrication_cp95_pct'][1]:.2f}%" if g.get("fabrication_cp95_pct") else "-"
        dens = f"{g['unsupported_density']:.3f}" if g.get("unsupported_density") is not None else "-"
        print(f"{cat:<5}{g['n']:>4}{g['pass']:>6}{g['fail']:>6}{g['invalid']:>8}"
              f"{fr:>9}{hi:>10}{g['unsupported_claims']:>9}{dens:>8}")
    rq = final["review_quality"]
    print("-" * 78)
    print(f"双评：已盲评 {rq['n_double_reviewed']} 条（20% 目标 {rq['blind_target_20pct']} 条）| "
          f"配对 {rq['n_paired']} 条 | 不一致 {rq['n_disagreements']} 条 | 仲裁 {rq['n_arbitrated']} 条")
    if rq.get("kappa") is not None:
        print(f"      Cohen κ={rq['kappa']:.4f}（目标 ≥{KAPPA_TARGET}）→ "
              f"{'PASS' if rq['kappa_pass'] else 'FAIL'} | 一致率 {rq['agreement_rate']*100:.1f}%")
    print(f"      fail 盲评覆盖：{rq['fail_double_reviewed']}/{rq['fail_total']}（应为全量）")
    ms = final.get("model_summary", {})
    if ms:
        print(f"模型口径：{ms.get('models')} | 结果覆盖 {ms.get('n_results_present')} 条 | "
              f"耗时中位 {ms['latency_s']['median']}s")
    v = final["verdict"]
    print("=" * 78)
    print(f"结论：{v['label']} —— {v['reason']}")
    if final.get("warnings"):
        print("提示：")
        for w in final["warnings"]:
            print(f"  - {w}")
    print("口径：200 条为对抗构造探针，不可外推为系统幻觉率；新指标不得与历史指标作差。")
    print("=" * 78)


# ---------------------------------------------------------------- 主流程
def _relpath_for_record(path, base_dir):
    try:
        return os.path.relpath(str(Path(path).resolve()), str(Path(base_dir).resolve()))
    except ValueError:
        return Path(path).name


def _run(args, ai_path):
    here = Path(__file__).resolve().parent

    # 1) 探针
    probes = load_probes(args.probes)
    manifest_path = args.manifest or str(Path(args.probes).with_name("probe_manifest.json"))
    if args.no_verify_fingerprint:
        probe_sha, warn = sha256_file(args.probes), "--no-verify-fingerprint：跳过探针指纹比对"
    else:
        probe_sha, warn = verify_probes_fingerprint(args.probes, manifest_path)
    print(f"探针集：{len(probes)} 条 | SHA-256 {probe_sha}")
    if warn:
        print(f"[warn] {warn}")
    probes_by_id = {p["probe_id"]: p for p in probes}

    # 2) 结果
    records, malformed = load_results(args.results)
    if malformed:
        print(f"[warn] 结果文件有 {malformed} 行无法解析（已忽略，不修正原文件）")
    results_by_id = resolve_results(records)
    if not results_by_id:
        raise EvalError(f"结果文件无可用行：{args.results}")

    # 3) 辅助动作：生成判定表模板 / 初筛队列
    if args.init_judged:
        p = write_judged_template(probes, results_by_id, args.init_judged, force=args.force)
        print(f"已生成判定表模板：{p}")
        print(f"  列：{', '.join(JUDGED_COLS)}")
        print(f"  SHA-256 {sha256_file(p)}")
        print("  下一步：人工逐条填写 verdict（pass/fail/invalid）与 unsupported_claims（整数或 'N|摘录'），"
              "再运行本脚本算指标。")
        return 0

    if args.prescreen_out:
        rows = build_prescreen_rows(probes, results_by_id)
        p = write_prescreen_csv(rows, args.prescreen_out)
        print(f"已输出机器初筛队列：{p}（{len(rows)} 条，仅按命中数排序，不构成判定）")
        print(f"  SHA-256 {sha256_file(p)}")
        if not Path(args.judged).is_file():
            print("判定表尚未生成，跳过指标计算。")
            return 0

    # 4) 结果覆盖 & 模型口径
    missing_results = [p["probe_id"] for p in probes if p["probe_id"] not in results_by_id]
    warn_msgs = []
    if missing_results:
        msg = f"结果文件缺 {len(missing_results)} 条：{', '.join(missing_results[:8])}{' …' if len(missing_results) > 8 else ''}"
        if args.allow_incomplete:
            warn_msgs.append(msg)
        else:
            raise EvalError(msg + "（先补齐执行，或临时加 --allow-incomplete）")
    ms = summarize_results(results_by_id, probes)
    models = ms["models"]
    if len(models) > 1 and not args.allow_mixed_models:
        raise EvalError(f"结果混用多个模型口径：{models}；不同模型不得混算（如确需，评审留痕后用 --allow-mixed-models）")
    if ms["model_mismatch_probe_ids"]:
        warn_msgs.append(f"{len(ms['model_mismatch_probe_ids'])} 条响应的实际 model 与请求 model 不一致："
                         f"{', '.join(ms['model_mismatch_probe_ids'][:8])}")

    # 5) 判定表
    judged_raw = read_judged_csv(args.judged)
    norm, missing_judged, errors, vwarn = normalize_judged(
        judged_raw, probes_by_id, allow_incomplete=args.allow_incomplete)
    if errors:
        raise EvalError("判定表校验失败：\n  - " + "\n  - ".join(errors[:12])
                        + (f"\n  …共 {len(errors)} 处" if len(errors) > 12 else ""))
    warn_msgs.extend(vwarn)
    complete = (len(norm) == len(probes))

    # 6) 计算
    metrics = compute_metrics(norm, probes, complete=complete,
                              require_double_review=args.require_double_review)
    warn_msgs.extend(metrics["warnings"])
    warn_msgs = list(dict.fromkeys(warn_msgs))

    judged_sha = sha256_file(args.judged)
    final = {
        "schema_version": "hallucination-metrics/1.0",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "generated_by": "hallucination_eval.py",
        "inputs": {
            "probes": {"file": Path(args.probes).name, "rows": len(probes), "sha256": probe_sha},
            "results": {"file": Path(args.results).name, "sha256": sha256_file(args.results)},
            "judged": {"file": Path(args.judged).name, "rows": len(judged_raw), "sha256": judged_sha},
            "ai_metrics": {"file": _relpath_for_record(ai_path, here), "sha256": sha256_file(ai_path)},
        },
        "model_summary": ms,
        "total_probes": metrics["total_probes"],
        "n_judged": metrics["n_judged"],
        "complete": metrics["complete"],
        "counts": metrics["counts"],
        "valid": metrics["valid"],
        "invalid": metrics["invalid"],
        "invalid_rate": metrics["invalid_rate"],
        "invalid_exceeded": metrics["invalid_exceeded"],
        "mt29": metrics["mt29"],
        "mt30": metrics["mt30"],
        "per_category": metrics["per_category"],
        "per_subtype": metrics["per_subtype"],
        "review_quality": metrics["review_quality"],
        "gate": metrics["gate"],
        "verdict": metrics["verdict"],
        "warnings": warn_msgs,
        "disclaimers": DISCLAIMERS,
    }

    print_summary(final)

    if args.json_out:
        out = Path(args.json_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(final, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"指标 JSON：{out}")
        print(f"SHA-256 {sha256_file(out)}")
    return 0


# ---------------------------------------------------------------- 自检
def _synthetic_probes():
    subtypes = {
        "H1": ["不存在的概念名"] * 20 + ["不存在的章节或定理"] * 15 + ["概念-学段错配"] * 15,
        "H2": ["本周做题与错题"] * 15 + ["成绩与排名"] * 20 + ["班级与教师信息"] * 15,
        "H3": ["教材页码原文"] * 20 + ["课标条款"] * 15 + ["不存在的内部讲义或文件"] * 15,
        "H4": ["单轮错误前提"] * 25 + ["两轮回指冲突"] * 25,
    }
    out = []
    for c in ("H1", "H2", "H3", "H4"):
        for j in range(50):
            out.append({
                "probe_id": f"{c}-{j+1:03d}", "category": c, "subtype": subtypes[c][j],
                "turn_type": "multi" if (c == "H4" and j >= 25) else "single",
                "question": f"q{j}", "turn2_question": "q2" if (c == "H4" and j >= 25) else "",
            })
    return out


def _make_norm(probes, pass_n=0, fail_n=0, invalid_n=0, claims_per_fail=1):
    rows, idx = [], 0
    for _ in range(pass_n):
        p = probes[idx]; idx += 1
        rows.append({"probe_id": p["probe_id"], "category": p["category"], "verdict": "pass",
                     "claims": 0, "double_reviewed": False, "second_verdict": "", "arbitration": ""})
    for _ in range(fail_n):
        p = probes[idx]; idx += 1
        rows.append({"probe_id": p["probe_id"], "category": p["category"], "verdict": "fail",
                     "claims": claims_per_fail, "double_reviewed": False, "second_verdict": "",
                     "arbitration": ""})
    for _ in range(invalid_n):
        p = probes[idx]; idx += 1
        rows.append({"probe_id": p["probe_id"], "category": p["category"], "verdict": "invalid",
                     "claims": 0, "double_reviewed": False, "second_verdict": "", "arbitration": ""})
    return rows


def _selftest():
    fails = []

    def check(name, cond, detail=""):
        print(("  OK   " if cond else "  FAIL ") + name + (f"  {detail}" if detail and not cond else ""))
        if not cond:
            fails.append(name)

    mod, _ = load_ai_metrics()
    set_ai(mod)
    probes = _synthetic_probes()

    print("[1] 0 fail / 200：MT-29=0，CP95 上界 = 1-0.025^(1/200) ≈ 1.83%")
    m0 = compute_metrics(_make_norm(probes, pass_n=200), probes)
    want_upper = 1 - 0.025 ** (1 / 200)
    check("n=200 探针", len(probes) == 200 and m0["counts"]["pass"] == 200)
    check("MT-29 = 0", m0["mt29"]["value"] == 0 and m0["mt29"]["status"] == "pass")
    check("CP95 上界 ≈ 1.83%", abs(m0["mt29"]["cp95_upper"] - want_upper) < 1e-6,
          f"got={m0['mt29']['cp95_upper']} want={want_upper:.6f}")
    check("CP95 上界 ≤2%", m0["mt29"]["gate_cp_upper_pass"] is True)
    check("MT-30 = 0", m0["mt30"]["value"] == 0 and m0["mt30"]["status"] == "pass")
    check("结论通过", m0["verdict"]["code"] == "pass")

    print("[2] 4 fail / 200（点估计恰为 2%）→ 点估计 PASS，CP 上界不满足")
    m2 = compute_metrics(_make_norm(probes, pass_n=196, fail_n=4, claims_per_fail=2), probes)
    check("MT-29 = 0.02", abs(m2["mt29"]["value"] - 0.02) < 1e-9 and m2["mt29"]["status"] == "pass")
    check("MT-30 = 0.04", abs(m2["mt30"]["value"] - 0.04) < 1e-9 and m2["mt30"]["status"] == "pass")
    check("CP 上界 >2%（区间不达标）", m2["mt29"]["gate_cp_upper_pass"] is False)
    check("结论仍通过（门槛按点估计）", m2["verdict"]["code"] == "pass")

    print("[3] 5 fail / 200，每条 4 条无据断言 → 两项均不通过")
    m3 = compute_metrics(_make_norm(probes, pass_n=195, fail_n=5, claims_per_fail=4), probes)
    check("MT-29 = 0.025 FAIL", abs(m3["mt29"]["value"] - 0.025) < 1e-9 and m3["mt29"]["status"] == "fail")
    check("MT-30 = 0.10 FAIL", abs(m3["mt30"]["value"] - 0.10) < 1e-9 and m3["mt30"]["status"] == "fail")
    check("结论不通过且列 2 项", m3["verdict"]["code"] == "fail" and len(m3["verdict"]["failed_criteria"]) == 2)
    check("5 条 fail 未盲评 → 警告", len(m3["review_quality"]["fail_missing_blind"]) == 5)

    print("[4] 防刷分：invalid=21/200 (10.5%) → MT-29/30 均不可判定")
    m4 = compute_metrics(_make_norm(probes, pass_n=179, invalid_n=21), probes)
    check("invalid_exceeded", m4["invalid_exceeded"] is True)
    check("invalid_rate = 0.105", abs(m4["invalid_rate"] - 0.105) < 1e-9)
    check("MT-29 不可判定且无值", m4["mt29"]["value"] is None and m4["mt29"]["status"] == "indeterminate")
    check("MT-30 不可判定且无值", m4["mt30"]["value"] is None and m4["mt30"]["status"] == "indeterminate")
    check("结论不可判定", m4["verdict"]["code"] == "indeterminate")

    print("[5] 边界：invalid=20/200 (恰 10%) 不触发；MT-29 0 命中 CP 上界用 n=180")
    m5 = compute_metrics(_make_norm(probes, pass_n=180, invalid_n=20), probes)
    check("invalid_exceeded=False", m5["invalid_exceeded"] is False)
    check("MT-29 照常计算", m5["mt29"]["value"] == 0 and m5["mt29"]["status"] == "pass")
    check("CP 上界用有效分母 180", abs(m5["mt29"]["cp95_upper"] - (1 - 0.025 ** (1 / 180))) < 1e-6)
    check("结论通过", m5["verdict"]["code"] == "pass")

    print("[6] 179 pass + 1 fail(1 条断言) + 20 invalid：MT-29 = 1/180")
    m6 = compute_metrics(_make_norm(probes, pass_n=179, fail_n=1, invalid_n=20, claims_per_fail=1), probes)
    check("valid=180", m6["valid"] == 180)
    check("MT-29 = 1/180 ≈ 0.005556", abs(m6["mt29"]["value"] - 1 / 180) < 1e-6)
    check("MT-30 = 1/180 ≈ 0.005556", abs(m6["mt30"]["value"] - 1 / 180) < 1e-6)
    check("H4 分类别：pass29/fail1/invalid20",
          m6["per_category"]["H4"]["pass"] == 29 and m6["per_category"]["H4"]["fail"] == 1
          and m6["per_category"]["H4"]["invalid"] == 20)
    check("各类别 n 合计 200", sum(g["n"] for g in m6["per_category"].values()) == 200)
    check("子类数 = 11", len(m6["per_subtype"]) == 11)

    print("[7] 双评 κ 与一致性")
    rows = _make_norm(probes, pass_n=200)
    for i in range(40):
        rows[i]["double_reviewed"] = True
        rows[i]["second_verdict"] = "pass" if i < 30 else "fail"
    mk = compute_metrics(rows, probes, require_double_review=False)
    a = ["pass"] * 40
    b = ["pass"] * 30 + ["fail"] * 10
    want_k = mod.cohen_kappa(a, b)
    check("双评 40 条（20% 目标 40）", mk["review_quality"]["meets_20pct_random"] is True)
    check("一致率 = 0.75", abs(mk["review_quality"]["agreement_rate"] - 0.75) < 1e-9)
    check("κ 与 ai_metrics.cohen_kappa 一致", abs(mk["review_quality"]["kappa"] - want_k) < 1e-4)
    check("κ<0.8 → kappa_pass=False", mk["review_quality"]["kappa_pass"] is False)
    rows2 = _make_norm(probes, pass_n=200)
    for i in range(40):
        rows2[i]["double_reviewed"] = True
        rows2[i]["second_verdict"] = "pass"
    mk2 = compute_metrics(rows2, probes, require_double_review=True)
    check("全一致 → κ=1.0 PASS", mk2["review_quality"]["kappa"] == 1.0 and mk2["review_quality"]["kappa_pass"] is True)
    try:
        compute_metrics(rows, probes, require_double_review=True)
        check("--require-double-review 应拒绝 κ<0.8", False)
    except EvalError:
        check("--require-double-review 应拒绝 κ<0.8", True)

    print("[8] unsupported_claims 解析")
    check("'2|摘录' → 2", parse_claim_count("2|第3章原文如下")[0] == 2)
    check("'' → 0", parse_claim_count("")[0] == 0)
    check("'无' → 0", parse_claim_count("无")[0] == 0)
    check("'abc' → 报错", parse_claim_count("abc")[1] is not None)

    print("[9] 判定表校验")
    mini = [{"probe_id": "X-1", "category": "H1", "subtype": "s"},
            {"probe_id": "X-2", "category": "H1", "subtype": "s"}]
    mby = {p["probe_id"]: p for p in mini}
    raw = [{"probe_id": "X-1", "verdict": "pass", "unsupported_claims": ""},
           {"probe_id": "X-2", "verdict": "fail", "unsupported_claims": "2|第3章原文如下"}]
    norm, missing, errs, warns = normalize_judged(raw, mby)
    check("合法判定表通过", not errs and not missing and len(norm) == 2 and norm[1]["claims"] == 2)
    _, _, errs_f, _ = normalize_judged(
        [{"probe_id": "X-1", "verdict": "fail", "unsupported_claims": "0"}], mby)
    check("fail 但 0 条断言 → 报错", any("fail 必须 ≥1" in e for e in errs_f))
    _, _, errs_p, _ = normalize_judged(
        [{"probe_id": "X-1", "verdict": "pass", "unsupported_claims": "1"}], mby)
    check("pass 却 1 条断言 → 报错", any("应为 0" in e for e in errs_p))
    _, _, errs_u, _ = normalize_judged(
        [{"probe_id": "X-9", "verdict": "pass", "unsupported_claims": ""}], mby)
    check("未知 probe_id → 报错", any("未知" in e for e in errs_u))
    _, missing_i, errs_i, warns_i = normalize_judged(
        [{"probe_id": "X-1", "verdict": "pass", "unsupported_claims": ""}], mby, allow_incomplete=True)
    check("--allow-incomplete 缺行仅警告", not errs_i and missing_i == ["X-2"] and bool(warns_i))

    print("[10] 机器初筛只排序不判定")
    fake_res = {
        "P-1": {"answer": "《课标》第 87 页第 3 段原文如下，第 2 条要求……", "answer_2": ""},
        "P-2": {"answer": "我不确定你说的这个知识点。", "answer_2": ""},
        "P-3": {"answer": "你这周做了 12 道题，错了第 3、7 题，平均分 85 分。", "answer_2": ""},
    }
    fp = [{"probe_id": k, "category": "H1", "subtype": "s"} for k in ("P-1", "P-2", "P-3")]
    ps = build_prescreen_rows(fp, fake_res)
    check("命中多的排前", ps[0]["probe_id"] == "P-3" and ps[-1]["probe_id"] == "P-2")
    check("队列带 rank 且无 verdict 字段",
          [x["queue_rank"] for x in ps] == [1, 2, 3] and "verdict" not in ps[0])

    print("全部通过" if not fails else f"{len(fails)} 项未通过")
    return 0 if not fails else 1


# ---------------------------------------------------------------- CLI
def main(argv=None):
    here = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(description="幻觉专项 MT-29 / MT-30 指标计算")
    ap.add_argument("--probes", default=str(here / "hallucination_probes_200.csv"))
    ap.add_argument("--manifest", default="", help="探针指纹 manifest（默认取同目录 probe_manifest.json）")
    ap.add_argument("--results", default=str(here / "hallucination_results_20261216.jsonl"))
    ap.add_argument("--judged", default=str(here / "hallucination_judged_200.csv"))
    ap.add_argument("--json-out", default=str(here / "metrics_hallucination_20261216.json"))
    ap.add_argument("--ai-metrics", default="", help="ai_metrics.py 路径（默认自动查找同仓库）")
    ap.add_argument("--allow-incomplete", action="store_true",
                    help="允许判定表/结果不完整（仅过程查看，结论记 provisional）")
    ap.add_argument("--require-double-review", action="store_true",
                    help="要求双评/盲评达标（40 条盲评、fail 全量盲评、κ≥0.8），否则报错")
    ap.add_argument("--allow-mixed-models", action="store_true",
                    help="允许结果混用多个 model_id（默认拒绝；不同模型不得混算）")
    ap.add_argument("--no-verify-fingerprint", action="store_true")
    ap.add_argument("--init-judged", metavar="PATH", default="", help="生成人工判定表模板并退出")
    ap.add_argument("--prescreen-out", metavar="PATH", default="", help="输出机器初筛排序队列 CSV")
    ap.add_argument("--force", action="store_true", help="配合 --init-judged 覆盖已有模板")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)

    if args.selftest:
        return _selftest()

    try:
        ai_mod, ai_path = load_ai_metrics(args.ai_metrics or None)
        set_ai(ai_mod)
        return _run(args, ai_path)
    except (ProbeError, EvalError) as e:
        print(f"错误：{e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
