# -*- coding: utf-8 -*-
"""对比旧 100 条在 12-15 与 12-16 两次实跑的逐条结果，定位差异。"""
import csv, os

BASE = os.path.dirname(os.path.abspath(__file__))
OLD_RES = os.path.join(BASE, "..", "金标准与判分复跑_20261215", "grading_results_20261215.csv")
NEW_RES = os.path.join(BASE, "grading_results_20261216.csv")
gold = {r["case_id"]: r for r in csv.DictReader(open(os.path.join(BASE, "golden_385.csv"), encoding="utf-8-sig"))}

old = {r["case_id"]: r for r in csv.DictReader(open(OLD_RES, encoding="utf-8-sig"))}
new = {r["case_id"]: r for r in csv.DictReader(open(NEW_RES, encoding="utf-8-sig"))}

print("12-15 rows:", len(old), "12-16 rows:", len(new))
diffs = []
blanks = []
for cid, o in old.items():
    n = new.get(cid)
    if n is None:
        print("MISSING in new:", cid)
        continue
    if not n["sys_correct"].strip():
        blanks.append(cid)
    if (o["sys_correct"].strip(), str(o["sys_score"]).strip()) != (n["sys_correct"].strip(), str(n["sys_score"]).strip()):
        diffs.append((cid, o["gold_verdict"], o["sys_correct"], o["sys_score"], n["sys_correct"], n["sys_score"],
                      gold[cid]["stem"][:40], gold[cid]["student_input"][:40]))

print("old-100 rows with blank sys_correct in new run:", blanks)
for b in blanks:
    print("  ", b, "| 12-15:", old[b]["gold_verdict"], old[b]["sys_correct"], old[b]["sys_score"],
          "| gold_verdict:", gold[b]["gold_verdict"], "|", gold[b]["full_score"])
print("\nvalue diffs vs 12-15:", len(diffs))
for d in diffs:
    print("  ", d)
