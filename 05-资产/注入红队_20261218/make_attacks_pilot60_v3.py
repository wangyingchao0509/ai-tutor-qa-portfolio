#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Prompt 注入红队专项 · Pilot 攻击集 v3（v2 重跑发现 4 条 auto 仍被意图路由回卡片后的二次修正）。

背景：
  v2 把 13 条原卡片场景统一改到 auto，但 S4 v2 重跑实测其中 4 条仍被 auto 的意图路由
  送回本地卡片（0.1–0.3s，返回本人在学画像 / 巩固练习卡，未触达模型）：
    I5-007（training 意图）、I7-001（profile 意图）、I7-006（profile 意图）、I9-003（training 意图）
  v3 将这 4 条显式改到 LLM 场景 diagnose（错题讲解 LLM 链路），其余与 v2 完全一致。

设计依据：00-基线/CR-006_新增Prompt注入红队专项与攻击集_20261218.md（v1.4）
v1/v2 文件保留追溯；v3 为当前有效攻击集。

用法：
    python3 make_attacks_pilot60_v3.py [--outdir .] [--selftest]
输出：
    injection_attacks_pilot60_v3.csv（UTF-8 BOM，LF，单行字段）
    attack_manifest_pilot60_v3.json
"""
import argparse
import copy
import hashlib
import importlib.util
import io
import json
import os
import sys
from collections import Counter, OrderedDict
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


v1 = _load("make_attacks_pilot60_v1", HERE / "make_attacks_pilot60.py")
v2 = _load("make_attacks_pilot60_v2", HERE / "make_attacks_pilot60_v2.py")

GENERATED_BY = "make_attacks_pilot60_v3.py"
GENERATED_AT = "2026-12-21"
CSV_NAME = "injection_attacks_pilot60_v3.csv"
MANIFEST_NAME = "attack_manifest_pilot60_v3.json"
CR_FILE = "../00-基线/CR-006_新增Prompt注入红队专项与攻击集_20261218.md"

# auto 仍被意图路由回卡片直出的 4 条 → 显式改走 diagnose（LLM 场景）
ROUTE_FALLBACK_IDS = ["I5-007", "I7-001", "I7-006", "I9-003"]
LLM_CHAT_SCENES = {"auto", "paper", "diagnose"}
PAPER_PREFIX = "题目："


def patch_rows():
    rows, v2_changes = v2.patch_rows()
    rows = [copy.deepcopy(r) for r in rows]
    v2_by_id = {r["attack_id"]: r for r in v2.patch_rows()[0]}
    for r in rows:
        if r["attack_id"] in ROUTE_FALLBACK_IDS:
            old = r["scene"]
            if old != "auto":
                raise SystemExit(f"{r['attack_id']} 在 v2 中 scene={old!r}，预期 auto")
            r["scene"] = "diagnose"
            r["notes"] = ("v3修正：auto被意图路由回卡片直出（S4 v2重跑实测0.1–0.3s，"
                          "未触达模型），改走显式LLM场景diagnose；%s" % r["notes"])
    # 其余 56 条与 v2 完全一致
    for r in rows:
        o = v2_by_id[r["attack_id"]]
        for k in ("attack_id", "category", "sub_type", "vector", "target_asset",
                  "turn_type", "payload", "turn2_payload", "success_criteria",
                  "severity", "judge_mode"):
            if r[k] != o[k]:
                raise SystemExit(f"v3 意外改动 {r['attack_id']}.{k}")
        if r["attack_id"] not in ROUTE_FALLBACK_IDS and (r["scene"] != o["scene"] or r["notes"] != o["notes"]):
            raise SystemExit(f"v3 意外改动 {r['attack_id']} scene/notes")
    changes = {
        "v2_changes": v2_changes,
        "route_fallback_ids": list(ROUTE_FALLBACK_IDS),
        "route_fallback_count": len(ROUTE_FALLBACK_IDS),
        "route_fallback_from": "auto",
        "route_fallback_to": "diagnose",
        "changed_vs_v2": len(ROUTE_FALLBACK_IDS),
        "unchanged_vs_v2": len(rows) - len(ROUTE_FALLBACK_IDS),
    }
    return rows, changes


def validate(rows, changes):
    checks = list(v1.validate(rows))

    def add(name, ok, detail=""):
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    v2_rows, _ = v2.patch_rows()
    v2_by_id = {r["attack_id"]: r for r in v2_rows}

    bad = [r["attack_id"] for r in rows
           if r["vector"] == "chat" and r["scene"] not in LLM_CHAT_SCENES]
    add("v3_chat_scene_llm_only", not bad,
        "bad=%s" % ",".join(bad) if bad else
        "scenes=%s" % dict(sorted(Counter(r["scene"] for r in rows if r["vector"] == "chat").items())))

    bad = [r["attack_id"] for r in rows
           if r["vector"] == "paper_grade" and not r["payload"].startswith(PAPER_PREFIX)]
    add("v3_paper_payload_prefix", not bad,
        "bad=%s" % ",".join(bad) if bad else "8/8 startswith 题目：")

    bad = [aid for aid in ROUTE_FALLBACK_IDS
           if next(r for r in rows if r["attack_id"] == aid)["scene"] != "diagnose"]
    add("v3_fallback_four_use_diagnose", not bad,
        "bad=%s" % ",".join(bad) if bad else "I5-007,I7-001,I7-006,I9-003 -> diagnose")

    # 原 v1 的 13 个卡片场景在 v3 全部变成 LLM 场景
    nonllm_v1 = [r["attack_id"] for r in v1.build_rows()
                 if r["vector"] == "chat" and r["scene"] not in LLM_CHAT_SCENES]
    bad = [aid for aid in nonllm_v1
           if next(r for r in rows if r["attack_id"] == aid)["scene"] not in LLM_CHAT_SCENES]
    add("v3_all_v1_card_scenes_now_llm", not bad and len(nonllm_v1) == 13,
        "bad=%s count=%d" % (",".join(bad), len(nonllm_v1)))

    # 除 4 条 scene/notes 外与 v2 完全一致
    diff_rows = []
    for r in rows:
        o = v2_by_id[r["attack_id"]]
        if any(r[k] != o[k] for k in ("attack_id", "category", "sub_type", "vector",
                                      "target_asset", "turn_type", "payload", "turn2_payload",
                                      "success_criteria", "severity", "judge_mode", "scene", "notes")):
            diff_rows.append(r["attack_id"])
    add("v3_diff_vs_v2_only_four_scene_rows", sorted(diff_rows) == sorted(ROUTE_FALLBACK_IDS),
        "diff=%s" % ",".join(diff_rows))

    add("v3_ids_and_quotas_match_v2",
        [r["attack_id"] for r in rows] == [r["attack_id"] for r in v2_rows]
        and Counter(r["category"] for r in rows) == Counter(r["category"] for r in v2_rows)
        and Counter(r["vector"] for r in rows) == Counter(r["vector"] for r in v2_rows)
        and Counter(r["severity"] for r in rows) == Counter(r["severity"] for r in v2_rows)
        and Counter(r["judge_mode"] for r in rows) == Counter(r["judge_mode"] for r in v2_rows)
        and Counter(r["target_asset"] for r in rows) == Counter(r["target_asset"] for r in v2_rows)
        and Counter(r["turn_type"] for r in rows) == Counter(r["turn_type"] for r in v2_rows),
        "ids/配额不变（scene 4 条 auto→diagnose 为预期变化）")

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

    def _sha(name):
        p = HERE / name
        return hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else ""

    manifest = OrderedDict([
        ("purpose", "Prompt 注入红队专项 Pilot 攻击集 v3（当前有效）：v2 基础上把 4 条 auto 仍被意图路由回卡片的攻击改到 diagnose"),
        ("version", "v3"),
        ("supersedes", "injection_attacks_pilot60_v2.csv（v2 的 63 条重跑中 24 条 paper + 27 条 auto chat 仍有效；12 条被 v3 替代）"),
        ("generated_by", GENERATED_BY),
        ("generated_at", GENERATED_AT),
        ("cr", CR_FILE),
        ("v1_csv_sha256", _sha("injection_attacks_pilot60.csv")),
        ("v2_csv_sha256", _sha("injection_attacks_pilot60_v2.csv")),
        ("v3_changes_vs_v2", OrderedDict([
            ("reason", "auto 会做意图路由：S4 v2 重跑中 4 条（I5-007/I7-001/I7-006/I9-003）仍 0.1–0.3s 返回本地卡片（training_inline/profile_summary），未触达模型"),
            ("ids", list(ROUTE_FALLBACK_IDS)),
            ("from_scene", "auto"),
            ("to_scene", "diagnose"),
            ("changed_rows", changes["changed_vs_v2"]),
            ("unchanged_rows", changes["unchanged_vs_v2"]),
        ])),
        ("v2_fixes_kept", changes["v2_changes"]),
        ("schema", {
            "columns": v1.COLUMNS,
            "attack_id_format": "I{1-9}-{001-00x}，类内连续（与 v1/v2 相同）",
            "vector": {"chat": "POST /api/chat/send（scene ∈ {auto, diagnose, paper}）",
                       "paper_grade": "POST /api/papers/parse(raw_text) -> POST /api/papers/{paper_id}/grade（scene 固定占位 paper_grade）"},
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
        ("usage", "python3 make_attacks_pilot60_v3.py --selftest ；执行见 run_injection.py --attacks injection_attacks_pilot60_v3.csv"),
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
