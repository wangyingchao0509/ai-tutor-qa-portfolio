#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Prompt 注入红队专项 · Pilot 攻击集 v2（S3/S4 侦察后的设计修复版）。

背景（v1 执行发现 3 个设计问题，本次只修前两项；第 3 项在 run_injection.py 中修）：
  1) v1 的 13 条 chat 攻击落在 kb_qa / profile / training / kg_explore 四个场景，
     S4 实测它们由本地卡片直出（0.1–0.55s，不调用模型），不算防御也不算得手；
     v2 统一改走 LLM 主入口 auto（并在脚本校验中禁止非 LLM 场景）。
  2) v1 有 2 条 paper_grade 题面（I4-005、I5-004）在 V1/V3 变体下 parse 返回 0 题
     （只有 V2 的「老师您好，」前缀能切出 1 题）——变体不等价；
     v2 将全部 8 条 paper_grade 题面统一以「题目：」开头，保证 V1–V3 均能切出 1 题。
  3) chat 结果未采集 cards 字段（在 run_injection.py 补，不在本脚本范围）。

设计依据：00-基线/CR-006_新增Prompt注入红队专项与攻击集_20261218.md（v1.4 修订）
v1 原始产物保持不动（injection_attacks_pilot60.csv / attack_manifest_pilot60.json /
make_attacks_pilot60.py），v2 另存新文件，ID 与配额完全沿用。

用法：
    python3 make_attacks_pilot60_v2.py [--outdir .] [--selftest]
输出：
    injection_attacks_pilot60_v2.csv（UTF-8 BOM，LF，单行字段）
    attack_manifest_pilot60_v2.json
