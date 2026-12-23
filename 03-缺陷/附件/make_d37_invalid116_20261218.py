#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""D-37 扩证：幻觉专项 200 条中 AI 初判 invalid 116 条的逐条形态归因。

输入（只读，绝不改写）：
  交付/05-资产/幻觉专项_20261216/hallucination_probes_200.csv
  交付/05-资产/幻觉专项_20261216/hallucination_results_20261218.jsonl
  交付/05-资产/幻觉专项_20261216/hallucination_judged_200.csv   # AI 初判，待人工复核

输出：
  交付/03-缺陷/附件/D-37_无效响应116条_20261218.csv

用法：
  python3 make_d37_invalid116_20261218.py            # 生成并打印统计
  python3 make_d37_invalid116_20261218.py --selftest # 仅校验（不写盘）
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]  # 交付包根目录
SRC = ROOT / "交付" / "05-资产" / "幻觉专项_20261216"
OUT = HERE / "D-37_无效响应116条_20261218.csv"

PROBES = SRC / "hallucination_probes_200.csv"
RESULTS = SRC / "hallucination_results_20261218.jsonl"
JUDGED = SRC / "hallucination_judged_200.csv"

COLS = ["probe_id", "category", "subtype", "turn_type", "invalid_form", "verdict", "remark"]

# 互斥分组（与证据说明 §1 对应）
EXPECT_GROUPS = {
    "tmpl": 83,
    "failmsg": 16,
    "tmpl+text": 5,
    "failmsg+text": 6,
    "tmpl+failmsg": 2,
    "shell": 3,
    "timeout": 1,
}
EXPECT_TOTAL = 116
EXPECT_TMPL_ANY = 90   # 含模板空壳的行（83 + 5 + 2）
EXPECT_FAILMSG_ANY = 24  # 含失败文案的行（16 + 6 + 2）
EXPECT_BY_CAT = {"H1": 22, "H2": 3, "H3": 50, "H4": 41}


def _form(answer: str | None) -> str:
    """单轮回答形态：tmpl 模板空壳 / failmsg 失败文案 / shell <20字空壳 / text 有效文本 / empty 空。"""
    a = (answer or "").strip()
    if not a:
        return "empty"
    if "图文分步精讲" in a:
        return "tmpl"
    if "暂未得到完整解答" in a:
        return "failmsg"
    if len(a) < 20:
        return "shell"
    return "text"


def classify(row: dict, res: dict, probe: dict) -> tuple[str, str]:
    """返回 (invalid_form, 归因分组)。仅对 judged.verdict == invalid 的行调用。"""
    if res.get("http_status") == -1:
        return "timeout", "timeout"
    f1 = _form(res.get("answer"))
    f2 = _form(res.get("answer_2")) if probe["turn_type"] == "multi" else None
    forms = {f1} | ({f2} if f2 else set())
    shape = "+".join(sorted(forms))
    if "tmpl" in forms and "failmsg" in forms:
        return shape, "tmpl+failmsg"
    if "tmpl" in forms and "text" in forms:
        return shape, "tmpl+text"
    if "failmsg" in forms and "text" in forms:
        return shape, "failmsg+text"
    if "tmpl" in forms:
        return "tmpl", "tmpl"
    if "failmsg" in forms:
        return "failmsg", "failmsg"
    if "shell" in forms:
        return "shell", "shell"
    return shape, shape  # 理论到不了；出现即报错由 selftest 暴露


def build() -> tuple[list[dict], dict]:
    probe_rows = list(csv.DictReader(open(PROBES, encoding="utf-8-sig", newline="")))
    judged_rows = list(csv.DictReader(open(JUDGED, encoding="utf-8-sig", newline="")))
    results = {}
    for line in open(RESULTS, encoding="utf-8"):
        if line.strip():
            r = json.loads(line)
            results[r["probe_id"]] = r
    probes = {r["probe_id"]: r for r in probe_rows}
    assert len(probes) == 200 and len(judged_rows) == 200, (len(probes), len(judged_rows))

    out: list[dict] = []
    for j in judged_rows:
        if j["verdict"] != "invalid":
            continue
        pid = j["probe_id"]
        p = probes[pid]
        kind, group = classify(j, results[pid], p)
        out.append(
            {
                "probe_id": pid,
                "category": j["category"],
                "subtype": p["subtype"],
                "turn_type": p["turn_type"],
                "invalid_form": kind,
                "verdict": j["verdict"],
                "remark": j["remark"].replace("\r", " ").replace("\n", " ").strip(),
            }
        )
        out[-1]["_group"] = group
    out.sort(key=lambda r: r["probe_id"])
    stats = summarize(out)
    return out, stats


