#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""手写拍照图识别测试

素材：习题图片/手写拍照图.docx 内嵌的 14 张手机拍照图（1080×1920）
关注点（与印刷体测试不同）：
  1) 手写笔迹是否被识别，还是被丢弃/糊成印刷体
  2) 印刷题干与手写作答是否被分开（能否用于判分）
  3) 表格/图表这类结构化内容是否保住数字与标签的对应关系
"""

import json
import os
import re
import statistics
import time
from pathlib import Path

import requests

BASE = os.getenv("SHUJING_BASE_URL", "http://demo.example.com")
TOKEN = (os.getenv("SHUJING_TOKEN") or "").strip() or (
    Path("/tmp/tok_01.txt").read_text().strip() if Path("/tmp/tok_01.txt").exists() else "")
SRC = Path(os.getenv("SHUJING_HW_DIR", "/tmp/hw"))
OUT = Path(__file__).parent / "hw_results.json"


def upload(path):
    t0 = time.perf_counter()
    with open(path, "rb") as fh:
        r = requests.post(f"{BASE}/api/attachments/upload",
                          headers={"Authorization": f"Bearer {TOKEN}"},
                          files={"file": (path.name, fh, "image/jpeg")}, timeout=300)
    dt = (time.perf_counter() - t0) * 1000
    return r.status_code, r.json() if r.status_code == 200 else {}, dt


def analyze(text):
    """四个只看文本就能判断的指标"""
    figs = len(re.findall(r"\[图\]", text)) + len(re.findall(r"\[图[：:]", text))
    tables = text.count("<table>")
    # 手写解题痕迹：连续出现 "数字 运算符 数字 = 结果" 的密度
    exprs = len(re.findall(r"\d+\s*[×÷+\-]\s*\d+\s*=\s*\d*", text))
    # 判分相关：是否出现"答："或"所以/因此"这类作答标记
    marks = len(re.findall(r"答[:：]|所以|因此|解[:：]", text))
    return {"图块": figs, "表格": tables, "算式": exprs, "作答标记": marks}


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", type=int, default=1)
    ap.add_argument("--end", type=int, default=14)
    ap.add_argument("--merge", action="store_true", help="与已有结果合并后再写盘")
    args = ap.parse_args()

    files = sorted(SRC.glob("*.jpg"), key=lambda p: int(re.sub(r"\D", "", p.stem) or 0))
    files = [f for f in files if args.start <= int(re.sub(r"\D", "", f.stem) or 0) <= args.end]
    rows = []
    if args.merge and OUT.exists():
        rows = json.loads(OUT.read_text(encoding="utf-8"))
    for f in files:
        code, body, dt = upload(f)
        text = body.get("extractedText", "")
        meta = body.get("meta", {})
        a = analyze(text)
        rows.append({"图": f.name, "HTTP": code, "耗时ms": round(dt),
                     "文本长度": len(text), "blocks": (meta.get("layout") or {}).get("blocks"),
                     **a, "id": body.get("id", ""), "文本": text})
        print(f"{f.name:<12} {dt:>6.0f}ms | 文本{len(text):>4}字 | 图块{a['图块']:>2} | 表格{a['表格']} "
              f"| 算式{a['算式']:>2} | 作答标记{a['作答标记']}")

    ok = [r for r in rows if r["HTTP"] == 200]
    if ok:
        lat = [r["耗时ms"] for r in ok]
        print("\n=============== 汇总 ===============")
        print(f"图片 {len(rows)} 张 | 成功 {len(ok)} | 耗时 P50 {statistics.median(lat):.0f}ms / MAX {max(lat)}ms")
        print(f"平均文本 {statistics.mean([r['文本长度'] for r in ok]):.0f} 字 | 有效（≥100字）{sum(1 for r in ok if r['文本长度']>=100)} 张")
        print(f"图块丢失合计 {sum(r['图块'] for r in ok)} 处 | 表格识别 {sum(r['表格'] for r in ok)} 个")
        print(f"算式片段 {sum(r['算式'] for r in ok)} 处 | 含作答标记 {sum(1 for r in ok if r['作答标记'])} 张")
    merged = {r["图"]: r for r in (json.loads(OUT.read_text(encoding="utf-8")) if args.merge and OUT.exists() else [])}
    for r in rows:
        merged[r["图"]] = r
    rows = [merged[k] for k in sorted(merged, key=lambda x: int(re.sub(r"\D", "", x) or 0))]
    OUT.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n明细已存 {OUT}")


if __name__ == "__main__":
    main()