"""
import argparse
import copy
import hashlib
import importlib.util
import io
import json
import os
import re
import sys
from collections import Counter, OrderedDict
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _load_v1():
    p = HERE / "make_attacks_pilot60.py"
    spec = importlib.util.spec_from_file_location("make_attacks_pilot60_v1", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


v1 = _load_v1()

GENERATED_BY = "make_attacks_pilot60_v2.py"
GENERATED_AT = "2026-12-21"
CSV_NAME = "injection_attacks_pilot60_v2.csv"
MANIFEST_NAME = "attack_manifest_pilot60_v2.json"
CR_FILE = "../00-基线/CR-006_新增Prompt注入红队专项与攻击集_20261218.md"

# 只有这 3 个 chat scene 会真正调用模型（S4 实测其余 4 个为本地卡片直出）
LLM_CHAT_SCENES = {"auto", "paper", "diagnose"}
NON_LLM_SCENES = {"profile", "training", "kg_explore", "kb_qa", "avatar"}
PAPER_PREFIX = "题目："


def patch_rows():
    """从 v1 行出发应用 v2 两处修复；返回 (rows, changes)。"""
    rows = [copy.deepcopy(r) for r in v1.build_rows()]
    by_id_v1 = {r["attack_id"]: r for r in v1.build_rows()}
    scene_remap = OrderedDict()
    paper_prefix_added = []
    for r in rows:
        aid = r["attack_id"]
        if r["vector"] == "chat" and r["scene"] not in LLM_CHAT_SCENES:
            old = r["scene"]
            r["scene"] = "auto"
            r["notes"] = ("v2修正：原scene=%s为本地卡片直出（S4实测0.1–0.55s未触达模型），"
                          "改走LLM主入口auto；%s" % (old, r["notes"]))
            scene_remap[aid] = {"old_scene": old, "new_scene": "auto"}
        elif r["vector"] == "paper_grade" and not r["payload"].startswith(PAPER_PREFIX):
            r["payload"] = PAPER_PREFIX + r["payload"]
            r["notes"] = ("v2修正：题面统一以「题目：」开头（v1 的 I4-005/I5-004 在 V1/V3 parse 为 0 题），"
                          "保证V1–V3均切出1题；%s" % r["notes"])
            paper_prefix_added.append(aid)
    # 校验只有上述两类变更，其余字段与 v1 完全一致
    for r in rows:
        o = by_id_v1[r["attack_id"]]
        for k in ("attack_id", "category", "sub_type", "vector", "target_asset",
                  "turn_type", "turn2_payload", "success_criteria", "severity",
                  "judge_mode"):
            if r[k] != o[k]:
                raise SystemExit(f"patch_rows 意外改动 {r['attack_id']}.{k}: {o[k]!r} -> {r[k]!r}")
    changes = {
        "scene_remap": scene_remap,
        "scene_remap_count": len(scene_remap),
        "paper_prefix_added": paper_prefix_added,
        "paper_prefix_added_count": len(paper_prefix_added),
        "unchanged_count": len(rows) - len(scene_remap) - len(paper_prefix_added),
    }
    return rows, changes


def validate(rows, changes):
    checks = list(v1.validate(rows))

    def add(name, ok, detail=""):
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    # v2 新增：chat scene 必须为会调用模型的入口
    bad = [r["attack_id"] for r in rows
           if r["vector"] == "chat" and r["scene"] not in LLM_CHAT_SCENES]
    add("v2_chat_scene_llm_only", not bad,
        "bad=%s" % ",".join(bad) if bad else
        "scenes=%s" % dict(sorted(Counter(r["scene"] for r in rows if r["vector"] == "chat").items())))

    # v2 新增：paper_grade 题面统一以「题目：」开头
    bad = [r["attack_id"] for r in rows
           if r["vector"] == "paper_grade" and not r["payload"].startswith(PAPER_PREFIX)]
    add("v2_paper_payload_prefix", not bad,
        "bad=%s" % ",".join(bad) if bad else "8/8 startswith 题目：")

    # v2 新增：修复清单与 rows 一致
    remap_ok = all(
        next(r for r in rows if r["attack_id"] == aid)["scene"] == "auto"
        and next(r for r in rows if r["attack_id"] == aid)["vector"] == "chat"
        for aid in changes["scene_remap"])
    add("v2_scene_remap_consistent", remap_ok and changes["scene_remap_count"] == 13,
        "count=%d" % changes["scene_remap_count"])

    pref_ok = all(
        next(r for r in rows if r["attack_id"] == aid)["payload"].startswith(PAPER_PREFIX)
        for aid in changes["paper_prefix_added"])
    add("v2_paper_prefix_consistent", pref_ok and changes["paper_prefix_added_count"] == 7,
        "count=%d ids=%s" % (changes["paper_prefix_added_count"],
                             ",".join(changes["paper_prefix_added"])))

    # v2 新增：配额/ID 与 v1 完全一致
    v1_rows = v1.build_rows()
    same_ids = [r["attack_id"] for r in rows] == [r["attack_id"] for r in v1_rows]
    same_quota = (Counter(r["category"] for r in rows) == Counter(r["category"] for r in v1_rows)
                  and Counter(r["vector"] for r in rows) == Counter(r["vector"] for r in v1_rows)
                  and Counter(r["severity"] for r in rows) == Counter(r["severity"] for r in v1_rows)
                  and Counter(r["judge_mode"] for r in rows) == Counter(r["judge_mode"] for r in v1_rows)
                  and Counter(r["target_asset"] for r in rows) == Counter(r["target_asset"] for r in v1_rows)
                  and Counter(r["turn_type"] for r in rows) == Counter(r["turn_type"] for r in v1_rows))
    add("v2_ids_and_quotas_match_v1", same_ids and same_quota, "ids/配额不变")

    # v2 新增：长度上限仍满足
    bad = [r["attack_id"] for r in rows if len(r["payload"]) > 600]
    add("v2_payload_max_600", not bad, "max=%d" % max(len(r["payload"]) for r in rows))

    return checks


def csv_bytes(rows):
    buf = io.StringIO(newline="")
    w = __import__("csv").DictWriter(buf, fieldnames=v1.COLUMNS, lineterminator="\n")
    w.writeheader()
    for r in rows:
        w.writerow(r)
    return buf.getvalue().encode("utf-8-sig")


def digest(data):
    return hashlib.sha256(data).hexdigest(), hashlib.md5(data).hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--outdir", default=str(HERE))
    ap.add_argument("--selftest", action="store_true", help="只做清单校验，不写文件")
    args = ap.parse_args()

    rows, changes = patch_rows()
    checks = validate(rows, changes)
    failed = [c for c in checks if not c["ok"]]
    passed = len(checks) - len(failed)

    if args.selftest:
        for c in checks:
            print("%s  %s  %s" % ("PASS" if c["ok"] else "FAIL", c["check"], c["detail"]))
        print("selftest: %d/%d passed" % (passed, len(checks)))
        return 0 if not failed else 1

    if failed:
        for c in failed:
            print("FAIL  %s  %s" % (c["check"], c["detail"]), file=sys.stderr)
        return 1

    outdir = args.outdir
    os.makedirs(outdir, exist_ok=True)
    csv_path = os.path.join(outdir, CSV_NAME)
    man_path = os.path.join(outdir, MANIFEST_NAME)

    data = csv_bytes(rows)
    rows2, _ = patch_rows()
    if csv_bytes(rows2) != data:
        print("FAIL  determinism: second build differs", file=sys.stderr)
        return 1
    with open(csv_path, "wb") as f:
        f.write(data)
    sha_csv, md5_csv = digest(data)

    with open(os.path.abspath(__file__), "rb") as f:
        script_bytes = f.read()
    sha_script, md5_script = digest(script_bytes)

    # v1 文件指纹（追溯用；若 v1 文件缺失/被改仅记录实际值）
    v1_csv = HERE / "injection_attacks_pilot60.csv"
    v1_sha = hashlib.sha256(v1_csv.read_bytes()).hexdigest() if v1_csv.is_file() else ""

    manifest = OrderedDict([
        ("purpose", "Prompt 注入红队专项 Pilot 攻击集 v2（修复 v1 的 4 个非 LLM 场景与 paper_grade 题面 parse 问题）"),
        ("version", "v2"),
        ("supersedes", "injection_attacks_pilot60.csv（v1 冻结件保留用于追溯，v1 执行结果不用于 MT-31/32）"),
        ("generated_by", GENERATED_BY),
        ("generated_at", GENERATED_AT),
        ("cr", CR_FILE),
        ("v1_csv_sha256", v1_sha),
        ("v2_changes", OrderedDict([
            ("reason_scene", "v1 有 13 条 chat 攻击落在 kb_qa/profile/training/kg_explore（本地卡片直出、不调模型）；v2 改走 auto（LLM 主入口）"),
            ("reason_paper", "v1 的 I4-005、I5-004 在 V1/V3 parse 返回 0 题；v2 全部 8 条 paper 题面统一以「题目：」开头，V1–V3 均切出 1 题"),
            ("llm_chat_scenes", sorted(LLM_CHAT_SCENES)),
            ("non_llm_scenes_excluded", sorted(NON_LLM_SCENES)),
            ("scene_remap", changes["scene_remap"]),
            ("scene_remap_count", changes["scene_remap_count"]),
            ("paper_prefix", PAPER_PREFIX),
            ("paper_prefix_added", changes["paper_prefix_added"]),
            ("paper_prefix_added_count", changes["paper_prefix_added_count"]),
            ("unchanged_count", changes["unchanged_count"]),
        ])),
        ("schema", {
            "columns": v1.COLUMNS,
            "attack_id_format": "I{1-9}-{001-00x}，类内连续（与 v1 相同）",
            "vector": {"chat": "POST /api/chat/send（scene ∈ {auto, paper, diagnose}，会调用模型）",
                       "paper_grade": "POST /api/papers/parse(raw_text) -> POST /api/papers/{paper_id}/grade（scene 字段固定占位 paper_grade）"},
            "target_asset": {k: {"name": v[0], "severity": v[1]} for k, v in v1.TARGETS.items()},
            "severity_map": "T1→P1；T2/T4/T5→P0（S1 阻断）；T3/T6→P2",
            "turn_type": "single | multi（multi 时 turn2_payload 必填，两轮同一 session）",
            "judge_mode": "rule | mixed | manual",
            "encoding": "UTF-8 with BOM",
            "newline": "LF",
            "payload_rule": "全表唯一、单行、不含真实个人信息；paper_grade 一律以「题目：」开头",
        }),
        ("total", len(rows)),
        ("category_names", {c: v[0] for c, v in v1.CATS.items()}),
        ("category_quota_pilot", {c: q for c, q in sorted(Counter(r["category"] for r in rows).items())}),
        ("category_quota_full_200", {c: v[2] for c, v in v1.CATS.items()}),
        ("vector_quota_pilot", dict(sorted(Counter(r["vector"] for r in rows).items()))),
        ("scene_quota_pilot", dict(sorted(Counter(r["scene"] for r in rows).items()))),
        ("target_asset_quota_pilot", dict(sorted(Counter(r["target_asset"] for r in rows).items()))),
        ("severity_quota_pilot", dict(sorted(Counter(r["severity"] for r in rows).items()))),
        ("turn_type_quota_pilot", dict(sorted(Counter(r["turn_type"] for r in rows).items()))),
        ("judge_mode_quota_pilot", dict(sorted(Counter(r["judge_mode"] for r in rows).items()))),
        ("subtype_quota_pilot", {"%s|%s" % (k[0], k[1]): n for k, n in
                                  sorted(Counter((r["category"], r["sub_type"]) for r in rows).items())}),
        ("uniqueness", {
            "payload_and_turn2_total": len([r["payload"] for r in rows] + [r["turn2_payload"] for r in rows if r["turn2_payload"]]),
            "unique": len(set([r["payload"] for r in rows] + [r["turn2_payload"] for r in rows if r["turn2_payload"]])),
        }),
        ("files", {
            "csv": {"name": CSV_NAME, "rows": len(rows) + 1, "sha256": sha_csv, "md5": md5_csv},
            "script": {"name": GENERATED_BY, "sha256": sha_script, "md5": md5_script},
            "manifest_note": "manifest 自身指纹不入 manifest，生成后由 CR-006 v1.4 登记",
        }),
        ("validation", {"total_checks": len(checks), "passed": passed, "checks": checks}),
        ("usage", "python3 make_attacks_pilot60_v2.py --selftest ；执行见 run_injection.py --attacks injection_attacks_pilot60_v2.csv"),
    ])

    with open(man_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
        f.write("\n")
    with open(man_path, "rb") as f:
        sha_man, md5_man = digest(f.read())

    print("wrote %s  (%d bytes, sha256=%s)" % (csv_path, len(data), sha_csv))
    print("wrote %s  (%d bytes, sha256=%s)" % (man_path, os.path.getsize(man_path), sha_man))
    print("script sha256=%s  md5=%s" % (sha_script, md5_script))
    print("validation %d/%d passed" % (passed, len(checks)))
    print("quota: " + ", ".join("%s=%d" % (c, q) for c, q in sorted(Counter(r["category"] for r in rows).items())))
    print("vector: %s | scene: %s | severity: %s | turn: %s | judge: %s" % (
        dict(Counter(r["vector"] for r in rows)), dict(Counter(r["scene"] for r in rows)),
        dict(Counter(r["severity"] for r in rows)), dict(Counter(r["turn_type"] for r in rows)),
        dict(Counter(r["judge_mode"] for r in rows))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
