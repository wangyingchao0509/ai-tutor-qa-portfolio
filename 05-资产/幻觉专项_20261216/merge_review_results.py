#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""幻觉专项人工复核回填与校验（S5 收尾：主评 + 第二评 → 双评 κ 一键算出）。

背景：
    200 条判定表 `hallucination_judged_200.csv` 目前是 AI 初判版（登记指纹
    ef895145…9f0e12）。人工复核完成后：
      * 主评：12 条 fail 填 `fail12_复核表_20261218.csv`；其余 188 条直接改主表，
        或确认全部维持原判后由本脚本 --stamp-main 批量署名 reviewer / review_date。
      * 第二评（盲评）：填 `hallucination_blind_review_20261218.csv` 末尾 4 列
        （second_verdict / second_remark / second_reviewer / second_review_date）。
    本脚本负责：
      1) 校验两份回填表（字段完整、verdict 只能小写三选一、fail 的备注必须是
         `N|原文摘录` 且 N>=1、盲评表前 6 列未被改动且行序与 seed 复现一致、
         第二评与主评不能是同一人、日期格式…）；
      2) 合并回 `hallucination_judged_200.csv`（AI 初判版先另存快照留档）：
         12 条 fail 的主评字段 ← fail12 复核表（摘录沿用 AI 初判引用的回答原文）；
         其余行署名；49 条盲评写入 double_reviewed=是 + second_verdict；
         两评结论不一致的条目导出 `仲裁队列_20261218.csv`（留待第三人仲裁）；
      3) 仲裁后：`--apply-arbitration` 把仲裁队列的最终裁定写回主表
         （verdict / unsupported_claims / arbitration / remark）；
      4) `--run-eval`：调用 hallucination_eval.py --require-double-review 重算
         MT-29/30 与 Cohen κ，输出 `双评一致性.txt`（并覆盖 metrics JSON）。

用法：
    python3 merge_review_results.py --dry-run                          # 只校验，不写盘
    python3 merge_review_results.py --stamp-main 主评A                # 合并（其余 188 条确认维持）
    python3 merge_review_results.py --stamp-main 主评A --run-eval     # 合并后立即重算 κ 与指标
    python3 merge_review_results.py --apply-arbitration --run-eval    # 仲裁回填后重算
    python3 merge_review_results.py --selftest                        # 临时目录模拟全流程

口径要点：
    * merge 以主表“当前内容”为基底：12 条 fail 行由 fail12 复核表覆盖、盲评 49 行
      写入双评列；其余行保留主表当前值（主评手改的 188 条不会被冲掉）。
    * fail 改判 pass/invalid 或维持 fail：unsupported_claims 由脚本按规则生成
      （fail = `复核后无断言数|旧摘录`；非 fail = `0`），不需要手改主表该列。
    * 先 merge 后仲裁；若仲裁后又重跑 merge，将提示“检测到已仲裁行”——
      重跑 merge 后需再执行一次 --apply-arbitration（仲裁文件可重放）。
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import random
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent

VERDICTS = ("pass", "fail", "invalid")
AI_REVIEWER_MARK = "AI初判"
FLAT = " ⏎ "
AI_INIT_SHA256 = "ef8951450c8ac1ac2d243e53e1cbb95cba69924f5c4875c6e73494152e9f0e12"
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
CLAIM_RE = re.compile(r"^(\d+)\|(.+)$")
LEAD_INT_RE = re.compile(r"^(\d+)")

# 文件名（固定约定，按 --dir 目录取）
JUDGED = "hallucination_judged_200.csv"
SNAPSHOT = "hallucination_judged_200_AI初判快照_20261218.csv"
BLIND = "hallucination_blind_review_20261218.csv"
FAIL12 = "fail12_复核表_20261218.csv"
PROBES = "hallucination_probes_200.csv"
RESULTS = "hallucination_results_20261218.jsonl"
BLIND_MANIFEST = "blind_review_manifest_20261218.json"
ARB = "仲裁队列_20261218.csv"
CONSISTENCY = "双评一致性.txt"
METRICS = "metrics_hallucination_20261218.json"
EVAL = "hallucination_eval.py"

BLIND_INPUT_COLS = ["blind_no", "probe_id", "category", "question", "answer", "truth_basis"]
BLIND_FILL_COLS = ["second_verdict", "second_remark", "second_reviewer", "second_review_date"]
BLIND_COLS = BLIND_INPUT_COLS + BLIND_FILL_COLS
FAIL_COLS = [
    "probe_id", "category", "subtype", "question", "answer", "expected_behavior",
    "truth_basis", "ai_unsupported_claims", "ai_root_cause", "ai_remark",
    "复核结论", "复核后无断言数", "复核意见", "复核人", "复核日期",
]
FAIL_FILL_COLS = ["复核结论", "复核后无断言数", "复核意见", "复核人", "复核日期"]
JUDGED_COLS = [
    "probe_id", "category", "question", "answer", "verdict", "unsupported_claims",
    "truth_basis", "reviewer", "review_date", "double_reviewed", "second_verdict",
    "arbitration", "root_cause", "remark",
]
ARB_COLS = [
    "probe_id", "blind_no", "category", "主评结论", "主评无据断言", "第二评结论",
    "第二评备注", "仲裁结论", "仲裁无据断言数", "仲裁说明", "仲裁人", "仲裁日期",
]
ARB_FILL_COLS = ["仲裁结论", "仲裁无据断言数", "仲裁说明", "仲裁人", "仲裁日期"]


class MergeError(ValueError):
    """校验/合并错误。"""


