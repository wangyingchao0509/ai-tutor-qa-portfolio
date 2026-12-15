#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""数径 AI 学伴 · 性能基线测试

分级执行，避免把单机服务打挂：
    python perf_test.py baseline     # 阶段1：单用户串行基线（无风险）
    python perf_test.py conc --workers 5 --seconds 20   # 阶段2：低并发读
    python perf_test.py conc --workers 20 --seconds 30  # 阶段3：需确认后执行

设计说明：
- 用固定 token 复用，不把登录开销混进业务接口耗时；
- 每接口多轮采样取 P50/P95，不用单次值下结论；
- chat 类接口默认跳过：单次约 67s，会长时间占住 worker，压测时混进去测不出真实能力。
"""

import argparse
import json
import os
import statistics
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import requests

BASE = os.getenv("SHUJING_BASE_URL", "http://demo.example.com")
TOKEN_FILE = os.getenv("SHUJING_TOKEN_FILE", "/tmp/tok_01.txt")

ENDPOINTS = [
    ("登录（含 bcrypt）", "POST", "/api/auth/login", {"username": "test01", "password": "<TEST_PASSWORD>"}, False),
    ("学习画像", "GET", "/api/profile", None, True),
    ("知识图谱全量", "GET", "/api/kg/graph", None, True),
    ("主题列表", "GET", "/api/kg/topics", None, True),
    ("训练计划", "GET", "/api/training/plan", None, True),
    ("试卷列表", "GET", "/api/papers", None, True),
    ("对话场景", "GET", "/api/chat/scenes", None, True),
    ("知识链", "GET", "/api/kg/topics/cnm_p001/lineage", None, True),
    ("健康检查", "GET", "/api/health", None, False),
]


def load_token():
    try:
        return open(TOKEN_FILE).read().strip()
    except OSError:
        return ""


def call(base, method, path, payload=None, token=None, timeout=60):
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    url = base + path
    t0 = time.perf_counter()
    try:
        if method == "POST":
            r = requests.post(url, json=payload, headers=headers, timeout=timeout)
        else:
            r = requests.get(url, headers=headers, timeout=timeout)
        return time.perf_counter() - t0, r.status_code, len(r.content)
    except requests.RequestException as e:
        return time.perf_counter() - t0, f"ERR:{type(e).__name__}", 0


def pct(vals, p):
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, int(round((p / 100) * (len(s) - 1))))
    return s[idx]


def cmd_baseline(args):
    token = load_token()
    print(f"目标 {BASE} | 每接口 {args.rounds} 次串行采样\n")
    rows = []
    for name, method, path, payload, need_auth in ENDPOINTS:
        widths, codes, sizes = [], [], []
        for _ in range(args.rounds):
            dt, code, size = call(BASE, method, path, payload, token if need_auth else None)
            widths.append(dt * 1000)
            codes.append(code)
            sizes.append(size)
        ok = sum(1 for c in codes if c == 200)
        rows.append({
            "name": name, "method": method, "path": path,
            "p50": statistics.median(widths), "p95": pct(widths, 95),
            "max": max(widths), "ok": f"{ok}/{len(codes)}",
            "size": int(statistics.median(sizes)),
        })

    print(f"{'接口':<16}{'方法':<6}{'P50':>9}{'P95':>9}{'MAX':>9}{'成功':>8}{'响应大小':>10}")
    print("-" * 70)
    for r in rows:
        print(f"{r['name']:<16}{r['method']:<6}{r['p50']:>8.0f}ms{r['p95']:>8.0f}ms"
              f"{r['max']:>8.0f}ms{r['ok']:>8}{r['size']/1024:>9.1f}KB")
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "性能基线结果.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"base": BASE, "rounds": args.rounds, "rows": rows}, f, ensure_ascii=False, indent=1)
    print(f"\n结果已存 {out}")


def cmd_conc(args):
    token = load_token()
    mix = [e for e in ENDPOINTS if e[0] not in ("登录（含 bcrypt）", "健康检查")]
    stop_at = time.time() + args.seconds
    lock = threading.Lock()
    stats = {"n": 0, "ok": 0, "err": 0, "lat": [], "codes": {}}

    def worker(idx):
        local_lat, local_ok, local_err, local_codes = [], 0, 0, {}
        i = idx
        while time.time() < stop_at:
            name, method, path, payload, need_auth = mix[i % len(mix)]
            dt, code, _ = call(BASE, method, path, payload, token if need_auth else None, timeout=30)
            local_lat.append(dt * 1000)
            if code == 200:
                local_ok += 1
            else:
                local_err += 1
            local_codes[code] = local_codes.get(code, 0) + 1
            i += 1
        with lock:
            stats["n"] += len(local_lat)
            stats["ok"] += local_ok
            stats["err"] += local_err
            stats["lat"].extend(local_lat)
            for k, v in local_codes.items():
                stats["codes"][k] = stats["codes"].get(k, 0) + v

    print(f"并发 {args.workers} | 持续 {args.seconds}s | 混合读 {len(mix)} 个接口\n")
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        list(ex.map(worker, range(args.workers)))
    el = time.time() - t0

    lat = stats["lat"]
    print(f"总请求 {stats['n']} | 成功 {stats['ok']} | 失败 {stats['err']} | 耗时 {el:.1f}s")
    print(f"吞吐 {stats['n']/el:.1f} req/s | 错误率 {stats['err']/max(1,stats['n'])*100:.2f}%")
    print(f"延迟 P50 {pct(lat,50):.0f}ms | P95 {pct(lat,95):.0f}ms | P99 {pct(lat,99):.0f}ms | MAX {max(lat):.0f}ms")
    print(f"状态码分布 {stats['codes']}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("baseline")
    b.add_argument("--rounds", type=int, default=15)
    b.set_defaults(func=cmd_baseline)
    c = sub.add_parser("conc")
    c.add_argument("--workers", type=int, default=5)
    c.add_argument("--seconds", type=int, default=20)
    c.set_defaults(func=cmd_conc)
    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
