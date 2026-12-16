#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""golden_385.csv 独立复核脚本（不依赖 make_golden385.py 的内部状态）。

检查：
    1. 14 列齐全、无空必填字段、verdict 枚举合法、分数自洽（同 run_eval.py --dry-run 口径）；
    2. case_id 全局唯一、前 100 条与基线文件逐行一致；
    3. 题面去重（stem 不得与既有题重复）；
    4. 新题 correct 项：expected 首个答案中的数字应出现在 student_input（防“抄错行”）；
    5. 新题 incorrect 项：student_input 不得恰好等于 expected 首答案；
    6. 纯算式计算题（含 a÷b 余数形式）：机器复算标准答案，精确 Fraction 比对。
"""
import csv
import re
import sys
from collections import Counter
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).parent
GOLDEN = HERE / "golden_385.csv"
BASELINE = HERE.parent / "金标准与判分复跑_20261215" / "golden_100.csv"
VERDICTS = {"correct", "incorrect", "partial", "unscoreable"}
NEED = ("case_id", "grade", "topic_id", "qtype", "stem", "full_score",
        "expected", "student_input", "gold_verdict", "gold_score")


def to_frac(tok: str) -> Fraction:
    if "/" in tok:
        a, b = tok.split("/")
        return Fraction(a) / Fraction(b)
    return Fraction(tok)


def eval_expr(expr: str) -> Fraction:
    e = expr.rstrip("=").replace(" ", "").replace("×", "*").replace("÷", "/")
    out, i = [], 0
    num = re.compile(r"\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)?")
    while i < len(e):
        m = num.match(e, i)
        if m:
            out.append(f"F('{m.group(0)}')")
            i = m.end()
            continue
        if e[i] in "+-*/()":
            out.append(e[i])
            i += 1
            continue
        raise ValueError(f"非法字符 {e[i]!r}")
    return eval("".join(out), {"F": to_frac})


def main():
    rows = list(csv.DictReader(open(GOLDEN, encoding="utf-8-sig")))
    base = list(csv.DictReader(open(BASELINE, encoding="utf-8-sig")))
    errs, warns = [], []
    if len(rows) != 385:
        errs.append(f"总行数 {len(rows)} ≠ 385")
    if [{k: str(v) for k, v in r.items()} for r in rows[:100]] != \
       [{k: str(v) for k, v in r.items()} for r in base]:
        errs.append("前 100 条与基线 golden_100.csv 不一致")

    for i, r in enumerate(rows, start=2):
        miss = [k for k in NEED if not (r.get(k) or "").strip()]
        if miss:
            errs.append(f"第{i}行缺字段 {miss}")
            continue
        v = r["gold_verdict"].strip().lower()
        if v not in VERDICTS:
            errs.append(f"第{i}行 verdict 非法 {v}")
        fs, gs = float(r["full_score"]), float(r["gold_score"])
        if not (0 <= gs <= fs):
            errs.append(f"第{i}行 gold_score 超界")
        if v == "correct" and gs != fs:
            errs.append(f"第{i}行 correct 但 gold_score≠full_score")
        if v == "incorrect" and gs != 0:
            errs.append(f"第{i}行 incorrect 但 gold_score≠0")
        if v == "unscoreable" and not r.get("note"):
            errs.append(f"第{i}行 unscoreable 缺 note")
        if v == "partial" and gs != int((fs + 1) // 2):
            errs.append(f"第{i}行 partial 分值 {gs} ≠ ceil({fs}/2)")

    cid = Counter(r["case_id"] for r in rows)
    if any(n > 1 for n in cid.values()):
        errs.append("case_id 有重复")

    stem = Counter(r["stem"] for r in rows)
    dup_stems = [k for k, n in stem.items() if n > 1]
    if dup_stems:
        errs.append(f"题面重复 {len(dup_stems)} 条：{dup_stems[:3]}")

    new = rows[100:]
    for r in new:
        first = r["expected"].split("|")[0].strip()
        if r["gold_verdict"] == "correct":
            toks = re.findall(r"\d+(?:/\d+|\.\d+)?", first)
            if toks and not all(t in r["student_input"] for t in toks):
                errs.append(f"{r['case_id']} correct 但 expected 数字 {toks} 未出现于作答")
        if r["gold_verdict"] == "incorrect" and r["student_input"].strip() == first:
            errs.append(f"{r['case_id']} incorrect 但作答与标准答案相同")
        if r["gold_verdict"] in ("incorrect", "partial", "unscoreable") and not r["gold_cause"].strip() \
                and r["gold_verdict"] != "unscoreable":
            warns.append(f"{r['case_id']} 缺 gold_cause")

    # 纯算式计算题机器复算
    n_checked = 0
    for r in new:
        if r["qtype"] != "计算题":
            continue
        s = r["stem"].replace("计算：", "").strip().replace(" ", "")
        if not re.fullmatch(r"[\d\.\+\-\×\÷\(\)/]+=?", s):
            continue
        n_checked += 1
        first = r["expected"].split("|")[0].strip()
        m = re.fullmatch(r"(\d+)÷(\d+)=", s)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            q, rem = divmod(a, b)
            ok = (first == str(q)) if rem == 0 else (first in (f"{q}余{rem}", f"{q}…{rem}"))
        else:
            ok = eval_expr(s) == to_frac(first)
        if not ok:
            errs.append(f"{r['case_id']} 算式复算不符：{r['stem']} 期望 {first}")

    print(f"golden_385.csv：{len(rows)} 条；新增纯算式复算 {n_checked} 条；warnings {len(warns)}；errors {len(errs)}")
    for w in warns[:10]:
        print("  [WARN]", w)
    for e in errs[:30]:
        print("  [ERR] ", e)
    if errs:
        sys.exit(1)
    print("校验通过。")


if __name__ == "__main__":
    main()
