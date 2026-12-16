#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""合并生成 golden_385.csv（100 条基线 + 285 条新增），并做全面校验与指纹登记。

用法：
    python make_golden385.py [--source <golden_100.csv>]

校验内容：
    1. 原 100 条逐条原样保留（与源文件逐行比对，不改一字）；
    2. 新增 285 条字段齐全、枚举合法、分数自洽（correct=满分 / incorrect=0 /
       unscoreable 带 note / partial 取 ceil(full/2)）；
    3. 分层配额：年级、题型、金标判定与设计配额完全一致；
    4. 负例（incorrect+partial）≥ 183；
    5. 输出 SHA-256 / MD5 指纹与分布清单（golden_385_manifest.json）。
"""
import argparse
import csv
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))

import new_items_g1  # noqa: E402
import new_items_g2  # noqa: E402
import new_items_g3  # noqa: E402
import new_items_g4  # noqa: E402
import new_items_g5  # noqa: E402
import new_items_g6  # noqa: E402

MODULES = [new_items_g1, new_items_g2, new_items_g3, new_items_g4, new_items_g5, new_items_g6]

FIELDS = ["case_id", "question_id", "grade", "semester", "topic_id", "qtype", "stem",
          "full_score", "expected", "student_input", "gold_verdict", "gold_score",
          "gold_cause", "note"]
VERDICTS = {"correct", "incorrect", "partial", "unscoreable"}
ALLOWED_FULL = {4, 5, 6, 8, 10}
ALLOWED_SEM = {"上", "下"}

# 设计配额（new_285）
GRADE_NEW = {1: 49, 2: 49, 3: 49, 4: 48, 5: 45, 6: 45}
QTYPE_NEW = {"计算题": 84, "应用题": 82, "应用题（两问）": 8, "填空题": 49,
             "判断题": 37, "图形题": 17, "数值填空": 8}
VERDICT_NEW = {"correct": 114, "incorrect": 123, "partial": 20, "unscoreable": 28}
# 目标合计（385）
GRADE_TARGET = {1: 66, 2: 66, 3: 66, 4: 65, 5: 61, 6: 61}
QTYPE_TARGET = {"计算题": 135, "应用题": 102, "应用题（两问）": 10, "填空题": 61,
                "判断题": 46, "图形题": 21, "数值填空": 10}
VERDICT_TARGET = {"correct": 154, "incorrect": 166, "partial": 27, "unscoreable": 38}
MIN_NEGATIVES = 183

ALLOWED_TOPICS = {
    1: {"cnm_p001", "cnm_p006", "cnm_p018", "cnm_p036"},
    2: {"cnm_p037", "cnm_p038", "cnm_p052", "cnm_p054", "cnm_p060"},
    3: {"cnm_p056", "cnm_p088", "cnm_p091"},
    4: {"cnm_p086", "cnm_p104", "cnm_p105", "cnm_p106", "cnm_p107", "cnm_p110",
        "cnm_p118", "cnm_p122", "cnm_p125"},
    5: {"cnm_p098", "cnm_p132", "cnm_p134", "cnm_p135", "cnm_p137", "cnm_p143",
        "cnm_p145", "cnm_p150", "cnm_p165"},
    6: {"cnm_p136", "cnm_p179", "cnm_p183", "cnm_p185", "cnm_p188", "cnm_p190",
        "cnm_p192", "cnm_p194", "cnm_p210", "cnm_p212"},
}


def gold_score_of(verdict: str, full: int) -> int:
    if verdict == "correct":
        return full
    if verdict in ("incorrect", "unscoreable"):
        return 0
    if verdict == "partial":
        return (full + 1) // 2  # ceil(full / 2)
    raise ValueError(verdict)


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def md5_of(path: Path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest()


def build_new_rows(start_seq):
    errs = []
    rows = []
    seq = {g: start_seq.get(g, 0) for g in ALLOWED_TOPICS}
    for mod in MODULES:
        g = mod.GRADE
        for i, t in enumerate(mod.ITEMS, start=1):
            if len(t) != 10:
                errs.append(f"G{g} 第{i}条字段个数={len(t)}（应为 10）")
                continue
            qtype, sem, topic, full, stem, exp, inp, verdict, cause, note = t
            seq[g] += 1
            cid = f"G{g}-{seq[g]}"
            if cid in {r["case_id"] for r in rows}:
                errs.append(f"{cid} 编号重复")
            if qtype not in QTYPE_NEW:
                errs.append(f"{cid} qtype 非法：{qtype}")
            if sem not in ALLOWED_SEM:
                errs.append(f"{cid} semester 非法：{sem}")
            if topic not in ALLOWED_TOPICS[g]:
                errs.append(f"{cid} topic_id {topic} 不属于 {g} 年级既有知识点")
            if full not in ALLOWED_FULL:
                errs.append(f"{cid} full_score={full} 不在 {sorted(ALLOWED_FULL)}")
            if verdict not in VERDICTS:
                errs.append(f"{cid} verdict 非法：{verdict}")
            for name, val in (("stem", stem), ("expected", exp), ("student_input", inp)):
                if not str(val).strip():
                    errs.append(f"{cid} {name} 为空")
            if verdict == "unscoreable" and not str(note).strip():
                errs.append(f"{cid} unscoreable 缺 note")
            if verdict == "incorrect" and not str(cause).strip():
                errs.append(f"{cid} incorrect 缺 gold_cause")
            if verdict == "partial" and not str(cause).strip():
                errs.append(f"{cid} partial 缺 gold_cause")
            rows.append({
                "case_id": cid, "question_id": f"PENDING-{cid}", "grade": g,
                "semester": sem, "topic_id": topic, "qtype": qtype, "stem": stem,
                "full_score": full, "expected": exp, "student_input": inp,
                "gold_verdict": verdict, "gold_score": gold_score_of(verdict, full),
                "gold_cause": cause, "note": note,
            })
    return rows, seq, errs


def load_source(path: Path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        r = csv.DictReader(f)
        if r.fieldnames != FIELDS:
            raise SystemExit(f"源文件表头不符：{r.fieldnames}")
        return list(r)


def _norm(row):
    return {k: str(v) for k, v in row.items()}


def assert_same_rows(a, b, label):
    if len(a) != len(b):
        raise SystemExit(f"{label} 行数不一致：{len(a)} vs {len(b)}")
    for i, (x, y) in enumerate(zip(a, b), start=1):
        if _norm(x) != _norm(y):
            raise SystemExit(f"{label} 第 {i} 行被改动：{x} -> {y}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", default=str(HERE.parent / "金标准与判分复跑_20261215" / "golden_100.csv"))
    args = ap.parse_args()
    src = Path(args.source)
    if not src.exists():
        raise SystemExit(f"找不到基线文件：{src}")

    base_rows = load_source(src)
    if len(base_rows) != 100:
        raise SystemExit(f"基线应为 100 条，实际 {len(base_rows)}")
    if len({r["case_id"] for r in base_rows}) != 100:
        raise SystemExit("基线 case_id 有重复")
    max_seq = {}
    for r in base_rows:
        g = int(r["grade"])
        n = int(r["case_id"].split("-")[1])
        max_seq[g] = max(max_seq.get(g, 0), n)

    new_rows, seq, errs = build_new_rows(max_seq)
    if errs:
        print("新增条目校验失败：")
        for e in errs[:40]:
            print("  -", e)
        raise SystemExit(1)

    # 编号连续性：从基线最大序号 +1 起连续编号
    for g, rows in [(g, [r for r in new_rows if int(r["grade"]) == g]) for g in sorted(seq)]:
        nums = [int(r["case_id"].split("-")[1]) for r in rows]
        expect = list(range(max_seq[g] + 1, max_seq[g] + 1 + len(rows)))
        if nums != expect:
            raise SystemExit(f"G{g} 编号不连续：{nums[:3]}... 应为 {expect[:3]}...")

    # 配额校验（新增）
    chk = [
        ("新增年级配额", Counter(int(r["grade"]) for r in new_rows), GRADE_NEW),
        ("新增题型配额", Counter(r["qtype"] for r in new_rows), QTYPE_NEW),
        ("新增判定配额", Counter(r["gold_verdict"] for r in new_rows), VERDICT_NEW),
    ]
    for label, got, want in chk:
        got = {k: int(v) for k, v in got.items()}
        if got != want:
            print(f"{label} 不符：\n  实际 {got}\n  期望 {want}")
            raise SystemExit(1)

    all_rows = base_rows + new_rows
    # 总计分布
    vc = Counter(r["gold_verdict"] for r in all_rows)
    gc = Counter(int(r["grade"]) for r in all_rows)
    qc = Counter(r["qtype"] for r in all_rows)
    fc = Counter(int(r["full_score"]) for r in all_rows)
    negatives = vc["incorrect"] + vc["partial"]
    ok = True

    def cmp(label, got, want):
        nonlocal ok
        got = dict(got)
        if got != want:
            ok = False
            print(f"[FAIL] {label}：实际 {got} / 期望 {want}")
        else:
            print(f"[OK]   {label}：{dict(sorted(got.items()))}")

    print("\n===== 385 条总分布校验 =====")
    cmp("年级", {int(k): v for k, v in gc.items()}, GRADE_TARGET)
    cmp("题型", dict(qc), QTYPE_TARGET)
    cmp("判定", dict(vc), VERDICT_TARGET)
    print(f"[{'OK' if negatives >= MIN_NEGATIVES else 'FAIL'}]   负例（incorrect+partial）= {negatives}（门槛 ≥{MIN_NEGATIVES}）")
    if negatives < MIN_NEGATIVES:
        ok = False
    print(f"满分分布：{dict(sorted(fc.items()))}")
    if not ok:
        raise SystemExit(1)

    # 写 golden_385.csv 与新增 285 文件
    out = HERE / "golden_385.csv"
    with open(out, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(all_rows)

    out_new = HERE / "golden_new_285.csv"
    with open(out_new, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(new_rows)

    # 回读校验：原 100 条与源文件逐行完全一致
    back = load_source(out)
    assert_same_rows(back[:100], base_rows, "golden_385 前 100 条 vs 基线")
    assert_same_rows(back[100:], new_rows, "golden_385 后 285 条 vs 生成结果")

    manifest = {
        "generated_at": "2026-12-16",
        "source_baseline": str(src),
        "source_sha256": sha256_of(src),
        "source_md5": md5_of(src),
        "golden_385": {
            "file": "golden_385.csv",
            "rows": len(all_rows),
            "columns": len(FIELDS),
            "sha256": sha256_of(out),
            "md5": md5_of(out),
        },
        "golden_new_285": {
            "file": "golden_new_285.csv",
            "rows": len(new_rows),
            "sha256": sha256_of(out_new),
            "md5": md5_of(out_new),
        },
        "distributions": {
            "grade": dict(sorted((str(k), v) for k, v in gc.items())),
            "qtype": dict(qc.most_common()),
            "verdict": dict(vc),
            "full_score": {str(k): v for k, v in sorted(fc.items())},
            "semester": dict(Counter(r["semester"] for r in all_rows)),
            "topics": len({r["topic_id"] for r in all_rows}),
            "negatives": negatives,
            "positives": vc["correct"],
            "unscoreable": vc["unscoreable"],
        },
        "original_100_unchanged": True,
    }
    (HERE / "golden_385_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print("\n===== 产物 =====")
    print(f"{out}  ({len(all_rows)} 行)")
    print(f"  SHA-256 {manifest['golden_385']['sha256']}")
    print(f"  MD5     {manifest['golden_385']['md5']}")
    print(f"{out_new}  ({len(new_rows)} 行)")
    print(f"  SHA-256 {manifest['golden_new_285']['sha256']}")
    print(f"基线 golden_100.csv SHA-256 {manifest['source_sha256']}")


if __name__ == "__main__":
    main()
