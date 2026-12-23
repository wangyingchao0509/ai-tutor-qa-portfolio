#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成 D-39 的 385 口径假阴性附件（59 条）。

筛选口径（与 12-15 旧附件一致，仅换金标准总体）：
  golden_385.csv 中 gold_verdict == correct 且 grading_results_20261216.csv 中 sys_correct == False

输入：
  05-资产/金标准扩题_385_20261216/golden_385.csv
  05-资产/金标准扩题_385_20261216/grading_results_20261216.csv
  03-缺陷/附件/D-39_假阴性16条_20261215.csv（仅用于标注「是否旧 16 条」与交叉校验）

输出：
  03-缺陷/附件/D-39_假阴性59条_20261216.csv
"""
import csv
import hashlib
import os
import re
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))  # 交付/
GOLDEN = os.path.join(HERE, "golden_385.csv")
RESULTS = os.path.join(HERE, "grading_results_20261216.csv")
OLD16 = os.path.join(ROOT, "03-缺陷", "附件", "D-39_假阴性16条_20261215.csv")
OUT = os.path.join(ROOT, "03-缺陷", "附件", "D-39_假阴性59条_20261216.csv")

UNIT_RE = re.compile(
    r"(个|人|棵|颗|段|盒|列|元|角|米|厘米|分米|厘米|毫米|千米|千克|克|吨|"
    r"平方厘米|平方分米|平方米|立方厘米|立方分米|立方米|升|毫升|"
    r"小时|分钟|秒|天|岁|件|辆|箱|袋|瓶|支|张|页|本|只|倍|度|°|%|km|kg|mL|cm|m|g|L)"
)
OP_RE = re.compile(r"[=+\-×÷*/（）()]")


def classify(s: str) -> str:
    s = (s or "").strip()
    if re.fullmatch(r"[\u4e00-\u9fff]+", s):
        return "纯中文数字"
    has_expr = bool(OP_RE.search(s))
    has_unit = bool(UNIT_RE.search(s))
    multi = bool(re.search(r"[（(]1[）)]", s) and re.search(r"[（(]2[）)]", s))
    if has_expr and has_unit and multi:
        return "多问多解+含过程算式+含单位"
    if has_expr and has_unit:
        return "含过程算式+含单位"
    if has_expr:
        return "含过程算式（无单位）"
    if has_unit:
        return "仅含单位"
    return "其它"


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def cid_key(cid: str):
    m = re.match(r"G(\d+)-(\d+)$", cid)
    return (int(m.group(1)), int(m.group(2))) if m else (99, 999)


def main():
    with open(GOLDEN, encoding="utf-8-sig", newline="") as f:
        golden = {r["case_id"]: r for r in csv.DictReader(f)}
    with open(RESULTS, encoding="utf-8-sig", newline="") as f:
        results = {r["case_id"]: r for r in csv.DictReader(f)}
    with open(OLD16, encoding="utf-8-sig", newline="") as f:
        old_ids = {r["case_id"] for r in csv.DictReader(f)}

    assert len(golden) == 385, f"golden_385 应为 385 条，实际 {len(golden)}"
    assert set(golden) == set(results), "两份文件 case_id 不一致"

    fn = [cid for cid in golden
          if golden[cid]["gold_verdict"] == "correct" and results[cid]["sys_correct"] == "False"]
    fn.sort(key=cid_key)

    assert len(fn) == 59, f"FN 应为 59 条，实际 {len(fn)}"
    assert old_ids.issubset(set(fn)), "旧 16 条应全部包含在 59 条中"
    n_old = len([c for c in fn if c in old_ids])
    n_new = len(fn) - n_old
    assert (n_old, n_new) == (16, 43), (n_old, n_new)

    rows = []
    for i, cid in enumerate(fn, 1):
        g, r = golden[cid], results[cid]
        rows.append({
            "序号": i,
            "case_id": cid,
            "年级": g["grade"],
            "题型": g["qtype"],
            "满分": g["full_score"],
            "标准答案": g["expected"],
            "学生作答(正确)": g["student_input"],
            "金标判定": g["gold_verdict"],
            "金标得分": g["gold_score"],
            "系统判对": r["sys_correct"],
            "系统得分": r["sys_score"],
            "误判类别": classify(g["student_input"]),
            "来源批次": "12-15旧100" if cid in old_ids else "12-16新增285",
            "金标备注": g["note"],
        })

    cols = ["序号", "case_id", "年级", "题型", "满分", "标准答案", "学生作答(正确)",
            "金标判定", "金标得分", "系统判对", "系统得分", "误判类别", "来源批次", "金标备注"]
    with open(OUT, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)

    print(f"[OK] FN={len(fn)}（旧 {n_old} + 新 {n_new}） → {OUT}")
    print("年级:", dict(sorted(Counter(r["年级"] for r in rows).items(), key=lambda kv: int(kv[0]))))
    print("题型:", dict(Counter(r["题型"] for r in rows)))
    print("误判类别:", dict(Counter(r["误判类别"] for r in rows)))
    print("来源批次:", dict(Counter(r["来源批次"] for r in rows)))
    print("新增285 误判类别:", dict(Counter(r["误判类别"] for r in rows if r["来源批次"] == "12-16新增285")))
    print("sha256:", sha256_file(OUT))
    print("md5   :", hashlib.md5(open(OUT, "rb").read()).hexdigest())


if __name__ == "__main__":
    sys.exit(main())
