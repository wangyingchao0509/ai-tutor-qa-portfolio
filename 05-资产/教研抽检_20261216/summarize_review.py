#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""教研复核表汇总：算抽检一致率、输出分歧清单；可选算双评 κ。

用法：
  python3 summarize_review.py 教研复核表_36条_建议对照版.csv
  python3 summarize_review.py 教研复核表_36条_建议对照版.csv \
      --blind-a 盲评_A.csv --blind-b 盲评_B.csv

输出：
  - 终端打印统计
  - 分歧清单_<日期>.csv（分歧/无法判断行）
"""
import argparse
import csv
import datetime as dt
import math
import sys


def norm(s: str) -> str:
    return (s or "").strip()


def read_rows(path: str):
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def cohen_kappa(a, b):
    # a, b: list of labels (same order, both filled)
    n = len(a)
    if n == 0:
        return None, 0
    labels = sorted(set(a) | set(b))
    po = sum(1 for x, y in zip(a, b) if x == y) / n
    pe = 0.0
    for l in labels:
        pa = a.count(l) / n
        pb = b.count(l) / n
        pe += pa * pb
    if abs(1 - pe) < 1e-12:
        return 1.0 if po == 1.0 else 0.0, n
    return (po - pe) / (1 - pe), n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("review_csv")
    ap.add_argument("--blind-a")
    ap.add_argument("--blind-b")
    ap.add_argument("--outdir", default=".")
    args = ap.parse_args()

    rows = read_rows(args.review_csv)
    total = len(rows)
    filled = agreed = disagree = cannot = 0
    disputes = []
    verdict_mismatch = 0

    for r in rows:
        opinion = norm(r.get("是否同意(同意/应修改/无法判断)") or r.get("是否同意"))
        tj = norm(r.get("教研判定"))
        sj = norm(r.get("建议判定"))
        if not opinion and not tj:
            continue
        filled += 1
        if "无法" in opinion:
            cannot += 1
            disputes.append(r)
        elif "应修改" in opinion or (tj and sj and tj.lower() != sj.lower()):
            disagree += 1
            if tj and tj.lower() != sj.lower():
                verdict_mismatch += 1
            disputes.append(r)
        else:
            agreed += 1

    rate = agreed / filled * 100 if filled else float("nan")
    stamp = dt.date.today().strftime("%Y%m%d")
    out = f"{args.outdir}/分歧清单_{stamp}.csv"
    cols = ["序号", "case_id", "年级", "题型", "题干", "学生作答", "满分", "建议判定", "建议得分", "建议错因",
            "是否同意", "教研判定", "教研得分", "教研错因", "依据或备注", "复核人"]
    with open(out, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for d in disputes:
            w.writerow(d)

    print(f"总条数       : {total}")
    print(f"已填         : {filled}")
    print(f"  同意       : {agreed}")
    print(f"  应修改     : {disagree}（其中档位/分数改变 {verdict_mismatch}）")
    print(f"  无法判断   : {cannot}")
    print(f"抽检一致率   : {rate:.1f}% （同意 ÷ 已填）")
    if filled < 30:
        print(f"⚠️ 已填 {filled} < 30：抽检量不足，不能作为 E6 关闭依据")
    if filled and rate >= 90:
        print("收口判定     : 通过（≥90%）→ 填签字页第 2 节")
    elif filled and rate >= 80:
        print("收口判定     : 80%–90% → 按分歧修订后对分歧点补抽 10 条复核")
    elif filled:
        print("收口判定     : <80% → 拟制口径有系统性偏差，整批 285 条返工重审")
    print(f"分歧清单     : {out}")

    if args.blind_a and args.blind_b:
        A, B = read_rows(args.blind_a), read_rows(args.blind_b)
        pa = {r["case_id"]: (r.get("教研判定(correct/partial/incorrect/unscoreable)") or r.get("教研判定") or "").strip()
              for r in A}
        pb = {r["case_id"]: (r.get("教研判定(correct/partial/incorrect/unscoreable)") or r.get("教研判定") or "").strip()
              for r in B}
        keys = [k for k in pa if k in pb and pa[k] and pb[k]]
        va = [pa[k].lower() for k in keys]
        vb = [pb[k].lower() for k in keys]
        if keys:
            kappa, n = cohen_kappa(va, vb)
            agree_n = sum(1 for x, y in zip(va, vb) if x == y)
            print(f"双评         : n={n}，一致 {agree_n}/{n}，Cohen κ={kappa:.3f}")
        else:
            print("双评         : 无可用配对（两份盲评表都填了同一 case_id 且非空 才能算）")


if __name__ == "__main__":
    main()