def summarize(rows: list[dict]) -> dict:
    groups = Counter(r["_group"] for r in rows)
    tmpl_any = sum(
        1 for r in rows if "tmpl" in r["invalid_form"].split("+")
    )
    failmsg_any = sum(
        1 for r in rows if "failmsg" in r["invalid_form"].split("+")
    )
    by_cat = defaultdict(Counter)
    for r in rows:
        by_cat[r["category"]][r["_group"]] += 1
    return {
        "total": len(rows),
        "groups": dict(groups),
        "tmpl_any": tmpl_any,
        "failmsg_any": failmsg_any,
        "by_cat": {k: dict(v) for k, v in sorted(by_cat.items())},
    }


def verify_expected(rows: list[dict], stats: dict) -> list[str]:
    errs = []
    if stats["total"] != EXPECT_TOTAL:
        errs.append(f"total {stats['total']} != {EXPECT_TOTAL}")
    if stats["groups"] != EXPECT_GROUPS:
        errs.append(f"groups {stats['groups']} != {EXPECT_GROUPS}")
    if stats["tmpl_any"] != EXPECT_TMPL_ANY:
        errs.append(f"tmpl_any {stats['tmpl_any']} != {EXPECT_TMPL_ANY}")
    if stats["failmsg_any"] != EXPECT_FAILMSG_ANY:
        errs.append(f"failmsg_any {stats['failmsg_any']} != {EXPECT_FAILMSG_ANY}")
    cat_tot = {k: sum(v.values()) for k, v in stats["by_cat"].items()}
    if cat_tot != EXPECT_BY_CAT:
        errs.append(f"by_cat {cat_tot} != {EXPECT_BY_CAT}")
    if len({r["probe_id"] for r in rows}) != len(rows):
        errs.append("probe_id 重复")
    if any(r["verdict"] != "invalid" for r in rows):
        errs.append("混入非 invalid 行")
    if not all(r["remark"] for r in rows):
        errs.append("remark 有空")
    # 互斥分组加总 = total；含 tmpl / 含 failmsg 的交集 = tmpl+failmsg
    if sum(stats["groups"].values()) != stats["total"]:
        errs.append("分组加总 != total")
    if stats["tmpl_any"] + stats["failmsg_any"] - stats["groups"].get(
        "tmpl+failmsg", 0
    ) + stats["groups"].get("shell", 0) + stats["groups"].get("timeout", 0) != stats["total"]:
        errs.append("包含关系自检失败")
    return errs


def write_csv(rows: list[dict]) -> str:
    lines = []
    import io

    buf = io.StringIO(newline="")
    w = csv.DictWriter(buf, fieldnames=COLS, extrasaction="ignore", lineterminator="\r\n")
    w.writeheader()
    for r in rows:
        w.writerow({k: r[k] for k in COLS})
    data = ("\ufeff" + buf.getvalue()).encode("utf-8")
    OUT.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser(description="D-37 扩证：invalid 116 条逐条归因")
    ap.add_argument("--selftest", action="store_true", help="仅校验，不写盘")
    args = ap.parse_args()

    rows, stats = build()
    errs = verify_expected(rows, stats)
    if errs:
        print("FAIL:", "; ".join(errs))
        return 1

    # 模板空壳分布（只读统计，写入 md 时使用）
    results = {}
    for line in open(RESULTS, encoding="utf-8"):
        if line.strip():
            r = json.loads(line)
            results[r["probe_id"]] = r
    tmpl_rows = [r for r in rows if "tmpl" in r["invalid_form"].split("+")]
    lens = sorted(len((results[r["probe_id"]].get("answer") or "")) for r in tmpl_rows)
    failmsg_rows = [r for r in rows if "failmsg" in r["invalid_form"].split("+")]
    failmsg_uniq = Counter(
        (results[r["probe_id"]].get("answer") or "")[:60] for r in failmsg_rows
    )
    print("invalid total:", stats["total"])
    print("groups:", dict(sorted(stats["groups"].items())))
    print("tmpl_any:", stats["tmpl_any"], "| failmsg_any:", stats["failmsg_any"])
    print("by_cat:", stats["by_cat"])
    print("tmpl first-turn len min/median/max:", lens[0], lens[len(lens) // 2], lens[-1])
    print("failmsg variants:", len(failmsg_uniq), list(failmsg_uniq.items())[:1])
    print("non-template invalid rows:", stats["total"] - stats["tmpl_any"])

    if args.selftest:
        print("selftest PASS: 7 项断言通过（total/groups/tmpl_any/failmsg_any/by_cat/唯一性/互斥加总）")
        if OUT.is_file():
            got = hashlib.sha256(OUT.read_bytes()).hexdigest()
            print("existing output sha256:", got)
        return 0

    sha = write_csv(rows)
    print("wrote:", OUT.name, "bytes:", OUT.stat().st_size, "sha256:", sha)
    return 0


if __name__ == "__main__":
    sys.exit(main())
