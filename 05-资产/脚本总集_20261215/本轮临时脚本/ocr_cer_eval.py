#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MT-17 印刷体识别 CER 计算（2026-12-15）

输入：
  --truth-dir   人工真值转录目录（s01.txt ~ s11.txt，对应 ocr_results.json 的 序号 1~11）
  --results     ocr_results.json（含每条 序号 / 文本）
  --out-csv     （可选）逐页 CER 明细 CSV

口径：
  CER = 编辑距离(参考文本, 识别文本) / 参考文本字符数
  给出三种：
    CER_raw  ：仅去除空白与换行
    CER_norm ：去空白；全角/半角统一(NFKC)；LaTeX 记号归并（\\times→×、\\div→÷、\\angle→∠、^\\circ→° 等）；
               去掉版面标记的外壳（[图] 丢弃、[图: X] 保留 X、Markdown # 与 HTML 表格标签去壳留字）；
               去除（）《》“”等标点；保留汉字、字母、数字与 + - × ÷ = . % ∠ °
    CER_bag  ：在 CER_norm 归一化后，将两串字符排序再算编辑距离 / 参考字数（不计阅读顺序，只计识别错漏）
  汇总给出 micro（总编辑距离/总参考字数）与 macro（各页算术平均）。

注意：
  多栏排版页（序号 8、9）OCR 会按"先左栏到底再右栏"或跨栏交错输出，
  CER_norm 会把阅读顺序错误计入；此时 CER_bag 更能反映纯字符识别质量，两者需一起看。

依赖：标准库。
"""
import argparse
import csv
import json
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
    # 版面标记去壳：保留 [图: ...] 内部文字
    s = re.sub(r"\[图[:：]\s*([^\]]*)\]", r"\1", s)
    s = re.sub(r"\[图\]", "", s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"#{1,6}\s*", "", s)
    # LaTeX 常见记号（在去反斜杠命令前）
    s = (s.replace("^\\circ", "°").replace("\\circ", "°")
          .replace("\\times", "×").replace("\\div", "÷").replace("\\cdot", "·")
          .replace("\\le", "≤").replace("\\ge", "≥").replace("\\angle", "∠")
          .replace("\\%", "%").replace("\\pi", "π"))
    s = re.sub(r"\\[,;!:]|\\quad|\\qquad", "", s)
    s = s.replace("$", "")
    s = re.sub(r"\\[a-zA-Z]+", "", s)
    # NFKC：全角→半角，兼容字符归一
    s = unicodedata.normalize("NFKC", s)
    s = re.sub(r"\s+", "", s)
    # 保留 汉字/字母/数字/数学符号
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
        idx = item["序号"]
        ref = open(f"{args.truth_dir}/s{idx:02d}.txt", encoding="utf-8").read()
        hyp = item["文本"]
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
            "序号": idx, "文件": item.get("文件", ""), "页": item.get("页", ""),
            "场景": item.get("场景", ""),
            "真值字数": vals["norm"][0],
            "编辑距离_raw": vals["raw"][1], "CER_raw": vals["raw"][2],
            "编辑距离_norm": vals["norm"][1], "CER_norm": vals["norm"][2],
            "CER_bag": vals["bag"][2],
            "OCR文本长度": item.get("文本长度", ""),
        })

    print(f"{'#':>2} {'页码':>4} {'场景':<12} {'CER_raw':>8} {'CER_norm':>8} {'CER_bag':>8}")
    for r in rows:
        print(f"{r['序号']:>2} {str(r['页']):>4} {r['场景'][:12]:<12} "
              f"{r['CER_raw']:>8.3f} {r['CER_norm']:>8.3f} {r['CER_bag']:>8.3f}")

    print("-" * 58)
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
