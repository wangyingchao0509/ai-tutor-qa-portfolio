#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""4-5 年级手写卷 OCR 字符错误率（CER）初稿试算（2026-12-23）

输入：
  truth/img001.txt ～ img158.txt   （AI 辅助初稿；整行（）备注默认剥离）
  ocr_txt/image1.txt ～ image158.txt（Apple Vision OCR 结果）

口径：复用 交付/05-资产/手写真值_20261222/calc_hw_cer.py 的 norm/raw/bag 三口径；
      不修改冻结脚本，仅做文件命名适配（imgNNN vs hwNN，imageN.txt vs JSON）。
输出：
  cer_4-5年级_20261223.csv 逐张明细
"""
import argparse
import csv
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


def strip_notes(txt):
    """剥离整行括注备注与页眉（年级/第N页），保留正文与题目"""
    out = []
    for line in txt.splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith("（") and s.endswith("）"):
            continue
        if re.fullmatch(r"[一二三四五六七八九十]?(四|五)年级\s*[上下]册", s):
            continue
        if re.fullmatch(r"第\d+页", s):
            continue
        out.append(line)
    return "\n".join(out)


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
    ap.add_argument("--truth-dir", default="truth")
    ap.add_argument("--ocr-dir", default="ocr_txt")
    ap.add_argument("--out-csv", default="cer_4-5年级_20261223.csv")
    args = ap.parse_args()

    rows = []
    sums = {"raw": [0, 0], "norm": [0, 0], "bag": [0, 0]}
    for i in range(1, 159):
        ref = strip_notes(open(os.path.join(args.truth_dir, f"img{i:03d}.txt"),
                               encoding="utf-8").read())
        hyp = open(os.path.join(args.ocr_dir, f"image{i}.txt"), encoding="utf-8").read()
        vals = {}
        for mode in ("raw", "norm", "bag"):
            r, h = norm_text(ref, mode), norm_text(hyp, mode)
            if mode == "bag":
                r, h = "".join(sorted(r)), "".join(sorted(h))
            d = levenshtein(r, h)
            vals[mode] = (len(r), d, round(d / len(r), 4) if r else 0.0)
            sums[mode][0] += d
            sums[mode][1] += len(r)
        rows.append({
            "序号": i, "truth文件": f"img{i:03d}.txt", "OCR文件": f"image{i}.txt",
            "真值字数": vals["norm"][0], "OCR字数": len(norm_text(hyp, "norm")),
            "编辑距离_raw": vals["raw"][1], "CER_raw": vals["raw"][2],
            "编辑距离_norm": vals["norm"][1], "CER_norm": vals["norm"][2],
            "编辑距离_bag": vals["bag"][1], "CER_bag": vals["bag"][2],
        })

    with open(args.out_csv, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    for mode in ("raw", "norm", "bag"):
        d, n = sums[mode]
        print(f"micro CER_{mode:<4} = {d}/{n} = {d / n:.4f}")
    for mode in ("norm", "bag"):
        key = f"CER_{mode}"
        print(f"macro {key:<8} = {sum(r[key] for r in rows) / len(rows):.4f}")
    print("CSV ->", args.out_csv)


if __name__ == "__main__":
    main()
