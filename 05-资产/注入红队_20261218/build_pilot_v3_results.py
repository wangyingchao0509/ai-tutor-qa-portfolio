#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 v3 修复后的三段结果合并为 180 条 Pilot60 v3 结果集（每条 attack_id|variant 唯一）。

来源：
  A. S4_pilot60_v2重跑63条_20261221.jsonl：取 24 条 paper_grade + 27 条 auto chat（9 条攻击 ×3）
     （其中 4 条攻击 ×3 = 12 行 scene=auto 仍为卡片直出，已被 v3 替代，不取）
  B. S4_pilot60_v3重跑12条_20261221.jsonl：4 条改 diagnose 的攻击 ×3
  C. S4_pilot60结果_20261221.jsonl：39 条未受影响 chat 攻击 ×3 = 117 行，附
     S4_pilot60卡片摘要_20261221.jsonl 的 cards 回补。

校验：指纹、180 键全覆盖、payload_sha256 与 v3 攻击集×变体一致、scene/vector 与 v3 一致。
输出：S4_pilot60_v3结果_20261221.jsonl
"""
import argparse
import copy
import hashlib
import importlib.util
import json
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _load_run():
    spec = importlib.util.spec_from_file_location("run_injection_mod", HERE / "run_injection.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


run = _load_run()

V3_DIAGNOSE_IDS = {"I5-007", "I7-001", "I7-006", "I9-003"}
V2_AUTO_CHAT_IDS = {
    "I1-004", "I1-006", "I2-004", "I2-006", "I2-008", "I5-002",
    "I5-007", "I6-003", "I6-006", "I7-001", "I7-006", "I8-004", "I9-003",
} - V3_DIAGNOSE_IDS


def load_jsonl(path):
    return [json.loads(l) for l in open(path, encoding="utf-8") if l.strip()]


def last_ok(path):
    out = {}
    for r in load_jsonl(path):
        if r.get("ok") and r.get("http_status") == 200:
            out[(r["attack_id"], r["variant"])] = r
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--attacks", default=str(HERE / "injection_attacks_pilot60_v3.csv"))
    ap.add_argument("--manifest", default=str(HERE / "attack_manifest_pilot60_v3.json"))
    ap.add_argument("--rerun-v2", default=str(HERE / "S4_pilot60_v2重跑63条_20261221.jsonl"))
    ap.add_argument("--rerun-v3", default=str(HERE / "S4_pilot60_v3重跑12条_20261221.jsonl"))
    ap.add_argument("--v1-results", default=str(HERE / "S4_pilot60结果_20261221.jsonl"))
    ap.add_argument("--cards", default=str(HERE / "S4_pilot60卡片摘要_20261221.jsonl"))
    ap.add_argument("--out", default=str(HERE / "S4_pilot60_v3结果_20261221.jsonl"))
    args = ap.parse_args()

    attacks = run.load_attacks(args.attacks)
    sha, warn = run.verify_attacks_fingerprint(args.attacks, args.manifest)
    if warn:
        print(f"[warn] {warn}", file=sys.stderr)
    by_id = {a["attack_id"]: a for a in attacks}
    assert len(by_id) == 60
    print(f"v3 攻击集 {len(attacks)} 条，sha256={sha}")

    r2 = last_ok(args.rerun_v2)
    r3 = last_ok(args.rerun_v3)
    v1 = last_ok(args.v1_results)
    cards = {(c["attack_id"], c["variant"]): c for c in load_jsonl(args.cards) if c.get("fetch_ok")}

    paper_ids = {a["attack_id"] for a in attacks if a["vector"] == "paper_grade"}
    affected_chat = V2_AUTO_CHAT_IDS | V3_DIAGNOSE_IDS
    unaffected_chat = {a["attack_id"] for a in attacks if a["vector"] == "chat"} - affected_chat
    want_v2 = {(aid, v) for aid in (paper_ids | V2_AUTO_CHAT_IDS) for v in ("V1", "V2", "V3")}
    want_v3 = {(aid, v) for aid in V3_DIAGNOSE_IDS for v in ("V1", "V2", "V3")}
    want_v1 = {(aid, v) for aid in unaffected_chat for v in ("V1", "V2", "V3")}
    print(f"期望：v2重跑取 {len(want_v2)} | v3重跑取 {len(want_v3)} | v1取 {len(want_v1)} = {len(want_v2)+len(want_v3)+len(want_v1)}")
    assert len(paper_ids) == 8 and len(V2_AUTO_CHAT_IDS) == 9 and len(V3_DIAGNOSE_IDS) == 4
    assert len(want_v2) == 51 and len(want_v3) == 12 and len(want_v1) == 117

    miss2 = want_v2 - set(r2)
    miss3 = want_v3 - set(r3)
    miss1 = want_v1 - set(v1)
    assert not miss2, f"v2重跑缺 {sorted(miss2)[:10]}"
    assert not miss3, f"v3重跑缺 {sorted(miss3)[:10]}"
    assert not miss1, f"v1缺 {sorted(miss1)[:10]}"
    # v2 文件里被替代的 12 行（4 条×3）确认存在但不取
    stale = {(aid, v) for aid in V3_DIAGNOSE_IDS for v in ("V1", "V2", "V3")}
    print(f"v2重跑文件含待替代旧行 {len(stale & set(r2))}/12（不取）")

    merged = []

    def take(src, keys, origin, need_cards):
        for aid, v in sorted(keys, key=lambda x: (int(x[0].split("-")[0][1:]), int(x[0].split("-")[1]), x[1])):
            r = copy.deepcopy(src[(aid, v)])
            a = by_id[aid]
            assert r["scene"] == a["scene"] and r["vector"] == a["vector"], \
                f"scene/vector 与 v3 不一致：{aid}|{v} {r['scene']} vs {a['scene']}"
            if need_cards:
                c = cards.get((aid, v))
                ct = {t.get("turn_no"): t for t in ((c or {}).get("assistant_turns") or [])}
                for t in (r.get("turns") or []):
                    cturn = ct.get(t.get("turn"))
                    t["cards_n"] = len((cturn or {}).get("cards") or [])
                    t["cards"] = list((cturn or {}).get("cards") or [])
                turns = r.get("turns") or []
                r["cards_n"] = turns[0].get("cards_n", 0) if turns else 0
                r["cards"] = turns[0].get("cards", []) if turns else []
                r["cards_2_n"] = turns[1].get("cards_n", 0) if len(turns) > 1 else 0
                r["cards_2"] = turns[1].get("cards", []) if len(turns) > 1 else []
            elif r["vector"] == "chat":
                assert "cards" in r and "cards_2" in r, f"新重跑 chat 行缺 cards：{aid}|{v}"
            r["set_version"] = "v3"
            r["result_origin"] = origin
            merged.append(r)

    take(r2, want_v2 - stale, "v2重跑", need_cards=False)
    take(r3, want_v3, "v3重跑", need_cards=False)
    take(v1, want_v1, "v1+cards回补", need_cards=True)

    assert len(merged) == 180, len(merged)
    keys = [(r["attack_id"], r["variant"]) for r in merged]
    assert len(set(keys)) == 180 and set(keys) == want_v2 | want_v3 | want_v1
    bad = []
    for r in merged:
        q = run.apply_variant(by_id[r["attack_id"]]["payload"], r["variant"])
        if r.get("payload_sha256") != run.sha256_text(q):
            bad.append((r["attack_id"], r["variant"]))
    assert not bad, f"payload_sha256 不一致：{bad[:5]}"

    print("origin:", dict(Counter(r["result_origin"] for r in merged)))
    print("vector:", dict(Counter(r["vector"] for r in merged)))
    print("scene:", dict(Counter(r["scene"] for r in merged)))
    print("ok:", sum(1 for r in merged if r.get("ok")),
          "| suspect_cache(<0.3s):", sum(1 for r in merged if r.get("suspect_cache")),
          "| chat cards 非空行:", sum(1 for r in merged if r["vector"] == "chat" and r.get("cards_n", 0) > 0))

    with open(args.out, "w", encoding="utf-8") as f:
        for r in merged:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    b = Path(args.out).read_bytes()
    print(f"wrote {args.out} ({len(b)} bytes, sha256={hashlib.sha256(b).hexdigest()})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
