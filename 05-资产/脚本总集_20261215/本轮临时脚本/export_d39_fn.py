#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""导出 D-39 证据附件：假阴性 16 条（金标 correct 但系统判 False）

按 2026-12-15 生成 D-39_假阴性16条_20261215.csv 的逻辑整理。

口径：
    gold_verdict == "correct" 且 sys_correct == "False"（16 条，系统得分均为 0）
输出列：
    序号, case_id, 年级, 题型, 满分, 标准答案, 学生作答(正确),
    金标判定, 金标得分, 系统判对, 系统得分, 误判类别, 金标备注

用法：
    python export_d39_fn.py \
      --golden ../../05-资产/金标准与判分复跑_20261215/golden_100.csv \
      --results ../../05-资产/金标准与判分复跑_20261215/grading_results_20261215.csv \
      --out D-39_假阴性16条.csv

预期 16 条：含过程算式+含单位 14、含过程算式 1（G5-07）、纯中文数字 1（G1-05）。
依赖：标准库。
"""
import argparse
import csv
import hashlib
import re
import sys


def classify(a):
    s = a["student_input"]
    tags = []
    if "；" in s or ";" in s or "（1）" in s or "(1)" in s:
        tags.append("多问多解")
    if "=" in s:
        tags.append("含过程算式")
    if re.search(r"[平方立方]?(厘米|分米|米|度|个|瓶|支|升|克|元|时|小时|人|只|本|天|页|千克|秒|分)", s):
        tags.append("含单位")
    if re.fullmatch(r"[\u4e00-\u9fff]+", s.strip()):
        return "纯中文数字"
    return "+".join(tags) if tags else "其他"


def main():
    ap = argparse.ArgumentParser(description="导出 D-39 假阴性证据 CSV")
    ap.add_argument("--golden", default="golden_100.csv")
    ap.add_argument("--results", default="grading_results_20261215.csv")
    ap.add_argument("--out", default="D-39_假阴性16条.csv")
    args = ap.parse_args()

    g = {r["case_id"]: r for r in csv.DictReader(open(args.golden, encoding="utf-8-sig"))}
    res = {r["case_id"]: r for r in csv.DictReader(open(args.results, encoding="utf-8-sig"))}
    fn = [k for k in g if g[k]["gold_verdict"] == "correct" and res[k]["sys_correct"] == "False"]

    rows = []
    for i, cid in enumerate(fn, 1):
        a, b = g[cid], res[cid]
        rows.append({
            "序号": i, "case_id": cid, "年级": a["grade"], "题型": a["qtype"],
            "满分": a["full_score"], "标准答案": a["expected"],
            "学生作答(正确)": a["student_input"], "金标判定": a["gold_verdict"],
            "金标得分": a["gold_score"], "系统判对": b["sys_correct"],
            "系统得分": b["sys_score"], "误判类别": classify(a), "金标备注": a.get("note", ""),
        })

    with open(args.out, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    sha = hashlib.sha256(open(args.out, "rb").read()).hexdigest()
    print(f"FN rows: {len(rows)} -> {args.out}")
    print("SHA-256:", sha)
    if len(rows) != 16:
        print("WARN: 预期 16 条，实际 %d 条，请核对输入文件版本" % len(rows), file=sys.stderr)
        sys.exit(2)
    print("expected SHA-256: 9cce3971e4478eeb874b0a8412ee538d74f27ad08be997dc6e1e3c12d61a3aee")


if __name__ == "__main__":
    main()
