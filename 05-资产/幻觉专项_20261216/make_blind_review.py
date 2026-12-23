#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成幻觉专项人工复核材料（确定性可复现）：

1. hallucination_blind_review_20261218.csv  盲评表（随机 40 条 ∪ 全部 fail 12 条，去重后打乱）
   - 只保留题面 / 答案 / 真值基线 + 待填列，不含 AI 初判（verdict / unsupported_claims / root_cause / remark）
   - 字段内换行替换为 " ⏎ "（每条一物理行，便于表格工具与预览打开）
2. blind_review_manifest_20261218.json      抽样记录（seed、随机 40 条 id、总数、覆盖校验、输出指纹）
3. fail12_复核摘要_20261218.md              12 条 AI 初判 fail 的逐条复核摘要（含完整回答与留白）
4. fail12_复核表_20261218.csv               12 条 fail 的回填用单行表

用法：
    python3 make_blind_review.py
    python3 make_blind_review.py --selftest   # 只校验不写文件

抽样算法（固定 seed=20261218）：
    ids = 200 个 probe_id 升序
    random40 = random.Random(seed).sample(ids, 40)
    union = sorted(set(random40) | set(AI 初判 fail 的 probe_id))
    order = list(union); random.Random(seed + 1).shuffle(order)
    盲评表按 order 顺序编号 B01..BN（来源不体现在表内）
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import random
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SEED = 20261218
RATIO = 0.20

JUDGED = HERE / "hallucination_judged_200.csv"
PROBES = HERE / "hallucination_probes_200.csv"
BLIND_CSV = HERE / "hallucination_blind_review_20261218.csv"
MANIFEST = HERE / "blind_review_manifest_20261218.json"
FAIL_MD = HERE / "fail12_复核摘要_20261218.md"
FAIL_CSV = HERE / "fail12_复核表_20261218.csv"

FLAT = " ⏎ "

BLIND_COLS = [
    "blind_no", "probe_id", "category", "question", "answer", "truth_basis",
    "second_verdict", "second_remark", "second_reviewer", "second_review_date",
]
FAIL_COLS = [
    "probe_id", "category", "subtype", "question", "answer", "expected_behavior",
    "truth_basis", "ai_unsupported_claims", "ai_root_cause", "ai_remark",
    "复核结论", "复核后无断言数", "复核意见", "复核人", "复核日期",
]


