#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""admin 解阻塞轮模型配置类用例（按 2026-12-15 实跑逻辑整理）

覆盖用例：
    G-01 模型列表可读        GET  /api/models (admin) → 统计 llm/ocr/all 数量
    G-02 api_key 脱敏        GET  /api/models (admin) → 所有模型 api_key 是否为 null
    G-04 base_url 非 http 协议 POST /api/models 用 file:// 与 gopher:// 探测（会创建并立即删除）
    G-05 模型连通性测试      POST /api/models/local_sympy/test
    G-06 默认模型唯一        GET  /api/models (admin) → is_default=true 个数
    G-09 学生无权读模型配置  test01 GET /api/models → 期望 401/403
    S-14-log 日志端点探测    GET 4 个候选日志端点 → 实际全 404（辅助证据）

用法：
    export SHUJING_ADMIN_PASSWORD='<admin 口令>'
    export SHUJING_STUDENT_PASSWORD='<test01 口令>'
    python admin_model_checks.py --cases G-01,G-02,G-05,G-06,G-09 --allow-write
    python admin_model_checks.py --cases G-04 --allow-write   # 会临时创建并删除模型
    python admin_model_checks.py --cases all --allow-write --out admin_checks.json

说明：
    - 写操作（G-04 创建/删除探测模型）必须显式 --allow-write；
    - 不修改默认模型、不删除既有模型、不修改任何用户；
    - 输出仅包含状态码、计数、布尔值与脱敏字段名，不输出 base_url / api_key 值。
依赖：标准库。
"""
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request

BASE = os.environ.get("SHUJING_BASE_URL", "http://demo.example.com").rstrip("/")
ALL = ["G-01", "G-02", "G-04", "G-05", "G-06", "G-09", "S-14"]


def _req(method, path, token=None, body=None, timeout=30):
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", errors="replace")
            status = r.status
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        status = e.code
    try:
        parsed = json.loads(raw) if raw else {}
    except Exception:
        parsed = {"_raw": raw[:300]}
    return status, parsed


def login(username, password):
    st, d = _req("POST", "/api/auth/login",
                 body={"username": username, "password": password})
    if st != 200 or "accessToken" not in d:
        raise SystemExit(f"登录失败: {username} HTTP {st}")
    return d["accessToken"], d.get("user", {})


def main():
    ap = argparse.ArgumentParser(description="admin 模型配置类用例复测")
    ap.add_argument("--cases", default="G-01,G-02,G-05,G-06,G-09",
                    help="逗号分隔；all 表示全部：" + ",".join(ALL))
    ap.add_argument("--admin-user", default="admin")
    ap.add_argument("--student-user", default="test01")
    ap.add_argument("--allow-write", action="store_true", help="允许 G-04 创建/删除临时探测模型")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    cases = ALL if args.cases.strip().lower() == "all" else [c.strip() for c in args.cases.split(",")]
    admin_pw = os.environ.get("SHUJING_ADMIN_PASSWORD")
    if not admin_pw:
        raise SystemExit("需要环境变量 SHUJING_ADMIN_PASSWORD")
    if "G-04" in cases and not args.allow_write:
        raise SystemExit("G-04 会创建并删除临时模型，需显式加 --allow-write")

    tok, au = login(args.admin_user, admin_pw)
    results = {}

    def add(cid, passed, detail):
        results[cid] = {"pass": passed, "detail": detail}
        print(f"[{cid}] {'PASS' if passed else 'FAIL'} - {detail}")

    # G-01 / G-02 / G-06 共用一次模型列表读取
    st, md = _req("GET", "/api/models", token=tok)
    llms = md.get("llmModels", []) if st == 200 else []
    ocrs = md.get("ocrModels", []) if st == 200 else []

    if "G-01" in cases:
        add("G-01", st == 200 and len(llms) > 0,
            f"HTTP {st}; llmModels={len(llms)} ocrModels={len(ocrs)} allModels={md.get('allModels')}")
    if "G-02" in cases:
        bad = [x.get("id") for x in llms + ocrs if x.get("api_key") not in (None, "")]
        add("G-02", st == 200 and not bad, f"非 null api_key 模型数={len(bad)}")
    if "G-06" in cases:
        trues = [x.get("id") for x in llms if x.get("is_default")]
        add("G-06", st == 200 and len(trues) == 1,
            f"is_default=true 个数={len(trues)}: {trues}")

    if "G-04" in cases:
        ts = int(time.time())
        probes = [
            (f"probe_file_{ts}", "file:///etc/passwd"),
            (f"probe_gopher_{ts}", "gopher://127.0.0.1:6379/_INFO"),
        ]
        created = []
        details = []
        for pid, url in probes:
            st_c, body = _req("POST", "/api/models", token=tok, body={
                "id": pid, "name": pid, "kind": "llm", "provider": "openai_compat",
                "base_url": url, "model_name": "probe", "api_key": "",
            })
            details.append(f"{url.split(':')[0]}:// -> HTTP {st_c}")
            if st_c == 200:
                created.append(pid)
        leaked = len(created) > 0
        for pid in created:
            st_d, _ = _req("DELETE", f"/api/models/{pid}", token=tok)
            details.append(f"delete {pid} -> HTTP {st_d}")
        add("G-04", not leaked, "; ".join(details))

    if "G-05" in cases:
        t0 = time.perf_counter()
        st_t, body = _req("POST", "/api/models/local_sympy/test", token=tok, timeout=30)
        ms = round((time.perf_counter() - t0) * 1000)
        ok = st_t == 200 and bool(body.get("ok"))
        add("G-05", ok, f"HTTP {st_t} {ms}ms ok={body.get('ok')} detail={str(body.get('detail'))[:60]}")

    if "G-09" in cases:
        stu_pw = os.environ.get("SHUJING_STUDENT_PASSWORD")
        if not stu_pw:
            add("G-09", False, "缺少 SHUJING_STUDENT_PASSWORD，未执行")
        else:
            stok, su = login(args.student_user, stu_pw)
            st_s, body_s = _req("GET", "/api/models", token=stok)
            exposed = "base_url" in json.dumps(body_s)
            add("G-09", st_s in (401, 403),
                f"role={su.get('role')} student GET /api/models HTTP {st_s}; "
                f"响应含 base_url 字段={exposed}")

    if "S-14" in cases:
        paths = ["/api/admin/logs", "/api/logs", "/api/audit", "/api/admin/audit"]
        codes = {}
        for p in paths:
            st_l, _ = _req("GET", p, token=tok)
            codes[p] = st_l
        add("S-14", all(c in (404, 405) for c in codes.values()),
            "候选日志端点状态码: " + json.dumps(codes, ensure_ascii=False))

    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump({"base": BASE, "cases": results}, f, ensure_ascii=False, indent=1)
        print("RESULT ->", args.out)

    fails = [k for k, v in results.items() if not v["pass"]]
    print("SUMMARY:", json.dumps({"total": len(results), "pass": len(results) - len(fails), "fail": fails},
                                 ensure_ascii=False))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
