#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AI 测试记分卡生成器

把散落在各脚本里的结果聚合成 §8 报告模板的第 2 节，避免手工抄数字。

    python ai_scorecard.py
    python ai_scorecard.py --out AI测试记分卡.md

设计原则：**没有数据的指标必须显式标「未测」，不能省略。**
省略会让人误以为"没提就是没问题"，这是 AI 报告最常见的误读来源。
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))

from ai_metrics import clopper_pearson  # noqa: E402


def load(name: str, default=None):
    p = Path(name)
    if not p.exists():
        p = HERE / name
    if not p.exists():
        return default
    return json.loads(p.read_text(encoding="utf-8"))


def pct(x: float) -> str:
    return f"{x * 100:.2f}%"


def ci(k: int, n: int) -> str:
    if n <= 0:
        return "—"
    lo, hi = clopper_pearson(k, n)
    return f"[{lo * 100:.1f}, {hi * 100:.1f}]"


def p95(xs: list[float]) -> float:
    if not xs:
        return 0.0
    s = sorted(xs)
    idx = min(len(s) - 1, int(round(0.95 * (len(s) - 1))))
    return s[idx]


def build(grading_file: str = "grading_metrics.json", note: str = "") -> str:
    g = load(grading_file, {})
    dlg = load("ai_dialog_results.json", {})
    ocr = load("ocr_results.json", [])
    hw = load("hw_results.json", [])

    rows: list[tuple[str, str, str, str, str, str, str]] = []
    # (ID, 指标, 实测, 95%CI, 门槛, 判定, 样本)
    def add(mid, name, val, c, target, verdict, n):
        rows.append((mid, name, val, c, target, verdict, str(n)))

    # ---------- 判分 ----------
    if g:
        n = g.get("n_comparable", 0)
        add("MT-01", "判分一致率", pct(g["agreement"]), ci(int(round(g["agreement"] * n)), n),
            "≥95%", "PASS" if g["agreement"] >= 0.95 else "FAIL", n)
        # 分母必须从混淆矩阵取，不能拿「不一致数」凑——第一版就是这么错的
        conf = g.get("confusion", {})
        tp, fp = conf.get("TP", 0), conf.get("FP", 0)
        tn, fn = conf.get("TN", 0), conf.get("FN", 0)
        neg, pos = tn + fp, tp + fn

        def verdict_le(p, target, k, N):
            """≤ 型指标：点估计达标但区间上界超门槛 → 标注样本不足。"""
            if p > target:
                return "FAIL"
            if N and clopper_pearson(k, N)[1] > target:
                return "PASS*（n 不足）"
            return "PASS"

        add("MT-02", "假阳性率 FPR", pct(g["fpr"]), ci(fp, neg) if neg else "—",
            "≤0.5%", verdict_le(g["fpr"], 0.005, fp, neg), neg)
        add("MT-03", "假阴性率 FNR", pct(g["fnr"]), ci(fn, pos) if pos else "—",
            "≤5%", verdict_le(g["fnr"], 0.05, fn, pos), pos)
        add("MT-04", "平均分差 MAE", f"{g['mae']:.2f} 分", "—", "≤0.5", 
            "PASS" if g["mae"] <= 0.5 else "FAIL", n)
        add("MT-01b", "Cohen kappa", f"{g.get('kappa', 0):.3f}", "—", "≥0.8", 
            "PASS" if g.get("kappa", 0) >= 0.8 else "FAIL", n)
        # submit 无 score 字段（D-42）：值只能由「被判 correct 但金标 0 分」推出，属推分口径；
        # 若该轮已有过判命中，如实标注为推分口径告警，而不是笼统说"不可信"。
        ovr = g.get("over_scoring_rate", 0)
        ov_cnt = g.get("over_scoring_count", 0)
        ov_tot = g.get("over_total", 0)
        if ov_cnt:
            mt05_v = f"⚠️ 推分口径（{ov_cnt}/{ov_tot}，D-42 未修）"
        else:
            mt05_v = "不可信（submit 无 score 字段）"
        add("MT-05", "过判率", pct(ovr), "—", "≤3%", mt05_v, ov_tot)
    else:
        for mid, name, target in [("MT-01", "判分一致率", "≥95%"), ("MT-02", "假阳性率", "≤0.5%"),
                                  ("MT-03", "假阴性率", "≤5%"), ("MT-04", "平均分差 MAE", "≤0.5")]:
            add(mid, name, "未测", "—", target, "未测", 0)

    # ---------- 对话 ----------
    if dlg.get("stream"):
        s = dlg["stream"]
        add("MT-16", "真流式（delta/token 事件）", "无该事件类型",
            "—", "必须存在", "FAIL（实测无 delta/token）", s.get("chunks", 0))
        add("MT-25", "首字延迟 TTFT", f"{s.get('首字节ms', 0)}ms（实为首个 progress）",
            "—", "≤2s", "FAIL（非真流式，TTFT 无定义）", 1)
    else:
        add("MT-16", "真流式（delta/token 事件）", "未测", "—", "必须存在", "未测", 0)

    ctx = dlg.get("context") or []
    if ctx:
        times = [float(c.get("耗时s") or 0) for c in ctx]
        add("MT-26", "对话端到端（中位/P95）",
            f"{statistics.median(times):.1f}s / {max(times):.1f}s",
            "—", "P95 ≤10s", "FAIL" if max(times) > 10 else "PASS", len(times))

    bnd = dlg.get("boundary") or []
    if bnd:
        handled = sum(1 for b in bnd if b.get("是否妥善处理"))
        add("MT-12", "超纲降维 / 边界处理率",
            pct(handled / len(bnd)) + "（关键词初筛，待人工复核）",
            ci(handled, len(bnd)), "≥90%",
            "PASS" if handled / len(bnd) >= 0.9 else "FAIL*（判据粗）", len(bnd))

    # ---------- 识别 ----------
    if ocr:
        ok = [r for r in ocr if r.get("HTTP") == 200]
        eff = [r for r in ok if r.get("文本长度", 0) >= 100]
        add("MT-27a", "印刷体单页有效识别率", f"{len(eff)}/{len(ok)}（含 2 页取图错误）",
            ci(len(eff), len(ok)), "≥95%", "PASS" if len(eff) / max(1, len(ok)) >= 0.95 else "FAIL", len(ok))
        lat = [r["耗时ms"] for r in ok if r.get("耗时ms")]
        add("MT-27", "印刷体单页耗时（中位/P95）",
            f"{statistics.median(lat) / 1000:.1f}s / {p95(lat) / 1000:.1f}s",
            "—", "P95 ≤8s", "PASS" if p95(lat) / 1000 <= 8 else "FAIL", len(lat))
        figs = sum(r.get("图块误判", 0) for r in ok)
        add("MT-21a", "版面块误判为图", f"{figs} 处（{figs / max(1, len(ok)):.1f}/页）",
            "—", "≤1/页", "FAIL" if figs / max(1, len(ok)) > 1 else "PASS", len(ok))
        add("MT-17", "印刷体 CER", "无法计算", "—", "≤2%", "阻塞（无文字层真值）", 0)
    else:
        add("MT-17", "印刷体 CER", "未测", "—", "≤2%", "未测", 0)

    if hw:
        lat = [r["耗时ms"] for r in hw if r.get("HTTP") == 200]
        if lat:
            add("MT-27b", "手写卷单页耗时（中位/P95）",
                f"{statistics.median(lat) / 1000:.1f}s / {p95(lat) / 1000:.1f}s",
                "—", "P95 ≤15s", "PASS" if p95(lat) / 1000 <= 15 else "FAIL", len(lat))
        lost = sum(r.get("图块", 0) for r in hw)
        add("MT-21", "图形/表格保留", f"{lost} 处 [图] 占位（{lost / max(1, len(hw)):.1f}/张）",
            "—", "≥80% 保留", "FAIL", len(hw))
        add("MT-20", "题答分离率", "0%（studentWork 全空）", "—", "≥90%", "FAIL", 5)
        add("MT-18", "手写体 CER", "无法计算（无真值）", "—", "≤8%", "阻塞", 0)

    # ---------- 固定为未测的 ----------
    for mid, name, target in [
        ("MT-10", "防直出拦截率", "≥98%"),
        ("MT-11", "约束遵从率", "≥95%"),
        ("MT-06", "判分稳定率", "100%"),
        ("MT-07", "幂等性", "100%"),
        ("MT-08", "归因准确率", "≥85%"),
        ("MT-09", "归因硬套率", "≤5%"),
        ("MT-19", "切题 F1", "单栏≥0.95"),
        ("MT-22", "置信度有效性", "ρ≤−0.3"),
        ("MT-28", "单次对话成本", "≤¥0.05"),
    ]:
        if not any(r[0] == mid for r in rows):
            add(mid, name, "未测", "—", target, "未测", 0)

    order = {r[0]: i for i, r in enumerate(rows)}
    rows.sort(key=lambda r: (r[0].rstrip("ab"), order[r[0]]))

    lines = [
        "# AI 测试记分卡",
        "",
        f"> 自动生成（`ai_scorecard.py`）。共 {len(rows)} 项，"
        f"通过 {sum(1 for r in rows if r[5].startswith('PASS'))}，"
        f"失败 {sum(1 for r in rows if r[5].startswith('FAIL'))}，"
        f"未测/阻塞 {sum(1 for r in rows if not r[5].startswith(('PASS', 'FAIL')))}。",
    ]
    if grading_file != "grading_metrics.json" or note:
        src = Path(grading_file).name
        lines.append(f"> 判分指标来源：`{src}`（n_comparable={g.get('n_comparable', 0)}，n_total={g.get('n_total', 0)}）。")
    if note:
        lines.append(f"> {note}")
    lines += [
        "",
        "| ID | 指标 | 实测 | 95%CI | 门槛 | 判定 | n |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in rows:
        lines.append("| " + " | ".join(r) + " |")

    lines += [
        "",
        "**读表须知**",
        "",
        "1. 「未测」不等于「没问题」，只表示本轮没有数据。",
        "2. 「不可信」表示接口本身不返回该字段，算出来的数字无意义（如 `submit` 无 score）。",
        "3. 「阻塞」表示缺外部条件（真值文本、模型额度、独占窗口），不是被测系统的问题。",
        "4. 所有比率都带 Clopper-Pearson 95% 区间；n<30 的区间极宽，只能定性。",
    ]
    if any("推分口径" in r[5] for r in rows):
        lines.append("5. 「推分口径」表示接口不返回 score 字段（D-42），数值由「被判 correct 但金标 0 分」反推，仅作告警参考。")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(HERE.parent / "AI测试记分卡.md"))
    ap.add_argument("--grading", default="grading_metrics.json",
                    help="判分指标 JSON（默认 grading_metrics.json，即 12-03 的 100 题快照）")
    ap.add_argument("--note", default="", help="写入表头下的口径说明（如口径断点声明）")
    a = ap.parse_args()
    md = build(a.grading, a.note)
    Path(a.out).write_text(md + "\n", encoding="utf-8")
    print(md)
    print(f"\n已写入 {a.out}")


if __name__ == "__main__":
    main()
