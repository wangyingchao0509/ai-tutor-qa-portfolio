#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 158 张手写练习册照片上传到数径系统做识别，收集 extractedText（2026-12-23）

系统：http://demo.example.com（测试环境）
接口：POST /api/auth/login（test01）→ POST /api/attachments/upload（multipart file）
输出：sys_results_20261223.json（结构同 v1.0/shujing_test/hw_results.json）
"""
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests

BASE = os.getenv("SHUJING_BASE_URL", "http://demo.example.com")
ROT = Path("rot")
OUT = Path("sys_results_20261223.json")
WORKERS = 4


def analyze(text):
    figs = len(re.findall(r"\[图\]", text)) + len(re.findall(r"\[图[：:]", text))
    tables = text.count("<table>")
    exprs = len(re.findall(r"\d+\s*[×÷+\-]\s*\d+\s*=\s*\d*", text))
    marks = len(re.findall(r"答[:：]|所以|因此|解[:：]", text))
    return {"图块": figs, "表格": tables, "算式": exprs, "作答标记": marks}


def main():
    tok = requests.post(f"{BASE}/api/auth/login",
                        json={"username": "test01", "password": "<TEST_PASSWORD>"},
                        timeout=30).json()["accessToken"]
    done = {}
    if OUT.exists():
        for r in json.loads(OUT.read_text(encoding="utf-8")):
            if r.get("HTTP") == 200:
                done[r["图"]] = r

    def one(n):
        name = f"image{n}.jpeg"
        if f"image{n}.jpg" in done:
            return None
        p = ROT / name
        t0 = time.perf_counter()
        try:
            with open(p, "rb") as fh:
                r = requests.post(f"{BASE}/api/attachments/upload",
                                  headers={"Authorization": f"Bearer {tok}"},
                                  files={"file": (name, fh, "image/jpeg")}, timeout=300)
            dt = (time.perf_counter() - t0) * 1000
            body = r.json() if r.status_code == 200 else {}
        except Exception as e:  # noqa
            dt = (time.perf_counter() - t0) * 1000
            r = type("X", (), {"status_code": 0})()
            body = {"_err": str(e)[:200]}
        text = body.get("extractedText", "")
        meta = body.get("meta", {}) or {}
        return {
            "图": f"image{n}.jpg", "HTTP": r.status_code, "耗时ms": round(dt),
            "文本长度": len(text), "blocks": (meta.get("layout") or {}).get("blocks"),
            **analyze(text), "id": body.get("id", ""), "engine": meta.get("engine", ""),
            "文本": text,
        }

    rows = list(done.values())
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        futs = {ex.submit(one, n): n for n in range(1, 159)}
        for k, f in enumerate(as_completed(futs), 1):
            res = f.result()
            if res is not None:
                rows.append(res)
                print(f"[{k}/158] {res['图']} HTTP={res['HTTP']} {res['耗时ms']}ms 字数={res['文本长度']}", flush=True)
            if k % 10 == 0:
                rows_sorted = sorted(rows, key=lambda x: int(re.sub(r"\D", "", x["图"]) or 0))
                OUT.write_text(json.dumps(rows_sorted, ensure_ascii=False, indent=1), encoding="utf-8")

    rows_sorted = sorted(rows, key=lambda x: int(re.sub(r"\D", "", x["图"]) or 0))
    OUT.write_text(json.dumps(rows_sorted, ensure_ascii=False, indent=1), encoding="utf-8")
    ok = [r for r in rows_sorted if r["HTTP"] == 200]
    print(f"\nDONE total={len(rows_sorted)} ok={len(ok)} fail={len(rows_sorted)-len(ok)}")
    if ok:
        import statistics
        lat = [r["耗时ms"] for r in ok]
        print(f"latency P50={statistics.median(lat):.0f}ms MAX={max(lat)}ms 平均字数={statistics.mean([r['文本长度'] for r in ok]):.0f}")


if __name__ == "__main__":
    main()
