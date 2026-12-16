# -*- coding: utf-8 -*-
"""对比 385 实跑结果：整体 / 旧 100 / 新增 285，并定位假阳性、过判、假阴性。"""
import csv, collections, os

BASE = os.path.dirname(os.path.abspath(__file__))
gold = {r["case_id"]: r for r in csv.DictReader(open(os.path.join(BASE, "golden_385.csv"), encoding="utf-8-sig"))}
res = {r["case_id"]: r for r in csv.DictReader(open(os.path.join(BASE, "grading_results_20261216.csv"), encoding="utf-8-sig"))}


def sysb(r):
    return r["sys_correct"].strip().lower() == "true"


rows = [(cid, gold[cid], res[cid]) for cid in gold if cid in res]
old_ids = set()
for cid in gold:
    g = gold[cid]
    seq = int(cid.split("-")[1])
    # 基线 100 条年级分布：1~4 年级各 17 条、5~6 年级各 16 条
    limit = 17 if g["grade"] in ("1", "2", "3", "4") else 16
    if seq <= limit:
        old_ids.add(cid)
old = [x for x in rows if x[0] in old_ids]
new = [x for x in rows if x[0] not in old_ids]


def metrics(sub):
    tp = tn = fp = fn = n = 0
    for cid, g, r in sub:
        if not r["sys_correct"].strip() or g["gold_verdict"] == "unscoreable":
            continue
        n += 1
        gc = g["gold_verdict"] == "correct"
        sc = sysb(r)
        if gc and sc:
            tp += 1
        elif (not gc) and (not sc):
            tn += 1
        elif (not gc) and sc:
            fp += 1
        else:
            fn += 1
    return {
        "n": n, "tp": tp, "tn": tn, "fp": fp, "fn": fn,
        "agree": round((tp + tn) / n * 100, 2) if n else 0,
        "fnr": round(fn / (fn + tp) * 100, 2) if fn + tp else 0,
        "fpr": round(fp / (fp + tn) * 100, 2) if fp + tn else 0,
    }


print("ALL   ", metrics(rows))
print("OLD100", metrics(old))
print("NEW285", metrics(new))

print("\nFP:")
for cid, g, r in rows:
    if r["sys_correct"].strip() and g["gold_verdict"] in ("incorrect", "partial") and sysb(r):
        print(" ", cid, g["qtype"], g["grade"], g["gold_verdict"], g["gold_score"], "/", g["full_score"],
              "|", g["stem"][:30], "|", g["student_input"][:30], "| sys_score", r["sys_score"])

print("\nOVER:")
for cid, g, r in rows:
    try:
        gs = float(g["gold_score"] or 0)
    except ValueError:
        gs = 0
    if gs == 0 and r["sys_score"] and float(r["sys_score"]) > 0:
        print(" ", cid, g["gold_verdict"], g["grade"], g["qtype"],
              "|", g["student_input"][:40], "| sys_score", r["sys_score"], "| cause", g["gold_cause"])

fns = [(cid, g, r) for cid, g, r in rows if g["gold_verdict"] == "correct" and r["sys_correct"].strip() and not sysb(r)]
print("\nFN total", len(fns), "old", sum(1 for cid, g, r in fns if cid in old_ids), "new", sum(1 for cid, g, r in fns if cid not in old_ids))
print("FN new by qtype:", dict(collections.Counter(g["qtype"] for cid, g, r in fns if cid not in old_ids)))
print("FN all by qtype:", dict(collections.Counter(g["qtype"] for cid, g, r in fns)))
print("FN all by grade:", dict(sorted(collections.Counter(g["grade"] for cid, g, r in fns).items())))

old_mis = [cid for cid, g, r in rows if cid in old_ids and r["sys_correct"].strip()
           and g["gold_verdict"] != "unscoreable" and (g["gold_verdict"] == "correct") != sysb(r)]
print("\nOLD mismatch ids:", old_mis)

print("\nNEW FN list:")
for cid, g, r in fns:
    if cid not in old_ids:
        print(cid, g["qtype"], g["grade"], g["full_score"], "|", g["stem"][:46].replace("\n", " "),
              "| exp:", g["expected"][:18], "| stu:", g["student_input"][:40].replace("\n", " "))

# 按判定分组的一致率
for v in ("correct", "incorrect", "partial"):
    ids = [cid for cid in gold if gold[cid]["gold_verdict"] == v]
    n = sum(1 for cid in ids if res.get(cid, {}).get("sys_correct", "").strip())
    ok = sum(1 for cid in ids if res.get(cid, {}).get("sys_correct", "").strip()
             and (sysb(res[cid]) == (v == "correct")))
    print(f"verdict={v}: {ok}/{n} = {ok/n*100:.2f}%")
