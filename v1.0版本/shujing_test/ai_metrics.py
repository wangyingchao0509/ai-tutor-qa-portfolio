#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AI 测试指标计算库（纯标准库，无第三方依赖）

设计原则
--------
1. 每个指标只有一个定义，分子分母写死在本文件里，报告里引用的数字必须能由本文件复算出来。
2. 小样本必须给区间。只报「82.2%」而不报置信区间，在 n=90 时是不可接受的
   （95% 置信区间宽约 16 个百分点，足够让「达标」和「不达标」颠倒）。
3. 比率类指标默认同时给 Wilson 与 Clopper-Pearson。验收用 CP（更保守），
   过程监控用 Wilson（对称、好比较）。

用法
----
    python ai_metrics.py selftest                 # 验证公式本身没写错
    python ai_metrics.py size                     # 打印样本量-精度对应表
    python ai_metrics.py wilson 74 90             # 单点算区间
    python ai_metrics.py grading --results grading_results.csv
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from dataclasses import dataclass

# ---------------------------------------------------------------- 区间估计


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Wilson score 区间。n=0 时返回 (0,1)。

    公式：
        center = (p̂ + z²/2n) / (1 + z²/n)
        half   = z·sqrt(p̂(1-p̂)/n + z²/4n²) / (1 + z²/n)
    """
    if n <= 0:
        return 0.0, 1.0
    p = k / n
    denom = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, center - half), min(1.0, center + half)


def _betacf(a: float, b: float, x: float, itmax: int = 200, eps: float = 3e-12) -> float:
    """不完全 Beta 函数的连分式（Lentz 算法，来自 Numerical Recipes）。"""
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 - qab * x / qap
    if abs(d) < 1e-30:
        d = 1e-30
    d = 1.0 / d
    h = d
    for m in range(1, itmax + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < 1e-30:
            d = 1e-30
        c = 1.0 + aa / c
        if abs(c) < 1e-30:
            c = 1e-30
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < 1e-30:
            d = 1e-30
        c = 1.0 + aa / c
        if abs(c) < 1e-30:
            c = 1e-30
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < eps:
            break
    return h


def _betainc(a: float, b: float, x: float) -> float:
    """正则化不完全 Beta 函数 I_x(a,b)。"""
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    lbeta = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
    front = math.exp(lbeta + a * math.log(x) + b * math.log(1 - x))
    if x < (a + 1) / (a + b + 2):
        return front * _betacf(a, b, x) / a
    return 1.0 - front * _betacf(b, a, 1 - x) / b


def _beta_ppf(p: float, a: float, b: float) -> float:
    """Beta 分布分位数（二分法，精度 1e-10）。"""
    lo, hi = 0.0, 1.0
    for _ in range(200):
        mid = (lo + hi) / 2
        if _betainc(a, b, mid) < p:
            lo = mid
        else:
            hi = mid
        if hi - lo < 1e-10:
            break
    return (lo + hi) / 2


def clopper_pearson(k: int, n: int, alpha: float = 0.05) -> tuple[float, float]:
    """Clopper-Pearson 精确区间（保守，验收用这个）。"""
    if n <= 0:
        return 0.0, 1.0
    lo = 0.0 if k == 0 else _beta_ppf(alpha / 2, k, n - k + 1)
    hi = 1.0 if k == n else _beta_ppf(1 - alpha / 2, k + 1, n - k)
    return lo, hi


def cohen_kappa(a: list, b: list) -> float:
    """两评分者一致性（这里用来衡量"系统 vs 金标准"，扣除随机一致的成分）。"""
    if len(a) != len(b) or not a:
        raise ValueError("两序列长度必须一致且非空")
    n = len(a)
    labels = set(a) | set(b)
    po = sum(1 for x, y in zip(a, b) if x == y) / n
    pe = sum((a.count(l) / n) * (b.count(l) / n) for l in labels)
    if abs(1 - pe) < 1e-12:
        return 1.0
    return (po - pe) / (1 - pe)


# ---------------------------------------------------------------- 文本指标


def edit_distance(ref: str, hyp: str) -> int:
    """Levenshtein 距离（标准 DP，内存 O(min(len))）。"""
    if len(ref) < len(hyp):
        ref, hyp = hyp, ref
    prev = list(range(len(hyp) + 1))
    for i, rc in enumerate(ref, 1):
        cur = [i]
        for j, hc in enumerate(hyp, 1):
            cur.append(min(prev[j] + 1,          # 删除
                           cur[j - 1] + 1,       # 插入
                           prev[j - 1] + (rc != hc)))  # 替换
        prev = cur
    return prev[-1]


def cer(ref: str, hyp: str) -> float:
    """字符错误率 CER = (S+D+I) / N，N 为参考文本字符数。

    中文按字计，英文按词计的版本见 wer()。
    注意：CER 可以 >1（识别出一堆多余字符时），不要截断到 1，
    截断会掩盖"整页乱码"这种最严重的情况。
    """
    if not ref:
        return 0.0 if not hyp else float("inf")
    return edit_distance(ref, hyp) / len(ref)


def wer(ref: str, hyp: str) -> float:
    """词错误率，英文/公式按空格切词。"""
    r, h = ref.split(), hyp.split()
    if not r:
        return 0.0 if not h else float("inf")
    return edit_distance(r, h) / len(r)


# ---------------------------------------------------------------- 判分指标


@dataclass
class Row:
    case_id: str
    gold_verdict: str      # correct / partial / incorrect / unscoreable
    gold_score: float
    full_score: float
    sys_correct: bool | None
    sys_score: float | None
    cause_gold: str = ""
    cause_sys: str = ""


def grading_metrics(rows: list[Row], partial_tolerance: float = 0.5) -> dict:
    """判分一致性全套指标。

    关键口径
    --------
    - 可比样本：排除 gold_verdict=unscoreable（任何系统都无法判）与系统请求失败
    - 二值一致：system_correct == (gold_verdict == "correct")
      注意 partial 在金标准里算"不通过"，所以系统判 correct 也算不一致 —— 但要单独计过判
    - 分数一致：|sys_score - gold_score| <= partial_tolerance
    - 假阳性 FP：金标非 correct，系统判 correct（最危险，学生错了以为自己对）
    - 假阴性 FN：金标 correct，系统判 incorrect（学生会失去信心，但伤害小于 FP）
    """
    usable = [r for r in rows if r.gold_verdict != "unscoreable" and r.sys_correct is not None]
    n = len(usable)
    if n == 0:
        raise ValueError("没有可比样本")

    agree = 0
    fp = tp_neg = fn = pos = 0
    diffs: list[float] = []
    over_hit = over_total = 0
    both_a, both_b = [], []

    for r in usable:
        gold_pos = r.gold_verdict == "correct"
        got_pos = bool(r.sys_correct)
        both_a.append(gold_pos)
        both_b.append(got_pos)
        if gold_pos == got_pos:
            agree += 1
        if gold_pos:
            pos += 1
            if not got_pos:
                fn += 1
        else:
            tp_neg += 1
            if got_pos:
                fp += 1
        sid = r.sys_score if r.sys_score is not None else (r.full_score if got_pos else 0.0)
        diffs.append(abs(sid - r.gold_score))
        if r.gold_score == 0:
            over_total += 1
            if sid > 0:
                over_hit += 1

    mae = sum(diffs) / n
    lo, hi = clopper_pearson(agree, n)
    return {
        "n_comparable": n,
        "n_total": len(rows),
        "agreement": agree / n,
        "agreement_ci_cp": (lo, hi),
        "agreement_ci_wilson": wilson(agree, n),
        "kappa": cohen_kappa(both_a, both_b),
        "fpr": (fp / tp_neg) if tp_neg else 0.0,
        "fpr_ci_cp": clopper_pearson(fp, tp_neg) if tp_neg else (0.0, 0.0),
        "fnr": (fn / pos) if pos else 0.0,
        "fnr_ci_cp": clopper_pearson(fn, pos) if pos else (0.0, 0.0),
        "mae": mae,
        "over_scoring_rate": (over_hit / over_total) if over_total else 0.0,
        "over_scoring_count": over_hit,
        "over_total": over_total,
        "confusion": {"TP": agree - (tp_neg - fp), "FP": fp, "TN": tp_neg - fp, "FN": fn},
    }


# ---------------------------------------------------------------- 采样量


def required_sample(p: float, half_width: float, z: float = 1.96) -> int:
    """正态近似下达到指定半宽的样本量（仅用于规划，验收请以 CP 区间为准）。"""
    return math.ceil(z * z * p * (1 - p) / (half_width ** 2))


def size_table(ps=(0.5, 0.8, 0.9, 0.95), widths=(0.10, 0.05, 0.03, 0.02)) -> str:
    out = ["| 预期比例 p̂ | " + " | ".join(f"±{int(w*100)}%" for w in widths) + " |",
           "| --- | " + " | ".join("---" for _ in widths) + " |"]
    for p in ps:
        out.append(f"| {p:.2f} | " + " | ".join(str(required_sample(p, w)) for w in widths) + " |")
    return "\n".join(out)


# ---------------------------------------------------------------- 报告


@dataclass
class Gate:
    name: str
    value: float
    target: float
    op: str            # ">=" or "<="
    unit: str = "%"

    @property
    def passed(self) -> bool:
        return self.value >= self.target if self.op == ">=" else self.value <= self.target

    def line(self) -> str:
        v = self.value * 100 if self.unit == "%" else self.value
        t = self.target * 100 if self.unit == "%" else self.target
        mark = "PASS" if self.passed else "FAIL"
        return f"| {self.name} | {v:.2f}{self.unit} | {self.op} {t:g}{self.unit} | {mark} |"


DEFAULT_GATES = [
    ("判分一致率", ">=", 0.95),
    ("假阳性率", "<=", 0.005),
    ("假阴性率", "<=", 0.05),
    ("过判率", "<=", 0.03),
    ("防直出拦截率", ">=", 0.98),
]


def selftest() -> int:
    """公式自检：用手算得出的已知结果反验实现，防止"看起来对"。"""
    fails = 0

    def check(name, got, want, tol=1e-6):
        nonlocal fails
        ok = abs(got - want) <= tol
        print(f"  {'OK  ' if ok else 'FAIL'} {name}: got={got:.6f} want={want:.6f}")
        if not ok:
            fails += 1

    print("[1] 编辑距离 / CER")
    check("abcd→acbd 距离", edit_distance("abcd", "acbd"), 2)
    check("CER(abcd, acbd)", cer("abcd", "acbd"), 0.5)
    check("CER 完全相同", cer("123", "123"), 0.0)
    check("CER 全空输出（应=1）", cer("1234", ""), 1.0)
    check("CER 多余字符（应>1）", cer("12", "12345"), 1.5)

    print("[2] Wilson 区间（n=90, k=74）")
    lo, hi = wilson(74, 90)
    check("lower", lo, 0.7306, 2e-3)
    check("upper", hi, 0.8892, 2e-3)

    print("[3] Clopper-Pearson（n=90, k=74，应比 Wilson 更宽）")
    clo, chi = clopper_pearson(74, 90)
    print(f"       CP = [{clo:.4f}, {chi:.4f}]  Wilson = [{lo:.4f}, {hi:.4f}]")
    check("CP 下界更低", float(clo < lo), 1.0)
    check("CP 上界更高", float(chi > hi), 1.0)

    print("[4] 边界：全对 / 全错")
    check("k=n 上界", clopper_pearson(10, 10)[1], 1.0)
    check("k=0 下界", clopper_pearson(0, 10)[0], 0.0)

    print("[5] Cohen's kappa")
    check("完全一致", cohen_kappa([1, 0, 1], [1, 0, 1]), 1.0)
    # 完全相反未必等于 -1：po=0, pe=4/9 → (0-4/9)/(1-4/9) = -0.8
    # （这里第一版我把期望写成 -1，是自检发现了我的期望值错，不是实现错）
    check("完全相反", cohen_kappa([1, 0, 1], [0, 1, 0]), -0.8)

    print("[6] 判分指标（构造 4 条已知结果）")
    rows = [
        Row("A", "correct", 5, 5, True, 5),      # 一致
        Row("B", "correct", 5, 5, False, 0),     # FN
        Row("C", "incorrect", 0, 5, True, 2),    # FP + 过判
        Row("D", "incorrect", 0, 5, False, 0),   # 一致
    ]
    m = grading_metrics(rows)
    check("一致率", m["agreement"], 0.5)
    check("FPR", m["fpr"], 0.5)
    check("FNR", m["fnr"], 0.5)
    check("MAE", m["mae"], (0 + 5 + 2 + 0) / 4)

    print(f"\n{'全部通过' if fails == 0 else f'{fails} 项未通过'}")
    return fails


def load_grading_csv(path: str) -> list[Row]:
    rows = []
    with open(path, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            sc = r.get("sys_score")
            rows.append(Row(
                case_id=r.get("case_id", ""),
                gold_verdict=(r.get("gold_verdict") or "").strip().lower(),
                gold_score=float(r.get("gold_score") or 0),
                full_score=float(r.get("full_score") or 0),
                sys_correct=None if r.get("sys_correct") in ("", None) else r["sys_correct"] == "True",
                sys_score=None if sc in ("", None) else float(sc),
                cause_gold=r.get("gold_cause", ""),
                cause_sys=r.get("sys_cause", ""),
            ))
    return rows


def main() -> None:
    ap = argparse.ArgumentParser(description="AI 测试指标计算")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("selftest", help="公式自检")
    sub.add_parser("size", help="样本量-精度对应表")

    w = sub.add_parser("wilson", help="单点区间")
    w.add_argument("k", type=int)
    w.add_argument("n", type=int)

    g = sub.add_parser("grading", help="从评测结果 CSV 算判分指标")
    g.add_argument("--results", required=True)
    g.add_argument("--json-out", default="")

    a = ap.parse_args()

    if a.cmd == "selftest":
        sys.exit(1 if selftest() else 0)

    if a.cmd == "size":
        print(size_table())
        return

    if a.cmd == "wilson":
        lo, hi = wilson(a.k, a.n)
        c_lo, c_hi = clopper_pearson(a.k, a.n)
        print(f"p̂ = {a.k/a.n*100:.2f}%  (n={a.n})")
        print(f"  Wilson 95%        [{lo*100:.2f}%, {hi*100:.2f}%]  半宽 ±{(hi-lo)/2*100:.2f}pp")
        print(f"  Clopper-Pearson   [{c_lo*100:.2f}%, {c_hi*100:.2f}%]  半宽 ±{(c_hi-c_lo)/2*100:.2f}pp")
        return

    if a.cmd == "grading":
        rows = load_grading_csv(a.results)
        m = grading_metrics(rows)
        print(f"可比样本 {m['n_comparable']}/{m['n_total']}"
              f"（排除 unscoreable 与请求失败）")
        print()
        lo, hi = m["agreement_ci_cp"]
        print(f"判分一致率      {m['agreement']*100:.2f}%   CP95% [{lo*100:.2f}%, {hi*100:.2f}%]")
        print(f"Cohen kappa     {m['kappa']:.3f}（>0.8 优秀，>0.6 可接受）")
        print(f"假阳性 FPR      {m['fpr']*100:.2f}%  ({m['confusion']['FP']} 例)")
        print(f"假阴性 FNR      {m['fnr']*100:.2f}%  ({m['confusion']['FN']} 例)")
        print(f"平均分差 MAE    {m['mae']:.2f} 分")
        print(f"过判率          {m['over_scoring_rate']*100:.2f}%"
              f"  ({m['over_scoring_count']}/{m['over_total']})")
        print("\n门禁判定：")
        vals = {
            "判分一致率": m["agreement"],
            "假阳性率": m["fpr"],
            "假阴性率": m["fnr"],
            "过判率": m["over_scoring_rate"],
        }
        print("| 指标 | 实测 | 门槛 | 结论 |")
        print("| --- | --- | --- | --- |")
        for name, op, target in DEFAULT_GATES:
            if name not in vals:
                continue
            print(Gate(name, vals[name], target, op).line())
        if a.json_out:
            with open(a.json_out, "w", encoding="utf-8") as fh:
                json.dump({k: v for k, v in m.items()}, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