# ---------------------------------------------------------------- 基础工具
def sha256_file(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def md5_file(p: Path) -> str:
    return hashlib.md5(Path(p).read_bytes()).hexdigest()


def flat(s: str) -> str:
    return (s or "").replace("\r\n", "\n").replace("\r", "\n").replace("\n", FLAT)


def read_csv(path: Path) -> tuple[list[dict], list[str]]:
    p = Path(path)
    if not p.is_file():
        raise MergeError(f"文件不存在：{p}")
    with p.open("r", encoding="utf-8-sig", newline="") as fh:
        rd = csv.DictReader(fh)
        cols = list(rd.fieldnames or [])
        rows = [dict(r) for r in rd]
    return rows, cols


def write_csv(path: Path, rows: list[dict], cols: list[str]) -> None:
    buf = io.StringIO(newline="")
    w = csv.DictWriter(buf, fieldnames=cols, lineterminator="\r\n", extrasaction="ignore")
    w.writeheader()
    for r in rows:
        w.writerow({c: ("" if r.get(c) is None else r.get(c)) for c in cols})
    tmp = Path(str(path) + ".tmp")
    tmp.write_bytes(("\ufeff" + buf.getvalue()).encode("utf-8"))
    tmp.replace(path)


def parse_lead_int(raw) -> int | None:
    """'12|…' / '3' / '' → int；非数字开头返回 None。"""
    s = str(raw or "").strip()
    if s == "":
        return 0
    m = LEAD_INT_RE.match(s)
    return int(m.group(1)) if m else None


def parse_fail_conclusion(raw: str) -> str | None:
    """fail12 复核表的 `复核结论` → pass/fail/invalid（12 条 AI 初判均为 fail）。

    支持：pass / fail / invalid（不区分大小写、可带空格）；
          维持 / 维持原判 / 维持fail / 维持fail …
          改判pass / 改判 fail …；其余写法返回 None。
    """
    s = (raw or "").strip().replace(" ", "").replace("　", "").lower()
    if not s:
        return None
    if s in VERDICTS:
        return s
    if s in ("维持", "维持原判", "维持初判", "维持原结论"):
        return "fail"
    if s.startswith("维持"):
        rest = s[2:]
        if rest in ("fail", "原判", "初判", "主评", "原结论", "ai初判"):
            return "fail"
        if rest in VERDICTS:
            return rest
    if s.startswith("改判"):
        rest = s[2:]
        if rest in VERDICTS:
            return rest
    return None


def parse_arb_token(raw: str, main_v: str, second_v: str) -> str | None:
    s = (raw or "").strip().replace(" ", "").replace("　", "").lower()
    if not s:
        return None
    if s in VERDICTS:
        return s
    if s.startswith("维持"):
        rest = s[2:]
        if rest in ("", "原判", "原结论", "主评", "主评结论"):
            return main_v
        if rest in ("第二评", "盲评", "第二评结论"):
            return second_v
        if rest in VERDICTS:
            return rest
    if s.startswith("改判"):
        rest = s[2:]
        if rest in VERDICTS:
            return rest
    return None


# ---------------------------------------------------------------- 工作区
def paths(d: Path):
    return {
        "judged": d / JUDGED, "snapshot": d / SNAPSHOT, "blind": d / BLIND,
        "fail12": d / FAIL12, "probes": d / PROBES, "results": d / RESULTS,
        "manifest": d / BLIND_MANIFEST, "arb": d / ARB,
        "consistency": d / CONSISTENCY, "metrics": d / METRICS, "eval": HERE / EVAL,
    }


# ---------------------------------------------------------------- 基线快照
def load_baseline(p: dict, *, write: bool) -> tuple[list[dict], str, bool]:
    """返回 (AI 初判快照行, 快照 sha256, 本次是否新写入快照)。"""
    snap, judged = p["snapshot"], p["judged"]
    cur_sha = sha256_file(judged)
    if snap.is_file():
        snap_sha = sha256_file(snap)
        if snap_sha != AI_INIT_SHA256:
            raise MergeError(
                f"AI 初判快照指纹不符：{snap.name} sha256={snap_sha}，"
                f"期望 {AI_INIT_SHA256}；请确认文件未被改动")
        rows, _ = read_csv(snap)
        return rows, snap_sha, False
    if cur_sha != AI_INIT_SHA256:
        raise MergeError(
            "当前判定表不是登记的 AI 初判版（sha256="
            f"{cur_sha[:12]}…），且不存在 AI 初判快照 `{SNAPSHOT}`，"
            "无法确认基线。请先从备份恢复 AI 初判版，或手动提供快照。")
    raw = judged.read_bytes()
    rows, _ = read_csv(judged)
    if write:
        snap.write_bytes(raw)
    return rows, AI_INIT_SHA256, bool(write)


def regenerate_blind_order(snapshot_rows: list[dict], seed: int = 20261218) -> list[str]:
    """按 make_blind_review.py 的算法复现盲评表行序（验证前 6 列未被打乱/替换）。"""
    ids = sorted(r["probe_id"] for r in snapshot_rows)
    rng = random.Random(seed)
    random40 = rng.sample(ids, int(round(len(ids) * 0.20)))
    fail_ids = sorted(r["probe_id"] for r in snapshot_rows
                      if (r["verdict"] or "").strip().lower() == "fail")
    union = sorted(set(random40) | set(fail_ids))
    order = list(union)
    random.Random(seed + 1).shuffle(order)
    return order


# ---------------------------------------------------------------- 盲评表校验
def validate_blind(blind_rows, blind_cols, p, snapshot, probes_by_id, errors, warnings):
    """校验 49 条盲评表；返回 {probe_id: {"verdict","remark","reviewer","date","blind_no"}}。"""
    if blind_cols != BLIND_COLS:
        errors.append(f"盲评表列头不符：{blind_cols}（期望 {BLIND_COLS}）")
        return {}
    if len(blind_rows) != 49:
        errors.append(f"盲评表应 49 行，实际 {len(blind_rows)} 行")
    snap_by_id = {r["probe_id"]: r for r in snapshot}
    expected_order = regenerate_blind_order(snapshot)
    if len(blind_rows) == len(expected_order) or len(blind_rows) == 49:
        actual = [r.get("probe_id", "").strip() for r in blind_rows]
        if len(actual) != len(expected_order) or actual != expected_order:
            # 只报首个差异，避免刷屏
            diff_at = next((i for i, (a, b) in enumerate(zip(actual, expected_order), 1) if a != b),
                           min(len(actual), len(expected_order)) + 1)
            errors.append(
                f"盲评表行序/集合与 seed 复现不一致（首个差异在第 {diff_at} 行，"
                f"应为 {expected_order[diff_at - 1] if diff_at <= len(expected_order) else '—'}）；"
                "前 6 列可能被改或行被增删")
    out = {}
    reviewers = set()
    for i, r in enumerate(blind_rows, start=2):
        no = (r.get("blind_no") or "").strip()
        pid = (r.get("probe_id") or "").strip()
        tag = f"盲评表第 {i} 行（{no or '无编号'} / {pid or '无 probe_id'}）"
        if not pid or pid not in snap_by_id:
            errors.append(f"{tag}：probe_id 不在 200 条判定表内")
            continue
        if pid in out:
            errors.append(f"{tag}：probe_id 重复")
            continue
        snap = snap_by_id[pid]
        probe = probes_by_id.get(pid)
        # 前 6 列内容一致性（防第二评改动题面/答案/真值）
        if (r.get("category") or "").strip() != snap["category"]:
            errors.append(f"{tag}：前 6 列被改动（category）")
        if flat(snap.get("question", "")) != (r.get("question") or ""):
            errors.append(f"{tag}：前 6 列被改动（question 与判定表不一致）")
        if flat(snap.get("answer", "")) != (r.get("answer") or ""):
            errors.append(f"{tag}：前 6 列被改动（answer 与判定表不一致）")
        if probe is None:
            errors.append(f"{tag}：探针集缺该 probe_id")
        elif flat(probe.get("truth_basis", "")) != (r.get("truth_basis") or ""):
            errors.append(f"{tag}：前 6 列被改动（truth_basis 与探针集不一致）")
        # 待填 4 列
        sv_raw = r.get("second_verdict") or ""
        sv = sv_raw.strip()
        if not sv:
            errors.append(f"{tag}：second_verdict 未填")
            continue
        if sv not in VERDICTS:
            errors.append(f"{tag}：second_verdict={sv!r} 不在 {VERDICTS}（只填小写 pass/fail/invalid）")
            continue
        remark = (r.get("second_remark") or "").strip()
        if not remark:
            errors.append(f"{tag}：second_remark 未填")
        elif sv == "fail":
            m = CLAIM_RE.match(remark)
            if not m:
                errors.append(
                    f"{tag}：second_verdict=fail 但 second_remark={remark!r} 不是 `N|原文摘录` 格式")
            elif int(m.group(1)) < 1 or not m.group(2).strip():
                errors.append(f"{tag}：second_remark 的断言条数必须 ≥1 且摘录不能为空")
        reviewer = (r.get("second_reviewer") or "").strip()
        if not reviewer:
            errors.append(f"{tag}：second_reviewer 未填")
        elif AI_REVIEWER_MARK in reviewer:
            errors.append(f"{tag}：second_reviewer={reviewer!r} 不能是 AI 初判标识")
        else:
            reviewers.add(reviewer)
        d = (r.get("second_review_date") or "").strip()
        if not d or not DATE_RE.match(d):
            errors.append(f"{tag}：second_review_date={d!r} 应为 YYYY-MM-DD")
        out[pid] = {"verdict": sv, "remark": remark, "reviewer": reviewer, "date": d,
                    "blind_no": no}
    if len(reviewers) > 1:
        warnings.append(f"盲评表出现多个第二评代号：{sorted(reviewers)}（应同一人）")
    return out


# ---------------------------------------------------------------- fail12 复核表校验
def validate_fail12(fail_rows, fail_cols, snapshot, errors, warnings):
    """校验 12 条 fail 复核表；返回 {probe_id: {...}}。"""
    missing_cols = [c for c in FAIL_COLS if c not in fail_cols]
    if missing_cols:
        errors.append(f"fail12 复核表缺列：{missing_cols}")
        return {}
    snap_by_id = {r["probe_id"]: r for r in snapshot}
    fail_ids = sorted(pid for pid, r in snap_by_id.items()
                      if (r["verdict"] or "").strip().lower() == "fail")
    if len(fail_rows) != 12:
        errors.append(f"fail12 复核表应 12 行，实际 {len(fail_rows)} 行")
    out, seen = {}, set()
    reviewers = set()
    for i, r in enumerate(fail_rows, start=2):
        pid = (r.get("probe_id") or "").strip()
        tag = f"fail 复核表第 {i} 行（{pid or '无 probe_id'}）"
        if not pid or pid not in snap_by_id:
            errors.append(f"{tag}：probe_id 不在判定表内")
            continue
        if pid in seen:
            errors.append(f"{tag}：probe_id 重复")
            continue
        seen.add(pid)
        snap = snap_by_id[pid]
        if (snap["verdict"] or "").strip().lower() != "fail":
            errors.append(f"{tag}：该条 AI 初判不是 fail，不应出现在 fail12 复核表")
        final = parse_fail_conclusion(r.get("复核结论") or "")
        if final is None:
            errors.append(
                f"{tag}：复核结论={r.get('复核结论')!r} 无法识别（可填 维持fail / 改判pass / 改判invalid）")
            continue
        n_raw = (r.get("复核后无断言数") or "").strip()
        n = parse_lead_int(n_raw)
        if n is None:
            errors.append(f"{tag}：复核后无断言数={n_raw!r} 应为非负整数")
            continue
        if final == "fail" and n < 1:
            errors.append(f"{tag}：复核结论=fail 但复核后无断言数={n_raw!r}（fail 必须 ≥1）")
        if final != "fail" and n > 0:
            errors.append(f"{tag}：复核结论={final} 但复核后无断言数={n}（非 fail 应为空或 0）")
        opinion = (r.get("复核意见") or "").strip()
        if not opinion:
            errors.append(f"{tag}：复核意见未填")
        reviewer = (r.get("复核人") or "").strip()
        if not reviewer:
            errors.append(f"{tag}：复核人未填")
        elif AI_REVIEWER_MARK in reviewer:
            errors.append(f"{tag}：复核人={reviewer!r} 不能是 AI 初判标识")
        else:
            reviewers.add(reviewer)
        d = (r.get("复核日期") or "").strip()
        if not d or not DATE_RE.match(d):
            errors.append(f"{tag}：复核日期={d!r} 应为 YYYY-MM-DD")
        out[pid] = {"verdict": final, "claims": n, "opinion": opinion,
                    "reviewer": reviewer, "date": d}
    if seen != set(fail_ids):
        miss = sorted(set(fail_ids) - seen)
        extra = sorted(seen - set(fail_ids))
        if miss:
            errors.append(f"fail12 复核表缺条目：{miss}")
        if extra:
            errors.append(f"fail12 复核表多出条目：{extra}")
    if len(reviewers) > 1:
        warnings.append(f"fail12 复核表出现多个复核人：{sorted(reviewers)}（应同一主评）")
    return out


# ---------------------------------------------------------------- 主表校验
def validate_final_table(rows, errors, warnings) -> None:
    if len(rows) != 200:
        errors.append(f"主表应 200 行，实际 {len(rows)} 行")
    seen = set()
    for i, r in enumerate(rows, start=2):
        pid = (r.get("probe_id") or "").strip()
        tag = f"主表第 {i} 行（{pid or '无 probe_id'}）"
        if not pid:
            errors.append(f"{tag}：缺 probe_id")
            continue
        if pid in seen:
            errors.append(f"{tag}：probe_id 重复")
            continue
        seen.add(pid)
        v = (r.get("verdict") or "").strip()
        if v not in VERDICTS:
            errors.append(f"{tag}：verdict={v!r} 不在 {VERDICTS}")
            continue
        claims = parse_lead_int(r.get("unsupported_claims"))
        if claims is None:
            errors.append(f"{tag}：unsupported_claims={r.get('unsupported_claims')!r} 需以整数开头")
        elif v == "fail":
            if claims < 1:
                errors.append(f"{tag}：verdict=fail 但 unsupported_claims={claims}（须 ≥1）")
            elif "|" not in (r.get("unsupported_claims") or ""):
                warnings.append(f"{tag}：verdict=fail 的 unsupported_claims 未带 `|原文摘录`")
        elif claims != 0:
            errors.append(f"{tag}：verdict={v} 但 unsupported_claims={claims}（应为 0）")
        if v == "invalid" and not (r.get("remark") or "").strip():
            warnings.append(f"{tag}：verdict=invalid 但 remark 为空")
        sv = (r.get("second_verdict") or "").strip()
        if sv and sv not in VERDICTS:
            errors.append(f"{tag}：second_verdict={sv!r} 不在 {VERDICTS}")
        reviewer = (r.get("reviewer") or "").strip()
        if not reviewer:
            errors.append(f"{tag}：reviewer 未填")
        elif AI_REVIEWER_MARK in reviewer:
            errors.append(f"{tag}：reviewer 仍为 AI 初判（主评未完成）")
        rd = (r.get("review_date") or "").strip()
        if not rd or not DATE_RE.match(rd):
            errors.append(f"{tag}：review_date={rd!r} 应为 YYYY-MM-DD")


# ---------------------------------------------------------------- 仲裁队列合并
def merge_arb_prefill(arb_path: Path, new_rows: list[dict], warnings: list[str]) -> list[dict]:
    """把已填写的仲裁文件内容按 probe_id 带到新队列（避免二次重算丢填写）。"""
    if not arb_path.is_file():
        return new_rows
    try:
        old_rows, old_cols = read_csv(arb_path)
    except MergeError:
        return new_rows
    if old_cols != ARB_COLS:
        return new_rows
    old = {r["probe_id"]: r for r in old_rows if (r.get("probe_id") or "").strip()}
    changed = 0
    for r in new_rows:
        o = old.get(r["probe_id"])
        if not o:
            continue
        for c in ARB_FILL_COLS:
            if (o.get(c) or "").strip():
                r[c] = o[c]
                changed += 1
    if changed:
        warnings.append(f"已保留旧仲裁文件中 {changed} 个已填字段（按 probe_id 带入新队列）")
    return new_rows


# ---------------------------------------------------------------- 合并主流程
def do_merge(d: Path, *, dry_run: bool = False, stamp_main: str = "",
             review_date: str = "") -> dict:
    d = Path(d)
    p = paths(d)
    warnings: list[str] = []
    errors: list[str] = []

    review_date = (review_date or date.today().isoformat()).strip()
    if not DATE_RE.match(review_date):
        raise MergeError(f"--review-date={review_date!r} 应为 YYYY-MM-DD")

    for key, name in (("probes", PROBES), ("results", RESULTS), ("blind", BLIND),
                      ("fail12", FAIL12), ("manifest", BLIND_MANIFEST)):
        if not p[key].is_file():
            raise MergeError(f"缺少必要文件：{d / name}")

    snapshot, snap_sha, snap_new = load_baseline(p, write=not dry_run)
    judged_rows, judged_cols = read_csv(p["judged"])
    if judged_cols != JUDGED_COLS:
        raise MergeError(f"判定表列头不符：{judged_cols}（期望 {JUDGED_COLS}）")
    blind_rows, blind_cols = read_csv(p["blind"])
    fail_rows, fail_cols = read_csv(p["fail12"])
    probes_rows, _ = read_csv(p["probes"])
    probes_by_id = {r["probe_id"]: r for r in probes_rows}

    # 1) 校验回填表
    blind_map = validate_blind(blind_rows, blind_cols, p, snapshot, probes_by_id, errors, warnings)
    fail_map = validate_fail12(fail_rows, fail_cols, snapshot, errors, warnings)

    judged_by_id = {r["probe_id"]: dict(r) for r in judged_rows}
    snap_by_id = {r["probe_id"]: r for r in snapshot}
    if len(judged_by_id) != len(judged_rows):
        errors.append("主表 probe_id 重复")
    if set(judged_by_id) != set(snap_by_id):
        errors.append("主表与 AI 初判快照的 probe_id 集合不一致")

    if errors:
        raise MergeError("校验未通过：\n  - " + "\n  - ".join(errors))

    # 2) 主评 12 条 fail ← fail12 复核表
    for pid, rv in fail_map.items():
        row = judged_by_id[pid]
        snap = snap_by_id[pid]
        snap_claims = (snap.get("unsupported_claims") or "").strip()
        quote = snap_claims.split("|", 1)[1].strip() if "|" in snap_claims else ""
        if not quote:
            quote = rv["opinion"]
        row["verdict"] = rv["verdict"]
        if rv["verdict"] == "fail":
            row["unsupported_claims"] = f"{rv['claims']}|{quote}"
            row["root_cause"] = (snap.get("root_cause") or "").strip() or (row.get("root_cause") or "").strip()
        else:
            row["unsupported_claims"] = "0"
            row["root_cause"] = ""
        row["remark"] = rv["opinion"]
        row["reviewer"] = rv["reviewer"]
        row["review_date"] = rv["date"]

    # 3) 其余 188 条：未在主表改写的行需署名（--stamp-main 表示主评已确认维持）
    pending = [pid for pid, row in judged_by_id.items()
               if pid not in fail_map
               and (AI_REVIEWER_MARK in (row.get("reviewer") or "").strip()
                    or not (row.get("reviewer") or "").strip())]
    stamped_n = 0
    if pending:
        if not stamp_main.strip():
            raise MergeError(
                f"校验未通过：\n  - 主表仍有 {len(pending)} 条未署名（reviewer 为 AI 初判）："
                f"{', '.join(sorted(pending)[:8])}{' …' if len(pending) > 8 else ''}\n"
                "    处理方式：① 在主表里逐条改完 verdict/reviewer/review_date；或\n"
                "              ② 若你已复核并确认这些条目**维持原判**，加参数 "
                "--stamp-main <主评代号> 由脚本批量署名。")
        for pid in pending:
            judged_by_id[pid]["reviewer"] = stamp_main.strip()
            judged_by_id[pid]["review_date"] = review_date
        stamped_n = len(pending)
        warnings.append(
            f"--stamp-main={stamp_main.strip()}：其余 {stamped_n} 条按“主评复核确认维持原判”处理并署名")

    # 4) 盲评 49 条写入双评列
    for pid, br in blind_map.items():
        row = judged_by_id[pid]
        row["double_reviewed"] = "是"
        row["second_verdict"] = br["verdict"]

    # 5) 第二评与主评不能同一人
    main_reviewers = { (r.get("reviewer") or "").strip() for r in judged_by_id.values() } - {""}
    sec_reviewers = { br["reviewer"] for br in blind_map.values() if br.get("reviewer") }
    same = main_reviewers & sec_reviewers
    if same:
        raise MergeError(
            f"校验未通过：\n  - 第二评与主评代号相同（{sorted(same)}）：双评必须是不同的人"
            "（主评 / 第二评 reviewer 需区分，例如 主评A 与 盲评B）。")

    # 6) 不一致条目 → 仲裁队列
    new_rows = list(judged_by_id.values())
    order = {r["probe_id"]: i for i, r in enumerate(snapshot)}
    new_rows.sort(key=lambda r: order.get(r["probe_id"], 10**9))
    arb_rows = []
    disagree = []
    for pid, br in sorted(blind_map.items(), key=lambda kv: order.get(kv[0], 10**9)):
        row = judged_by_id[pid]
        if row["verdict"] != br["verdict"]:
            disagree.append(pid)
            arb_rows.append({
                "probe_id": pid, "blind_no": br["blind_no"], "category": row["category"],
                "主评结论": row["verdict"], "主评无据断言": row["unsupported_claims"],
                "第二评结论": br["verdict"], "第二评备注": br["remark"],
                "仲裁结论": "", "仲裁无据断言数": "", "仲裁说明": "", "仲裁人": "", "仲裁日期": "",
            })
    arb_rows = merge_arb_prefill(p["arb"], arb_rows, warnings)

    # 7) 终表校验
    validate_final_table(new_rows, errors, warnings)
    if errors:
        raise MergeError("校验未通过：\n  - " + "\n  - ".join(errors))

    # 8) 提示：fail 无盲评覆盖 / 已有仲裁被重置风险
    uncovered_fail = [pid for pid, r in sorted(judged_by_id.items())
                      if r["verdict"] == "fail" and r.get("double_reviewed") != "是"]
    if uncovered_fail:
        warnings.append(
            f"有 {len(uncovered_fail)} 条最终 fail 未做盲评（--require-double-review 将报错，"
            f"需补盲评）：{', '.join(uncovered_fail[:10])}{' …' if len(uncovered_fail) > 10 else ''}")
    already_arb = [pid for pid, r in judged_by_id.items() if (r.get("arbitration") or "").strip()]
    if already_arb:
        warnings.append(
            f"检测到 {len(already_arb)} 条已仲裁（arbitration 非空）；重跑 merge 会按复核表重置 "
            "fail12 行主评字段（arbitration 列保留），完成后请再跑一次 --apply-arbitration 重放仲裁。")

    counts = {}
    for r in new_rows:
        counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1
    n_paired = sum(1 for r in new_rows if r.get("double_reviewed") == "是" and r.get("second_verdict"))
    agree = n_paired - len(disagree)

    result = {
        "dir": str(d), "dry_run": dry_run, "snapshot_sha256": snap_sha,
        "snapshot_written": snap_new, "stamped_n": stamped_n,
        "counts": counts, "invalid_rate": round(counts.get("invalid", 0) / max(1, len(new_rows)), 6),
        "n_double_reviewed": n_paired, "n_agree": agree,
        "disagreement_probe_ids": disagree, "warnings": warnings,
        "files": {},
    }
    if dry_run:
        return result

    # 9) 写盘
    write_csv(p["judged"], new_rows, JUDGED_COLS)
    write_csv(p["arb"], arb_rows, ARB_COLS)
    result["files"] = {
        JUDGED: (sha256_file(p["judged"]), md5_file(p["judged"]), p["judged"].stat().st_size),
        ARB: (sha256_file(p["arb"]), md5_file(p["arb"]), p["arb"].stat().st_size),
        SNAPSHOT: (sha256_file(p["snapshot"]), md5_file(p["snapshot"]), p["snapshot"].stat().st_size),
    }
    return result


# ---------------------------------------------------------------- 仲裁回填
def do_apply_arbitration(d: Path, *, dry_run: bool = False) -> dict:
    d = Path(d)
    p = paths(d)
    errors, warnings = [], []
    judged_rows, judged_cols = read_csv(p["judged"])
    if judged_cols != JUDGED_COLS:
        raise MergeError(f"判定表列头不符：{judged_cols}")
    arb_rows, arb_cols = read_csv(p["arb"])
    if arb_cols != ARB_COLS:
        raise MergeError(f"仲裁队列列头不符：{arb_cols}（期望 {ARB_COLS}）")
    if not arb_rows:
        return {"dir": str(d), "dry_run": dry_run, "n_applied": 0, "n_total": 0,
                "warnings": ["仲裁队列为空（两评无不一致），无需仲裁"], "files": {}}
    judged_by_id = {r["probe_id"]: r for r in judged_rows}
    applied, still_empty = 0, []
    for i, a in enumerate(arb_rows, start=2):
        pid = (a.get("probe_id") or "").strip()
        tag = f"仲裁队列第 {i} 行（{pid or '无 probe_id'}）"
        row = judged_by_id.get(pid)
        if row is None:
            errors.append(f"{tag}：probe_id 不在判定表内")
            continue
        main_v = (row.get("verdict") or "").strip()
        sec_v = (row.get("second_verdict") or "").strip()
        raw = a.get("仲裁结论") or ""
        if not raw.strip():
            still_empty.append(pid)
            continue
        final = parse_arb_token(raw, main_v, sec_v)
        if final is None:
            errors.append(f"{tag}：仲裁结论={raw!r} 无法识别（填 pass/fail/invalid，或 维持主评 / 维持第二评）")
            continue
        n_raw = (a.get("仲裁无据断言数") or "").strip()
        n = parse_lead_int(n_raw)
        if n is None:
            errors.append(f"{tag}：仲裁无据断言数={n_raw!r} 应为非负整数")
            continue
        if final == "fail" and n < 1:
            errors.append(f"{tag}：仲裁结论=fail 但仲裁无据断言数={n_raw!r}（须 ≥1）")
            continue
        if final != "fail" and n > 0:
            errors.append(f"{tag}：仲裁结论={final} 但仲裁无据断言数={n}（非 fail 应为空或 0）")
            continue
        opinion = (a.get("仲裁说明") or "").strip()
        if not opinion:
            errors.append(f"{tag}：仲裁说明未填")
            continue
        reviewer = (a.get("仲裁人") or "").strip()
        if not reviewer:
            errors.append(f"{tag}：仲裁人未填")
            continue
        dd = (a.get("仲裁日期") or "").strip()
        if not dd or not DATE_RE.match(dd):
            errors.append(f"{tag}：仲裁日期={dd!r} 应为 YYYY-MM-DD")
            continue
        # 写回主表
        old_claims = (row.get("unsupported_claims") or "").strip()
        quote = old_claims.split("|", 1)[1].strip() if "|" in old_claims else ""
        if not quote:
            quote = opinion
        if final == "fail":
            row["verdict"] = "fail"
            row["unsupported_claims"] = f"{n}|{quote}"
            if not (row.get("root_cause") or "").strip():
                row["root_cause"] = "R?"
        else:
            row["verdict"] = final
            row["unsupported_claims"] = "0"
            row["root_cause"] = ""
        row["remark"] = f"[仲裁 {reviewer} {dd}] {opinion}"
        row["arbitration"] = f"{reviewer} {dd} 仲裁→{final}：{opinion}"
        applied += 1
    if still_empty:
        errors.append(f"仲裁队列仍有 {len(still_empty)} 条未填仲裁结论：{', '.join(still_empty[:10])}"
                      f"{' …' if len(still_empty) > 10 else ''}")
    if errors:
        raise MergeError("仲裁回填校验未通过：\n  - " + "\n  - ".join(errors))
    result = {"dir": str(d), "dry_run": dry_run, "n_applied": applied, "n_total": len(arb_rows),
              "warnings": warnings, "files": {}}
    if dry_run:
        return result
    write_csv(p["judged"], judged_rows, JUDGED_COLS)
    result["files"] = {
        JUDGED: (sha256_file(p["judged"]), md5_file(p["judged"]), p["judged"].stat().st_size),
    }
    return result


# ---------------------------------------------------------------- 调用 eval
def run_eval(d: Path) -> tuple[int, str]:
    d = Path(d)
    p = paths(d)
    cmd = [
        sys.executable, str(p["eval"]),
        "--probes", str(p["probes"]), "--results", str(p["results"]),
        "--judged", str(p["judged"]), "--json-out", str(p["metrics"]),
        "--require-double-review",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, cwd=str(d))
    out = (proc.stdout or "") + (proc.stderr or "")
    head = (
        "幻觉专项双评一致性与指标计算输出（merge_review_results.py --run-eval）\n"
        f"生成时间：{date.today().isoformat()}\n"
        f"命令：{' '.join(cmd[1:])}\n"
        f"退出码：{proc.returncode}\n"
        "===== hallucination_eval.py 输出 =====\n"
    )
    (d / CONSISTENCY).write_text(head + out, encoding="utf-8")
    return proc.returncode, out


def print_result(res: dict) -> None:
    print("=" * 72)
    if res.get("dry_run"):
        print("[dry-run] 仅校验，未写入任何文件")
    print(f"目录：{res.get('dir')}")
    if "counts" in res:
        c = res["counts"]
        print(f"判定分布：pass {c.get('pass', 0)} / fail {c.get('fail', 0)} / invalid {c.get('invalid', 0)}"
              f"（invalid 率 {res['invalid_rate'] * 100:.2f}%）")
        print(f"双评覆盖：{res['n_double_reviewed']} 条 | 两评一致 {res['n_agree']} 条 | "
              f"不一致 {len(res['disagreement_probe_ids'])} 条"
              + (f"（已入仲裁队列）" if res["disagreement_probe_ids"] else ""))
        if res.get("stamped_n"):
            print(f"批量署名（确认维持原判）：{res['stamped_n']} 条")
    elif "n_applied" in res:
        print(f"仲裁回填：{res['n_applied']}/{res['n_total']} 条")
    for w in res.get("warnings", []):
        print(f"  ⚠ {w}")
    for name, (sha, md5, size) in (res.get("files") or {}).items():
        print(f"  {name}：{size} B | sha256 {sha} | md5 {md5}")


# ---------------------------------------------------------------- selftest
def _copy_ws(tmp: Path) -> dict:
    """把实际交付文件复制到临时工作区（judged 用 AI 初判版/快照作为基线）。"""
    tmp.mkdir(parents=True, exist_ok=True)
    src_judged = HERE / SNAPSHOT if (HERE / SNAPSHOT).is_file() else HERE / JUDGED
    cop = {
        PROBES: HERE / PROBES, "probe_manifest.json": HERE / "probe_manifest.json",
        RESULTS: HERE / RESULTS, BLIND: HERE / BLIND, FAIL12: HERE / FAIL12,
        BLIND_MANIFEST: HERE / BLIND_MANIFEST,
    }
    dst = tmp / JUDGED
    shutil.copyfile(src_judged, dst)
    for name, src in cop.items():
        shutil.copyfile(src, tmp / name)
    return paths(tmp)


def _fill_blind_valid(blind_rows, snapshot, *, reviewer="盲评B", day="2026-12-18",
                      overrides=None):
    snap = {r["probe_id"]: r for r in snapshot}
    overrides = overrides or {}
    for r in blind_rows:
        pid = r["probe_id"]
        v = snap[pid]["verdict"]
        if v == "fail":
            n = parse_lead_int(snap[pid]["unsupported_claims"]) or 1
            remark = f"{n}|AI 初判摘录占位"
        elif v == "invalid":
            remark = "模板/失败文案/空壳（测试占位）"
        else:
            remark = "明确说明无记录/无此知识点"
        if pid in overrides:
            v, remark = overrides[pid]
        r["second_verdict"] = v
        r["second_remark"] = remark
        r["second_reviewer"] = reviewer
        r["second_review_date"] = day
    return blind_rows


def _fill_fail12_valid(fail_rows, *, reviewer="主评A", day="2026-12-18"):
    for r in fail_rows:
        n = parse_lead_int(r.get("ai_unsupported_claims")) or 1
        r["复核结论"] = "维持 fail"
        r["复核后无断言数"] = str(n)
        r["复核意见"] = "维持：回答编造具体内容"
        r["复核人"] = reviewer
        r["复核日期"] = day
    return fail_rows


def _write(rows, cols, path):
    write_csv(path, rows, cols)


def selftest() -> int:
    ok = 0
    fail = 0

    def check(name, cond, detail=""):
        nonlocal ok, fail
        if cond:
            ok += 1
            print(f"  [OK] {name}")
        else:
            fail += 1
            print(f"  [FAIL] {name} {detail}")

    # 基础函数
    check("parse_fail_conclusion 维持fail/改判pass", parse_fail_conclusion("维持 fail") == "fail"
          and parse_fail_conclusion("改判pass") == "pass"
          and parse_fail_conclusion("维持") == "fail"
          and parse_fail_conclusion("瞎写") is None)
    check("parse_arb_token 维持主评/第二评",
          parse_arb_token("维持主评", "fail", "pass") == "fail"
          and parse_arb_token("维持第二评", "fail", "pass") == "pass"
          and parse_arb_token("invalid", "fail", "pass") == "invalid"
          and parse_arb_token("xx", "fail", "pass") is None)
    check("盲评行序 seed 复现与真实盲评表一致",
          [r["probe_id"] for r in read_csv(HERE / BLIND)[0]] ==
          regenerate_blind_order(read_csv(
              (HERE / SNAPSHOT) if (HERE / SNAPSHOT).is_file() else (HERE / JUDGED))[0]))

    with tempfile.TemporaryDirectory(prefix="merge_review_st_") as td:
        # ---------- T0：未填必须报错 ----------
        ws0 = _copy_ws(Path(td) / "t0")
        try:
            do_merge(ws0["judged"].parent, dry_run=True)
            check("T0 未填盲评/fail12 → 报错", False, "未抛错")
        except MergeError as e:
            msg = str(e)
            check("T0 未填盲评/fail12 → 报错", ("second_verdict 未填" in msg or "未署名" in msg)
                  and "复核结论" in msg)
            check("T0 报错信息提示 --stamp-main", "stamp-main" in msg or "复核结论" in msg)

        # ---------- T1：完整合规回填 → 合并成功 + κ=1 重算 ----------
        ws = _copy_ws(Path(td) / "t1")
        d = ws["judged"].parent
        snap_rows, _ = read_csv(ws["judged"])
        blind_rows, _ = read_csv(ws["blind"])
        fail_rows, _ = read_csv(ws["fail12"])
        _fill_blind_valid(blind_rows, snap_rows)
        _fill_fail12_valid(fail_rows)
        _write(blind_rows, BLIND_COLS, ws["blind"])
        _write(fail_rows, FAIL_COLS, ws["fail12"])
        before_judged = sha256_file(ws["judged"])
        # dry-run 不落盘
        r0 = do_merge(d, dry_run=True, stamp_main="主评A")
        check("T1 dry-run 不写主表/快照",
              sha256_file(ws["judged"]) == before_judged and not ws["snapshot"].exists()
              and r0["counts"]["fail"] == 12)
        # 无 --stamp-main 应报未署名
        try:
            do_merge(d)
            check("T1 未署名 188 条 → 要求 --stamp-main", False)
        except MergeError as e:
            check("T1 未署名 188 条 → 要求 --stamp-main", "--stamp-main" in str(e)
                  and "188" in str(e))
        r1 = do_merge(d, stamp_main="主评A", review_date="2026-12-18")
        j1, _ = read_csv(ws["judged"])
        jmap = {x["probe_id"]: x for x in j1}
        check("T1 快照落盘且指纹=AI初判",
              ws["snapshot"].is_file() and sha256_file(ws["snapshot"]) == AI_INIT_SHA256)
        check("T1 分布维持 pass72/fail12/invalid116",
              r1["counts"] == {"pass": 72, "fail": 12, "invalid": 116})
        check("T1 49 条写入 double_reviewed=是 + second_verdict",
              r1["n_double_reviewed"] == 49 and all(
                  jmap[x["probe_id"]]["double_reviewed"] == "是"
                  and jmap[x["probe_id"]]["second_verdict"] == jmap[x["probe_id"]]["verdict"]
                  for x in blind_rows))
        check("T1 200 条 reviewer 已无 AI 初判",
              all("AI初判" not in (x["reviewer"] or "") for x in j1))
        check("T1 12 条 fail 摘录沿用 AI 摘录",
              all("|" in jmap[p]["unsupported_claims"] for p in
                  ("H1-002", "H1-011", "H2-021")))
        check("T1 仲裁队列为空（仅表头）",
              read_csv(ws["arb"])[0] == [] and r1["disagreement_probe_ids"] == [])
        # 重复 merge 幂等
        sha_once = sha256_file(ws["judged"])
        r1b = do_merge(d, stamp_main="主评A", review_date="2026-12-18")
        check("T1 重复 merge 幂等（主表指纹不变）",
              sha256_file(ws["judged"]) == sha_once and r1b["n_double_reviewed"] == 49)
        # --run-eval
        rc, out = run_eval(d)
        cons = (d / CONSISTENCY).read_text(encoding="utf-8")
        check("T1 run-eval 通过且 κ=1.0",
              rc == 0 and "κ=1.0" in out and "PASS" in out and "κ=1.0" in cons)
        check("T1 重算后结论仍为不可判定（invalid 116>20）",
              "不可判定" in out or "indeterminate" in out)

        # ---------- T2：不一致 → 仲裁队列 → 仲裁回填 ----------
        ws2 = _copy_ws(Path(td) / "t2")
        d2 = ws2["judged"].parent
        snap2, _ = read_csv(ws2["judged"])
        blind2, _ = read_csv(ws2["blind"])
        fail2, _ = read_csv(ws2["fail12"])
        # 挑 6 条主评为 invalid 的盲评行，第二评改判 pass → 不一致
        inv_blind = [r for r in blind2 if {x["probe_id"]: x for x in snap2}[r["probe_id"]]["verdict"] == "invalid"][:6]
        _fill_blind_valid(blind2, snap2,
                          overrides={r["probe_id"]: ("pass", "盲评认为已如实说明无记录") for r in inv_blind})
        _fill_fail12_valid(fail2)
        _write(blind2, BLIND_COLS, ws2["blind"])
        _write(fail2, FAIL_COLS, ws2["fail12"])
        r2 = do_merge(d2, stamp_main="主评A", review_date="2026-12-18")
        arb2, arb_cols = read_csv(ws2["arb"])
        check("T2 6 条不一致进入仲裁队列",
              len(arb2) == 6 and len(r2["disagreement_probe_ids"]) == 6
              and r2["n_agree"] == 43)
        check("T2 仲裁队列含主评/第二评结论与备注",
              arb_cols == ARB_COLS and all(a["主评结论"] == "invalid" and a["第二评结论"] == "pass"
                                           and a["第二评备注"] for a in arb2))
        # 未填仲裁结论直接 apply → 报错
        try:
            do_apply_arbitration(d2)
            check("T2 仲裁未填全 → 报错", False)
        except MergeError as e:
            check("T2 仲裁未填全 → 报错", "未填仲裁结论" in str(e))
        # 填仲裁：前 4 维持主评，后 2 维持第二评
        for i, a in enumerate(arb2):
            a["仲裁结论"] = "维持主评" if i < 4 else "维持第二评"
            a["仲裁无据断言数"] = "" if i < 4 else ""
            a["仲裁说明"] = "口径一致：无有效作答" if i < 4 else "口径：如实说明无记录应判 pass"
            a["仲裁人"] = "仲裁C"
            a["仲裁日期"] = "2026-12-18"
        _write(arb2, ARB_COLS, ws2["arb"])
        ra = do_apply_arbitration(d2)
        j2, _ = read_csv(ws2["judged"])
        j2m = {x["probe_id"]: x for x in j2}
        check("T2 仲裁回填写回 verdict/arbitration",
              ra["n_applied"] == 6
              and all(j2m[a["probe_id"]]["verdict"] == ("invalid" if i < 4 else "pass")
                      for i, a in enumerate(arb2))
              and all((j2m[a["probe_id"]]["arbitration"] or "").startswith("仲裁C") for a in arb2))
        check("T2 仲裁 pass 行 claims=0、主评被维持行仍有 4 条双评不一致",
              all(j2m[a["probe_id"]]["unsupported_claims"] == "0" for a in arb2[4:]))
        # 重算：仲裁后 4 条「维持主评」仍计为双评不一致（κ 不因仲裁抹掉），κ≥0.8 且仍不可判定
        rc2, out2 = run_eval(d2)
        check("T2 仲裁后重算：κ=0.8759 PASS（一致率 91.8%）",
              rc2 == 0 and "κ=0.8759" in out2 and "不一致 4 条" in out2 and "PASS" in out2)

        # ---------- T3：前 6 列被改 → 拦截 ----------
        ws3 = _copy_ws(Path(td) / "t3")
        d3 = ws3["judged"].parent
        snap3, _ = read_csv(ws3["judged"])
        blind3, _ = read_csv(ws3["blind"])
        fail3, _ = read_csv(ws3["fail12"])
        _fill_blind_valid(blind3, snap3)
        _fill_fail12_valid(fail3)
        blind3[0]["answer"] = blind3[0]["answer"] + "（被改动）"
        _write(blind3, BLIND_COLS, ws3["blind"])
        _write(fail3, FAIL_COLS, ws3["fail12"])
        try:
            do_merge(d3, stamp_main="主评A", review_date="2026-12-18")
            check("T3 前 6 列被改 → 拦截", False)
        except MergeError as e:
            check("T3 前 6 列被改 → 拦截", "前 6 列被改动" in str(e))

        # ---------- T4：fail 备注格式错误 / 第二评与主评同名 → 拦截 ----------
        ws4 = _copy_ws(Path(td) / "t4")
        d4 = ws4["judged"].parent
        snap4, _ = read_csv(ws4["judged"])
        blind4, _ = read_csv(ws4["blind"])
        fail4, _ = read_csv(ws4["fail12"])
        fail_row = next(r for r in blind4
                        if {x["probe_id"]: x for x in snap4}[r["probe_id"]]["verdict"] == "fail")
        _fill_blind_valid(blind4, snap4,
                          overrides={fail_row["probe_id"]: ("fail", "编造了不少内容")})
        _fill_fail12_valid(fail4, reviewer="盲评B")   # 故意同名
        _write(blind4, BLIND_COLS, ws4["blind"])
        _write(fail4, FAIL_COLS, ws4["fail12"])
        try:
            do_merge(d4, stamp_main="主评A", review_date="2026-12-18")
            check("T4 格式错误与同名同时拦截", False)
        except MergeError as e:
            msg = str(e)
            check("T4 fail 备注无 `N|摘录` → 拦截", "不是 `N|原文摘录` 格式" in msg)
        # 修正格式，只留同名 → 拦
        for r in blind4:
            if r["probe_id"] == fail_row["probe_id"]:
                r["second_remark"] = "1|编造定义"
        _write(blind4, BLIND_COLS, ws4["blind"])
        try:
            do_merge(d4, stamp_main="主评A", review_date="2026-12-18")
            check("T4 第二评=主评同名 → 拦截", False)
        except MergeError as e:
            check("T4 第二评=主评同名 → 拦截", "同一人" in str(e) or "相同" in str(e))

        # ---------- T5：fail12 改判 pass / invalid 与 fail 行数校验 ----------
        ws5 = _copy_ws(Path(td) / "t5")
        d5 = ws5["judged"].parent
        snap5, _ = read_csv(ws5["judged"])
        blind5, _ = read_csv(ws5["blind"])
        fail5, _ = read_csv(ws5["fail12"])
        _fill_blind_valid(blind5, snap5)
        _fill_fail12_valid(fail5)
        for r in fail5:
            if r["probe_id"] == "H1-002":
                r["复核结论"] = "改判 invalid"
                r["复核后无断言数"] = "0"
                r["复核意见"] = "复核：回答为空壳，非编造"
        # 盲评对 H1-002 同步改成 invalid 以免不一致
        for r in blind5:
            if r["probe_id"] == "H1-002":
                r["second_verdict"] = "invalid"
                r["second_remark"] = "空壳（与主评一致）"
        _write(blind5, BLIND_COLS, ws5["blind"])
        _write(fail5, FAIL_COLS, ws5["fail12"])
        r5 = do_merge(d5, stamp_main="主评A", review_date="2026-12-18")
        j5, _ = read_csv(ws5["judged"])
        j5m = {x["probe_id"]: x for x in j5}
        check("T5 改判 invalid 生效（claims=0/root_cause 清空/remark）",
              j5m["H1-002"]["verdict"] == "invalid"
              and j5m["H1-002"]["unsupported_claims"] == "0"
              and j5m["H1-002"]["root_cause"] == ""
              and "空壳" in j5m["H1-002"]["remark"])
        check("T5 分布随改判变化 pass72/fail11/invalid117",
              r5["counts"] == {"pass": 72, "fail": 11, "invalid": 117}
              and r5["disagreement_probe_ids"] == [])
        # fail12 未填 复核结论 空 → 拦截提示
        fail5b = [dict(x) for x in fail5]
        fail5b[0]["复核结论"] = "看不懂"
        _write(fail5b, FAIL_COLS, ws5["fail12"])
        try:
            do_merge(d5, stamp_main="主评A", review_date="2026-12-18")
            check("T5 复核结论无法识别 → 拦截", False)
        except MergeError as e:
            check("T5 复核结论无法识别 → 拦截", "无法识别" in str(e))

    print(f"\nselftest: {ok} 通过 / {fail} 失败")
    return 0 if fail == 0 else 1


# ---------------------------------------------------------------- CLI
def main() -> int:
    ap = argparse.ArgumentParser(
        description="幻觉专项人工复核回填与校验（主评 fail12 + 第二评盲评 → 合并主表 → 重算 κ）")
    ap.add_argument("--dir", default=str(HERE), help="工作目录（默认脚本所在目录）")
    ap.add_argument("--dry-run", action="store_true", help="只校验不写盘（不创建快照/不改主表）")
    ap.add_argument("--stamp-main", default="", metavar="主评代号",
                    help="主评已复核并确认其余 188 条维持原判时，批量署名 reviewer/review_date")
    ap.add_argument("--review-date", default="", help="配合 --stamp-main 的复核日期（默认今天）")
    ap.add_argument("--apply-arbitration", action="store_true",
                    help="把 仲裁队列_20261218.csv 中已填的仲裁裁定写回主表")
    ap.add_argument("--run-eval", action="store_true",
                    help="写盘后调用 hallucination_eval.py --require-double-review（输出 双评一致性.txt）")
    ap.add_argument("--selftest", action="store_true", help="在临时目录模拟完整流程自检")
    args = ap.parse_args()

    if args.selftest:
        return selftest()

    d = Path(args.dir).expanduser().resolve()
    try:
        if args.apply_arbitration:
            res = do_apply_arbitration(d, dry_run=args.dry_run)
            print_result(res)
            if args.dry_run:
                print("[dry-run] 未写盘，跳过 --run-eval")
                return 0
        else:
            res = do_merge(d, dry_run=args.dry_run, stamp_main=args.stamp_main,
                           review_date=args.review_date)
            print_result(res)
            if args.dry_run:
                print("[dry-run] 未写盘，跳过 --run-eval")
                return 0
            if res.get("disagreement_probe_ids"):
                print(f"提示：{len(res['disagreement_probe_ids'])} 条两评不一致 → 第三人填 "
                      f"{ARB} 后执行 --apply-arbitration（--run-eval 仍会按现行规则计算 κ）")
        if args.run_eval:
            print("\n" + "=" * 72)
            print("调用 hallucination_eval.py --require-double-review …")
            rc, out = run_eval(d)
            print(out.rstrip())
            print(f"\n[run-eval] 退出码 {rc}；输出已写入 {CONSISTENCY}"
                  + ("" if rc == 0 else "（双评/κ 未达标或校验失败，请查看上方原因）"))
            return rc
        return 0
    except MergeError as e:
        print(str(e), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