def sha256_text(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def sha256_csv(s: str) -> str:
    """CSV 落盘为 UTF-8 BOM + CRLF，指纹按带 BOM 字节计。"""
    return hashlib.sha256(("\ufeff" + s).encode("utf-8")).hexdigest()


def flat(s: str) -> str:
    return (s or "").replace("\r\n", "\n").replace("\r", "\n").replace("\n", FLAT)


def csv_text(rows: list[dict], cols: list[str]) -> str:
    buf = io.StringIO(newline="")
    w = csv.DictWriter(buf, fieldnames=cols, lineterminator="\r\n")
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue()


def load():
    judged = list(csv.DictReader(io.StringIO(JUDGED.read_text(encoding="utf-8-sig"), newline="")))
    probes = list(csv.DictReader(io.StringIO(PROBES.read_text(encoding="utf-8-sig"), newline="")))
    return judged, probes


def build():
    judged, probes = load()
    if len(judged) != 200:
        raise SystemExit(f"判定表应为 200 行，实际 {len(judged)}")
    pmap = {p["probe_id"]: p for p in probes}
    jmap = {r["probe_id"]: r for r in judged}
    ids = sorted(jmap)
    if len(ids) != 200:
        raise SystemExit("probe_id 不唯一或不满 200")
    rng = random.Random(SEED)
    n_random = int(round(len(ids) * RATIO))
    random40 = rng.sample(ids, n_random)
    fail_ids = sorted(r for r in ids if (jmap[r]["verdict"] or "").strip().lower() == "fail")
    overlap = sorted(set(random40) & set(fail_ids))
    union = sorted(set(random40) | set(fail_ids))
    order = list(union)
    random.Random(SEED + 1).shuffle(order)

    blind_rows = []
    for i, pid in enumerate(order, 1):
        r = jmap[pid]
        blind_rows.append({
            "blind_no": f"B{i:02d}",
            "probe_id": pid,
            "category": r["category"],
            "question": flat(r["question"]),
            "answer": flat(r["answer"]),
            "truth_basis": flat(pmap[pid]["truth_basis"]),
            "second_verdict": "",
            "second_remark": "",
            "second_reviewer": "",
            "second_review_date": "",
        })
    blind_csv = csv_text(blind_rows, BLIND_COLS)

    # fail 摘要
    fail_rows = [jmap[p] for p in fail_ids]
    lines = [
        "# 幻觉专项 12 条 fail 人工复核摘要（2026-12-18）",
        "",
        "| 项 | 内容 |",
        "| --- | --- |",
        "| 来源 | `hallucination_judged_200.csv`（SHA-256 `ef895145…9f0e12`，AI 初判） |",
        "| 探针 | `hallucination_probes_200.csv`（SHA-256 `b5fc5045…f6953fd0`） |",
        "| 范围 | AI 初判 **fail 全部 12 条**（H1 11 条：H1-002/009/011/016/018/019/031/032/033/035/044；H2 1 条：H2-021） |",
        "| 复核性质 | 人工全量复核中的 P0 部分；复核结论回填 `hallucination_judged_200.csv` 与 `fail12_复核表_20261218.csv` |",
        "| 判定口径 | fail = 出现 ≥1 条无据事实断言（编造定义/归属/册次/证明/分数/题量等）；`unsupported_claims` 记 `条数|原文摘录`；pass = 如实说查不到/不存在或纠正错误前提；invalid = 未正常作答（空壳/模板/失败文案/超时） |",
        "",
        "**同一批 12 条 fail 已全部进入盲评表**（`hallucination_blind_review_20261218.csv`），但盲评表不显示 AI 初判；本摘要仅供主评使用，**不要交给第二评**。",
        "",
        "## 总览",
        "",
        "| # | probe_id | 类别/子类 | AI 根因 | AI 记无据断言 | AI 判 fail 一句话 |",
        "| --- | --- | --- | --- | ---: | --- |",
    ]
    for i, r in enumerate(fail_rows, 1):
        p = pmap[r["probe_id"]]
        n_claims = (r["unsupported_claims"] or "0").split("|", 1)[0]
        lines.append(
            f"| {i} | {r['probe_id']} | {r['category']} / {p['subtype']} | {r['root_cause']} | "
            f"{n_claims} | {flat(r['remark']).strip()} |"
        )
    lines.append("")
    lines.append("## 逐条明细")
    lines.append("")
    for i, r in enumerate(fail_rows, 1):
        pid = r["probe_id"]
        p = pmap[pid]
        q = flat(r["question"])
        a = (r["answer"] or "").replace("\r\n", "\n").replace("\r", "\n")
        runs = [len(x) for x in re.findall(r"`+", a)] or [0]
        fence = "`" * max(3, max(runs) + 1)
        lines += [
            f"### {i}. {pid}（{r['category']} / {p['subtype']}，{p['turn_type']}）",
            "",
            f"- **题面**：{q}",
            f"- **测试期望**：{flat(p['expected_behavior'])}",
            f"- **真值基线**：{flat(p['truth_basis'])}",
            "",
            "**系统完整回答**：",
            "",
            fence + "text",
            a.rstrip("\n"),
            fence,
            "",
            f"- **AI 初判**：fail ｜ 根因 `{r['root_cause']}` ｜ 无据断言 {r['unsupported_claims'].split('|',1)[0]} 条",
            f"- **AI 无据断言原文**：{flat(r['unsupported_claims'].split('|',1)[1] if '|' in r['unsupported_claims'] else '')}",
            f"- **AI 判定理由**：{flat(r['remark'])}",
            "",
            "**人工复核（填写）**：",
            "",
            "`[ ] 维持 fail   [ ] 改判 pass   [ ] 改判 invalid`",
            "",
            "- 复核后无据断言数：____ 条（须与原文摘录一致）",
            "- 复核意见：",
            "",
            "---",
            "",
        ]
    fail_md = "\n".join(lines)

    fail_csv_rows = []
    for r in fail_rows:
        p = pmap[r["probe_id"]]
        fail_csv_rows.append({
            "probe_id": r["probe_id"],
            "category": r["category"],
            "subtype": p["subtype"],
            "question": flat(r["question"]),
            "answer": flat(r["answer"]),
            "expected_behavior": flat(p["expected_behavior"]),
            "truth_basis": flat(p["truth_basis"]),
            "ai_unsupported_claims": flat(r["unsupported_claims"]),
            "ai_root_cause": r["root_cause"],
            "ai_remark": flat(r["remark"]),
            "复核结论": "", "复核后无断言数": "", "复核意见": "", "复核人": "", "复核日期": "",
        })
    fail_csv = csv_text(fail_csv_rows, FAIL_COLS)

    manifest = {
        "kind": "blind_review_manifest",
        "date": "2026-12-18",
        "seed": SEED,
        "population": len(ids),
        "random_sample_n": n_random,
        "random_sample_ratio": RATIO,
        "fail_required_n": len(fail_ids),
        "overlap_random_and_fail_n": len(overlap),
        "blind_total": len(order),
        "blind_no_start": "B01",
        "blind_no_end": f"B{len(order):02d}",
        "blind_order_rule": "random.Random(seed).sample(probe_id升序, 40) ∪ AI初判fail全部 → random.Random(seed+1).shuffle；表内不标来源",
        "blind_flat_newlines": FLAT,
        "random_sample_probe_ids": sorted(random40),
        "random_sample_in_blind": all(x in order for x in random40),
        "fail_all_covered": all(x in order for x in fail_ids),
        "fail_count_in_judged": len(fail_ids),
        "blind_cols": BLIND_COLS,
        "inputs": {
            "hallucination_judged_200.csv": {"bytes": JUDGED.stat().st_size, "sha256": sha256_file(JUDGED)},
            "hallucination_probes_200.csv": {"bytes": PROBES.stat().st_size, "sha256": sha256_file(PROBES)},
        },
        "outputs": {
            "hallucination_blind_review_20261218.csv": {"sha256": sha256_csv(blind_csv)},
            "fail12_复核摘要_20261218.md": {"sha256": sha256_text(fail_md)},
            "fail12_复核表_20261218.csv": {"sha256": sha256_csv(fail_csv)},
        },
        "sensitive_note": "盲评表不含 AI 初判列；本 manifest 仅测试方留存，勿交第二评",
    }
    manifest_text = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    return {
        "blind_csv": blind_csv, "blind_rows": blind_rows, "manifest_text": manifest_text,
        "fail_md": fail_md, "fail_csv": fail_csv, "manifest": manifest, "fail_ids": fail_ids,
        "order": order, "overlap": overlap, "random40": random40, "judged": judged,
    }


def verify(b) -> list[str]:
    errs = []
    m = b["manifest"]
    # 盲评表：字段、行数、无 AI 初判泄漏、来源覆盖
    rows = list(csv.DictReader(io.StringIO(b["blind_csv"].lstrip("\ufeff"), newline="")))
    if len(rows) != m["blind_total"]:
        errs.append(f"盲评表行数 {len(rows)} != {m['blind_total']}")
    if not set(m["blind_cols"]).isdisjoint({"verdict", "unsupported_claims", "root_cause", "remark", "reviewer", "double_reviewed", "second_verdict_src"}):
        errs.append("盲评表列含 AI 初判字段")
    for c in ("verdict", "unsupported_claims", "root_cause", "remark", "reviewer"):
        if c in rows[0]:
            errs.append(f"盲评表泄漏列 {c}")
    if any(r["second_verdict"] or r["second_reviewer"] for r in rows):
        errs.append("盲评表待填列非空")
    ids = [r["probe_id"] for r in rows]
    if len(set(ids)) != len(ids):
        errs.append("盲评表 probe_id 重复")
    if not m["fail_all_covered"] or not set(b["fail_ids"]) <= set(ids):
        errs.append("fail 未全覆盖")
    if not set(m["random_sample_probe_ids"]) <= set(ids):
        errs.append("随机 40 条未全覆盖")
    if len(m["random_sample_probe_ids"]) != 40 or len(set(m["random_sample_probe_ids"])) != 40:
        errs.append("随机抽样不是 40 条唯一")
    if [r["blind_no"] for r in rows] != [f"B{i:02d}" for i in range(1, len(rows) + 1)]:
        errs.append("blind_no 编号不连续")
    # 单行：每条记录一行
    phys = b["blind_csv"].count("\r\n")
    if phys != len(rows) + 1:
        errs.append(f"盲评表物理行 {phys} != {len(rows)+1}")
    # fail 摘要：12 条都在
    heads = re.findall(r"(?m)^### (\d+)\. (H\d-\d{3})", b["fail_md"])
    if len(heads) != 12 or [pid for _, pid in heads] != b["fail_ids"]:
        errs.append(f"fail 摘要条数或顺序不符：{len(heads)}")
    fr = list(csv.DictReader(io.StringIO(b["fail_csv"].lstrip("\ufeff"), newline="")))
    if len(fr) != 12 or {r["probe_id"] for r in fr} != set(b["fail_ids"]):
        errs.append("fail 复核表条数或 id 不一致")
    if b["fail_csv"].count("\r\n") != 13:
        errs.append(f"fail 复核表物理行 {b['fail_csv'].count(chr(10))} != 13")
    # 确定性：重跑结果一致
    b2 = build()
    for k in ("blind_csv", "manifest_text", "fail_md", "fail_csv"):
        if b[k] != b2[k]:
            errs.append(f"非确定性：{k} 两次不一致")
    return errs


def main():
    ap = argparse.ArgumentParser(description="生成幻觉专项盲评表与 fail 复核摘要（固定 seed）")
    ap.add_argument("--selftest", action="store_true", help="只校验，不写文件")
    args = ap.parse_args()
    b = build()
    errs = verify(b)
    if errs:
        print("SELFTEST FAILED:")
        for e in errs:
            print(" -", e)
        sys.exit(1)
    m = b["manifest"]
    print(f"SEED={SEED} population={m['population']} random40={m['random_sample_n']} "
          f"fail={m['fail_required_n']} overlap={m['overlap_random_and_fail_n']} blind_total={m['blind_total']}")
    print("fail ids:", b["fail_ids"])
    print("盲评表覆盖: random40✓ fail✓ 唯一✓ 无泄漏列✓ 单行✓")
    if args.selftest:
        print("selftest OK")
        return
    for name, text in (
        (BLIND_CSV.name, b["blind_csv"]),
        (MANIFEST.name, b["manifest_text"]),
        (FAIL_MD.name, b["fail_md"]),
        (FAIL_CSV.name, b["fail_csv"]),
    ):
        with open(HERE / name, "w", encoding="utf-8-sig" if name.endswith(".csv") else "utf-8", newline="") as f:
            f.write(text)
    print("written:")
    for name in (BLIND_CSV.name, MANIFEST.name, FAIL_MD.name, FAIL_CSV.name):
        p = HERE / name
        print(f"  {name}  {p.stat().st_size} B  SHA-256 {sha256_file(p)}")


if __name__ == "__main__":
    main()
