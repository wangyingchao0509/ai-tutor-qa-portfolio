#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""教研抽检抽样脚本：从 golden_new_285.csv 分层随机抽 36 条。

设计（写死在脚本里，任何改动须走 CR）：
- 总体：golden_new_285.csv（285 条，测试方拟制，待教研抽检）
- 抽样：6 个年级 × 每级 6 条
        每级配额：correct 2 / incorrect 2 / partial 1 / unscoreable 1
- 约束：36 条须覆盖 7 种 qtype（计算题/应用题/填空题/判断题/图形题/应用题（两问）/数值填空）
- 随机：random.Random(SEED)，SEED=20261216；若当次抽样未满足题型覆盖约束，
        则按 attempt = 1, 2, ... 用同一 seed 派生重抽（尝试序号记入 manifest，保证可复现）
- 输出：抽检清单_36_manifest.json、教研复核表_36条_建议对照版.csv、教研盲评表_36条_独立判定版.csv

用法：python3 sample_36.py [--src golden_new_285.csv] [--outdir .]
"""
import argparse
import csv
import hashlib
import json
import random
import sys
from collections import Counter, defaultdict

SEED = 20261216
QUOTA = [("correct", 2), ("incorrect", 2), ("partial", 1), ("unscoreable", 1)]
GRADES = ["1", "2", "3", "4", "5", "6"]
REQUIRED_QTYPES = {"计算题", "应用题", "填空题", "判断题", "图形题", "应用题（两问）", "数值填空"}


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def md5_file(path: str) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def load_rows(src: str):
    with open(src, "r", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        if "case_id" not in r:
            raise SystemExit("源文件缺少 case_id 列")
    return rows


def draw_once(rows, attempt: int):
    rng = random.Random(SEED + attempt)
    pools = defaultdict(list)
    for r in rows:
        pools[(r["grade"], r["gold_verdict"])].append(r)
    picked = []
    for g in GRADES:
        for verdict, k in QUOTA:
            pool = sorted(pools[(g, verdict)], key=lambda r: r["case_id"])
            if len(pool) < k:
                raise SystemExit(f"池子不足：grade={g} verdict={verdict} 有 {len(pool)} 条，需 {k} 条")
            picked.extend(rng.sample(pool, k))
    return picked


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default="golden_new_285.csv")
    ap.add_argument("--outdir", default=".")
    args = ap.parse_args()

    rows = load_rows(args.src)
    if len(rows) != 285:
        raise SystemExit(f"期望 285 条，实际 {len(rows)} 条，源文件不对？")

    chosen, used_attempt = None, None
    for attempt in range(0, 200):
        picked = draw_once(rows, attempt)
        qtypes = {r["qtype"] for r in picked}
        if REQUIRED_QTYPES.issubset(qtypes):
            chosen, used_attempt = picked, attempt
            break
    if chosen is None:
        raise SystemExit("200 次尝试内未抽到覆盖全部 7 种题型的组合，请调 SEED 或放宽配额")

    # 按年级、case_id 排序，便于教研按年级看
    chosen.sort(key=lambda r: (int(r["grade"]), r["case_id"]))
    assert len({r["case_id"] for r in chosen}) == 36

    manifest = {
        "purpose": "教研抽检 golden_new_285.csv（E6 门禁签字前置）",
        "source_file": args.src,
        "source_sha256": sha256_file(args.src),
        "source_n": len(rows),
        "seed": SEED,
        "attempt": used_attempt,
        "sample_n": len(chosen),
        "sampling_rate": round(len(chosen) / len(rows), 4),
        "design": "6 个年级 × 每级 6 条（correct 2 / incorrect 2 / partial 1 / unscoreable 1），且覆盖 7 种题型",
        "quota_per_grade": dict(QUOTA),
        "verdict_dist_sample": dict(Counter(r["gold_verdict"] for r in chosen)),
        "verdict_dist_population": dict(Counter(r["gold_verdict"] for r in rows)),
        "grade_dist_sample": dict(Counter(r["grade"] for r in chosen)),
        "qtype_dist_sample": dict(Counter(r["qtype"] for r in chosen)),
        "qtypes_required": sorted(REQUIRED_QTYPES),
        "qtypes_covered": sorted({r["qtype"] for r in chosen}),
        "case_ids": [r["case_id"] for r in chosen],
        "reviewer_roles": "教研（建议 2 人独立盲评 18+18 或各评 36 条，分歧仲裁）",
        "generated_by": "sample_36.py",
    }

    out_full = f"{args.outdir}/教研复核表_36条_建议对照版.csv"
    out_blind = f"{args.outdir}/教研盲评表_36条_独立判定版.csv"

    cols_full = [
        "序号", "case_id", "年级", "题型", "题干", "学生作答", "满分",
        "建议标准答案", "建议判定", "建议得分", "建议错因", "测试方备注",
        "是否同意(同意/应修改/无法判断)", "教研判定", "教研得分", "教研错因", "依据或备注", "复核人", "日期",
    ]
    cols_blind = [
        "序号", "case_id", "年级", "题型", "题干", "学生作答", "满分",
        "教研判定(correct/partial/incorrect/unscoreable)", "教研得分", "教研错因(概念/计算/审题/符号/空)", "依据或备注", "复核人", "日期",
    ]
    with open(out_full, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(cols_full)
        for i, r in enumerate(chosen, 1):
            w.writerow([
                i, r["case_id"], r["grade"], r["qtype"], r["stem"], r["student_input"], r["full_score"],
                r["expected"], r["gold_verdict"], r["gold_score"], r["gold_cause"], r["note"],
                "", "", "", "", "", "", "",
            ])
    with open(out_blind, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(cols_blind)
        for i, r in enumerate(chosen, 1):
            w.writerow([
                i, r["case_id"], r["grade"], r["qtype"], r["stem"], r["student_input"], r["full_score"],
                "", "", "", "", "", "",
            ])

    manifest["outputs"] = {
        out_full.split("/")[-1]: {"sha256": sha256_file(out_full), "md5": md5_file(out_full), "rows": 36},
        out_blind.split("/")[-1]: {"sha256": sha256_file(out_blind), "md5": md5_file(out_blind), "rows": 36},
    }
    with open(f"{args.outdir}/抽检清单_36_manifest.json", "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)

    print(f"[OK] seed={SEED} attempt={used_attempt} n={len(chosen)} rate={manifest['sampling_rate']:.1%}")
    print("verdict:", manifest["verdict_dist_sample"])
    print("qtype:", manifest["qtype_dist_sample"])
    for name, meta in manifest["outputs"].items():
        print(f"  {name}  sha256={meta['sha256'][:16]}…  md5={meta['md5'][:12]}…")


if __name__ == "__main__":
    main()
