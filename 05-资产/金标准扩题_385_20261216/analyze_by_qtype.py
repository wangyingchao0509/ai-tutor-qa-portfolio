# -*- coding: utf-8 -*-
"""按题型 / 年级 / 判定拆 385 实跑结果，并统计新增 285 的失配根因分布。"""
import csv, os, collections

BASE = os.path.dirname(os.path.abspath(__file__))
gold = {r["case_id"]: r for r in csv.DictReader(open(os.path.join(BASE, "golden_385.csv"), encoding="utf-8-sig"))}
res = {r["case_id"]: r for r in csv.DictReader(open(os.path.join(BASE, "grading_results_20261216.csv"), encoding="utf-8-sig"))}


def sysb(r):
    return r["sys_correct"].strip().lower() == "true"


def is_old(cid):
    g = gold[cid]
    return int(cid.split("-")[1]) <= (17 if g["grade"] in ("1", "2", "3", "4") else 16)


rows = [(cid, gold[cid], res[cid]) for cid in gold if cid in res and res[cid]["sys_correct"].strip()
        and gold[cid]["gold_verdict"] != "unscoreable"]


def table(keyfn, title):
    print(f"\n== {title} ==")
    buckets = collections.defaultdict(list)
    for cid, g, r in rows:
        buckets[keyfn(cid, g)].append((cid, g, r))
    for k in sorted(buckets, key=lambda x: str(x)):
        sub = buckets[k]
        tp = sum(1 for _, g, r in sub if g["gold_verdict"] == "correct" and sysb(r))
        fn = sum(1 for _, g, r in sub if g["gold_verdict"] == "correct" and not sysb(r))
        fp = sum(1 for _, g, r in sub if g["gold_verdict"] != "correct" and sysb(r))
        tn = sum(1 for _, g, r in sub if g["gold_verdict"] != "correct" and not sysb(r))
        n = len(sub)
        print(f"  {k}: n={n} 一致={(tp+tn)/n*100:.1f}% TP={tp} FN={fn} FP={fp} TN={tn}")


table(lambda cid, g: g["qtype"], "按题型")
table(lambda cid, g: g["grade"], "按年级")
table(lambda cid, g: "旧100" if is_old(cid) else "新增285", "旧100 vs 新增285")
table(lambda cid, g: ("新增285-" if not is_old(cid) else "旧100-") + g["qtype"], "批次×题型")

# 新增 correct 题的 student_input 形态分布
new_correct = [g for cid, g, r in rows if not is_old(cid) and g["gold_verdict"] == "correct"]
print("\n新增 correct 题数:", len(new_correct))
pat = collections.Counter()
for g in new_correct:
    s = g["student_input"]
    has_eq = "=" in s
    has_paren = "（" in s or "(" in s
    multi = ";" in g["expected"] or "；" in s
    pat[(g["qtype"], "算式" if has_eq else "纯答案", "带括号单位" if has_paren else "无括号")] += 1
for k, v in sorted(pat.items()):
    print("  ", k, v)

# 新增 incorrect 的错因分布
new_inc = [g for cid, g, r in rows if not is_old(cid) and g["gold_verdict"] in ("incorrect", "partial")]
print("\n新增 负例数:", len(new_inc), " 错因:", dict(collections.Counter(g["gold_cause"] for g in new_inc).most_common(12)))
