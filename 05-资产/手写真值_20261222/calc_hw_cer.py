#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""手写拍照卷 OCR 字符错误率（CER）计算（2026-12-22）

输入：
  --truth-dir   手写真值转录目录（hw01.txt ~ hw14.txt）
  --results     手写识别结果 JSON（v1.0版本/shujing_test/hw_results.json，14 条，含 图=imageN.jpg、文本）
  --out-csv     逐张 CER 明细 CSV

口径：与印刷体 MT-17 的 ocr_cer_eval.py 三口径一致：
  CER_raw  ：仅去除空白与换行
  CER_norm ：去空白；全半角统一(NFKC)；LaTeX 记号归并；版面标记去壳；去标点；
             保留汉字、字母、数字与数学符号 + - × ÷ = . % ∠ ° π ≤ ≥ ≈ : / ^ ( ) [ ]
  CER_bag  ：在 norm 基础上排序后再算编辑距离（不计阅读顺序，只看识别错漏）
  CER = 编辑距离(真值, 识别文本) / 真值字符数
汇总：micro（总编辑距离/总真值字数）与 macro（各张算术平均）。

依赖：标准库。不修改 05-资产/脚本总集_20261215（冻结快照）。
"""
import argparse
import csv
import json
import os
import re
import unicodedata


def levenshtein(a, b):
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb))
        prev = cur
    return prev[-1]


def norm_text(s, mode="norm"):
    if mode == "raw":
        return re.sub(r"\s+", "", s)
    s = re.sub(r"\[图[:：]\s*([^\]]*)\]", r"\1", s)
    s = re.sub(r"\[图\]", "", s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"#{1,6}\s*", "", s)
    s = (s.replace("^\\circ", "°").replace("\\circ", "°")
          .replace("\\times", "×").replace("\\div", "÷").replace("\\cdot", "·")
          .replace("\\le", "≤").replace("\\ge", "≥").replace("\\angle", "∠")
          .replace("\\%", "%").replace("\\pi", "π"))
    s = re.sub(r"\\[,;!:]|\\quad|\\qquad", "", s)
    s = s.replace("$", "")
    s = re.sub(r"\\[a-zA-Z]+", "", s)
    s = unicodedata.normalize("NFKC", s)
    s = re.sub(r"\s+", "", s)
    keep = set("+-×÷=.%∠°π≤≥≈:/^()[]")
    out = []
    for ch in s:
        if ch.isalnum() or ("\u4e00" <= ch <= "\u9fff") or ch in keep:
            out.append(ch)
    return "".join(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--truth-dir", required=True)
    ap.add_argument("--results", required=True)
    ap.add_argument("--out-csv", default="")
    args = ap.parse_args()

    res = json.load(open(args.results, encoding="utf-8"))
    rows = []
    sums = {"raw": [0, 0], "norm": [0, 0], "bag": [0, 0]}
    for item in res:
        img = item.get("图", "")
        m = re.search(r"(\d+)", img)
        idx = int(m.group(1))
        ref = open(os.path.join(args.truth_dir, f"hw{idx:02d}.txt"), encoding="utf-8").read()
        hyp = item.get("文本", "")
        vals = {}
        for mode in ("raw", "norm", "bag"):
            if mode == "bag":
                r, h = norm_text(ref), norm_text(hyp)
                r, h = "".join(sorted(r)), "".join(sorted(h))
            else:
                r, h = norm_text(ref, mode), norm_text(hyp, mode)
            d = levenshtein(r, h)
            cer = d / len(r) if r else 0.0
            vals[mode] = (len(r), d, round(cer, 4))
            sums[mode][0] += d
            sums[mode][1] += len(r)
        rows.append({
            "序号": idx, "图": img, "truth文件": f"hw{idx:02d}.txt",
            "真值字数": vals["norm"][0],
            "编辑距离_raw": vals["raw"][1], "CER_raw": vals["raw"][2],
            "编辑距离_norm": vals["norm"][1], "CER_norm": vals["norm"][2],
            "编辑距离_bag": vals["bag"][1], "CER_bag": vals["bag"][2],
            "OCR文本长度": item.get("文本长度", len(hyp)),
        })

    print(f"{'#':>2} {'图':<12} {'真值字数':>6} {'CER_raw':>8} {'CER_norm':>8} {'CER_bag':>8}")
    for r in rows:
        print(f"{r['序号']:>2} {r['图']:<12} {r['真值字数']:>6} "
              f"{r['CER_raw']:>8.3f} {r['CER_norm']:>8.3f} {r['CER_bag']:>8.3f}")

    print("-" * 56)
    for mode in ("raw", "norm", "bag"):
        d, n = sums[mode]
        print(f"micro CER_{mode:<4} = {d}/{n} = {d / n:.4f}")
    for mode in ("norm", "bag"):
        key = f"CER_{mode}"
        print(f"macro {key:<8} = {sum(r[key] for r in rows) / len(rows):.4f}")

    if args.out_csv:
        with open(args.out_csv, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)
        print("CSV ->", args.out_csv)


if __name__ == "__main__":
    main()
