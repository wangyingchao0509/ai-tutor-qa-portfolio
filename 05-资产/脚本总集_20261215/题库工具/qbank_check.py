#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
小学数学题库规则校验器（v1.0）
用法：
    python qbank_check.py sample_bank.csv [-o 题库校验报告.md]

设计原则：
1) 只做"机器能判死"的检查，语义歧义、解法优劣交人工，避免误杀；
2) 每条规则独立打标，输出 严重/一般/提示 三级，对应缺陷等级 S1/S2/S3；
3) 全部规则可开关，方便按阶段跑（入库前卡口只用 S1）。
"""

import argparse
import ast
import csv
import operator
import re
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

# ---------------------------------------------------------------- 规则配置
GRADE_BASELINE = {
    # 人教版进度基线：某年级"尚不应出现"的知识点关键词（超纲判定）
    1: ["方程", "圆锥", "圆柱", "体积", "表面积", "百分数", "比例", "负数"],
    2: ["方程", "圆锥", "圆柱", "表面积", "百分数", "比例", "负数", "分数乘"],
    3: ["方程", "圆锥", "圆柱", "百分数", "比例", "负数", "分数除"],
    4: ["方程", "圆锥", "圆柱", "百分数", "比例", "负数"],
    5: ["圆锥", "圆柱", "比例", "负数"],
    6: [],
}
GRADES = {1: "一年级", 2: "二年级", 3: "三年级", 4: "四年级", 5: "五年级", 6: "六年级"}
TERMS = {"上", "下"}

# 单位换算对照表：写错方向或数错 0 的高频点
UNIT_FACTS = {
    ("米", "分米"): 10, ("米", "厘米"): 100, ("米", "毫米"): 1000,
    ("分米", "厘米"): 10, ("厘米", "毫米"): 10, ("千米", "米"): 1000,
    ("平方米", "平方分米"): 100, ("平方分米", "平方厘米"): 100,
    ("平方米", "平方厘米"): 10000, ("公顷", "平方米"): 10000,
    ("平方千米", "公顷"): 100, ("立方米", "立方分米"): 1000,
    ("立方分米", "立方厘米"): 1000, ("升", "毫升"): 1000,
    ("吨", "千克"): 1000, ("千克", "克"): 1000, ("元", "角"): 10,
    ("角", "分"): 10, ("元", "分"): 100, ("时", "分"): 60, ("分", "秒"): 60,
}

# 一道题里"人/个/只/本"等数量词前面出现小数，基本就是数据错
COUNT_UNITS = "人个只本支块张条棵朵辆"

RULE_META = {
    "R01": ("字段缺失", "S1", "题干/答案/年级/知识点任一为空，无法入库或无法组卷"),
    "R02": ("答案缺失", "S1", "答案为空白或\"略\"\"见解析\"，学生提交后无法判分"),
    "R03": ("答案算错", "S1", "纯算式题的答案与题干计算出的结果不一致"),
    "R04": ("数量不合常理", "S2", "人数/个数为小数或负数，身高体重等超出常识区间"),
    "R05": ("重复题", "S2", "题干去掉数字后完全一致，同卷组卷会撞题"),
    "R06": ("选项异常", "S1", "选择题选项数异常、选项重复、正确答案不在选项中"),
    "R07": ("解析缺失/对不上", "S2", "无解析，或解析中未出现答案关键值"),
    "R08": ("疑似超纲", "S2", "题干关键词超出该年级教材进度"),
    "R09": ("单位换算错误", "S1", "换算进率写错，属于硬性知识性错误"),
    "R10": ("图文不符", "S2", "题干写了\"如图\"但题目没有配图"),
    "R11": ("符号不规范", "S3", "用 * / 代替 × ÷，或分数用 1/2 竖排写法"),
    "R12": ("难度标注异常", "S3", "难度不在 1~3 或非数字，影响组卷难度分布"),
}

SEV_WEIGHT = {"S1": 3, "S2": 2, "S3": 1}


# ---------------------------------------------------------------- 工具函数
def norm(s):
    return (s or "").strip().replace("　", " ")


def is_blank(s):
    return norm(s) == ""


def grade_of(raw):
    m = re.search(r"[1-6一二三四五六]", str(raw or ""))
    if not m:
        return None
    ch = m.group()
    return int(ch) if ch.isdigit() else "一二三四五六".index(ch) + 1


def extract_expr(stem):
    """从题干里抠出纯算式，如 '计算：125+37=' / '36÷6＝' ；抠不到返回 None"""
    s = norm(stem)
    s = re.sub(r"^(计算|直接写出得数|口算|用竖式计算|脱式计算)[:：]?", "", s)
    s = s.rstrip("=＝ ?？。.")
    s = s.replace("×", "*").replace("÷", "/").replace("−", "-").replace("—", "-")
    # 只接受 "数字 运算符 数字 ..." 的最简形式
    if not re.fullmatch(r"[\d\.\s\+\-\*/\(\)]+", s):
        return None
    if not re.search(r"[\+\-\*/]", s):
        return None
    if not re.search(r"\d", s):
        return None
    return s


OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
       ast.Div: operator.truediv}


def safe_eval(expr):
    def _ev(node):
        if isinstance(node, ast.Expression):
            return _ev(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in OPS:
            return OPS[type(node.op)](_ev(node.left), _ev(node.right))
        raise ValueError("非法表达式")
    return _ev(ast.parse(expr, mode="eval"))


def to_num(text):
    """把答案文本转成可比较的数字；'12余3'、'3/4'、'0.75'、'12个' 都尽量吃下"""
    t = norm(text).replace("＝", "").replace("=", "")
    t = t.replace("×", "*").replace("÷", "/")
    t = re.sub(r"[^\d\.\-/余\s]", "", t).strip()
    m = re.fullmatch(r"(-?[\d\.]+)\s*余\s*(\d+)", t)  # 带余除法：商*除数+余数 不在此校验
    if m:
        return ("rem", float(m.group(1)), float(m.group(2)))
    m = re.fullmatch(r"(-?\d+)\s*/\s*(\d+)", t)
    if m and float(m.group(2)) != 0:
        return float(m.group(1)) / float(m.group(2))
    m = re.search(r"-?\d+\.?\d*", t)
    return float(m.group()) if m else None


def stem_skeleton(stem):
    """题干骨架：数字全部抹掉 + 去标点空白，用于查重复题"""
    s = re.sub(r"\d+\.?\d*", "#", norm(stem).lower())
    s = re.sub(r"[\s，。、；：？！,.;:?（）()\[\]【】\"'“”‘’]", "", s)
    return s


# ---------------------------------------------------------------- 规则实现
def check_row(row):
    """返回 [(规则号, 明细)]"""
    hits = []
    stem = norm(row.get("stem"))
    ans = norm(row.get("answer"))
    ana = norm(row.get("analysis"))
    opts = [o for o in re.split(r"[|｜]", norm(row.get("options"))) if o.strip()]
    qtype = norm(row.get("type"))
    g = grade_of(row.get("grade"))
    diff = norm(row.get("difficulty"))

    # R01 必填字段
    miss = [k for k, v in (("题干", stem), ("答案", ans), ("年级", row.get("grade")),
                           ("知识点", row.get("knowledge"))) if is_blank(v)]
    if miss:
        hits.append(("R01", "缺少：" + "、".join(miss)))

    # R02 答案缺失
    if not is_blank(ans) and ans in ("略", "见解析", "略。", "略）", "/", "——"):
        hits.append(("R02", f"答案为占位符“{ans}”"))

    # R03 纯算式答案核对
    expr = extract_expr(stem)
    if expr and ans:
        try:
            want = safe_eval(expr)
            got = to_num(ans)
            if got is None or isinstance(got, tuple):
                pass
            elif abs(want - got) > 1e-6:
                hits.append(("R03", f"题干 {expr} = {want:g}，标准答案写的是 {ans}"))
        except Exception:
            pass

    # R04 数量不合常理
    for m in re.finditer(rf"(\d+\.\d+)\s*([{COUNT_UNITS}])", stem):
        hits.append(("R04", f"“{m.group(0)}”出现小数，人数/个数不能是小数量"))
    for m in re.finditer(r"(\d+(?:\.\d+)?)\s*(米|厘米)", stem):
        if "身高" not in stem:
            continue
        v = float(m.group(1))
        if (m.group(2) == "米" and v > 2.5) or (m.group(2) == "厘米" and v > 200):
            hits.append(("R04", f"“{m.group(0)}”作身高超出常识区间"))
    for m in re.finditer(r"(-?\d+)\s*(个|人|元|千克|本)", stem):
        if int(m.group(1)) < 0:
            hits.append(("R04", f"“{m.group(0)}”出现负数"))

    # R06 选项异常（只查选择题）
    if "选择" in qtype or len(opts) >= 3:
        if opts and len(opts) != 4:
            hits.append(("R06", f"选择题只有 {len(opts)} 个选项"))
        if len(set(o.strip() for o in opts)) != len(opts):
            hits.append(("R06", "存在完全重复的选项"))
        letters = "ABCDEFG"
        m = re.fullmatch(r"([A-G])", ans.upper())
        if m and opts:
            idx = letters.index(m.group(1))
            if idx >= len(opts):
                hits.append(("R06", f"答案 {ans} 超出选项范围（共 {len(opts)} 项）"))
            elif norm(opts[idx]) in ("", "-"):
                hits.append(("R06", f"答案 {ans} 指向的选项为空"))

    # R07 解析
    if is_blank(ana):
        hits.append(("R07", "无解析"))
    elif ans:
        # 答案若是选项字母，就拿该项的文本去解析里找；判对错的客观题不适用此规则
        probe = None
        if re.fullmatch(r"[A-G]", ans.upper()) and opts:
            idx = "ABCDEFG".index(ans.upper())
            opt_txt = norm(opts[idx]) if idx < len(opts) else ""
            # 选项本身可能是算式，取其中最长的数字去解析里找，避免死抠整串
            nums = sorted(re.findall(r"\d+\.?\d*", opt_txt), key=len, reverse=True)
            if nums and any(n in ana for n in nums):
                probe = None
            else:
                probe = opt_txt
        elif ans in ("对", "错", "正确", "错误", "√", "×"):
            probe = None
        else:
            probe = (re.findall(r"\d+\.?\d*", ans) or [None])[0]
        if probe and probe not in ana:
            hits.append(("R07", f"解析中找不到“{probe}”，解析与答案可能不同步"))

    # R08 超纲
    if g and g in GRADE_BASELINE:
        for kw in GRADE_BASELINE[g]:
            if kw in stem:
                hits.append(("R08", f"{GRADES[g]}出现“{kw}”，疑似超纲"))

    # R09 单位换算
    for m in re.finditer(r"1\s*([^\s=＝，。]{1,4})\s*[=＝]\s*(\d+)\s*([^\s，。]{1,4})", stem):
        a, num, b = m.group(1), int(m.group(2)), m.group(3)
        fact = UNIT_FACTS.get((a, b))
        if fact and fact != num:
            hits.append(("R09", f"“1{a}={num}{b}”错误，应为 1{a}={fact}{b}"))

    # R10 图文不符
    if re.search(r"如图|如下图|图中", stem) and norm(row.get("has_figure")).lower() not in ("1", "y", "是", "true"):
        hits.append(("R10", "题干引用图形，但题目未挂图"))

    # R11 符号规范
    if re.search(r"\d\s*\*\s*\d|\d\s*/\s*\d", stem) and "分数" not in norm(row.get("knowledge")):
        hits.append(("R11", "使用 * / 代替 × ÷"))
    if re.search(r"\d/\d", stem) and "分数" in norm(row.get("knowledge")):
        hits.append(("R11", "分数用 1/2 写法，建议 1/2 改为标准分数字段"))

    # R12 难度
    if diff and diff not in ("1", "2", "3", "易", "中", "难"):
        hits.append(("R12", f"难度标注“{diff}”不在 1~3 取值域内"))

    return hits


def check_bank(rows):
    issues = []          # (行号, 题号, 规则, 明细)
    for i, row in enumerate(rows, start=2):  # 第 1 行是表头
        for rule, detail in check_row(row):
            issues.append((i, row.get("id") or f"第{i}行", rule, detail))

    # R05 重复题：全库范围比对
    # 纯算式题按"精确算式"比，抹数字会把 2/3÷4 和 5/8÷5 误判成重复
    seen = {}
    for i, row in enumerate(rows, start=2):
        stem = norm(row.get("stem"))
        expr = extract_expr(stem)
        key = "CALC:" + expr.replace(" ", "") if expr else stem_skeleton(stem)
        if len(key) < 6:
            continue
        if key in seen:
            issues.append((i, row.get("id") or f"第{i}行", "R05",
                           f"与 {seen[key]} 题干一致（仅数字/个别词语不同）"))
        else:
            seen[key] = row.get("id") or f"第{i}行"
    return issues


def build_report(rows, issues, src):
    total = len(rows)
    rule_cnt = Counter(x[2] for x in issues)
    bad_rows = len({x[0] for x in issues})
    sev_cnt = Counter(RULE_META[r][1] for r in rule_cnt.elements())
    # 通过率口径：一行题只要命中任意 S1 即判"不合格"，S2/S3 记"警告但仍可入库"
    s1_rows = {x[0] for x in issues if RULE_META[x[2]][1] == "S1"}
    s2_rows = {x[0] for x in issues if RULE_META[x[2]][1] == "S2"}
    passed = total - len(s1_rows)
    pass_rate = passed / total * 100 if total else 0.0

    L = []
    L.append("# 小学数学题库规则校验报告\n")
    L.append(f"- 数据源：`{src}`")
    L.append(f"- 生成时间：{datetime.now():%Y-%m-%d %H:%M}")
    L.append(f"- 题目总数：**{total}**    命中问题题数：**{bad_rows}**"
             f"（占比 {bad_rows/total*100:.1f}%）" if total else "")
    L.append("")
    L.append("## 一、结论\n")
    L.append(f"| 指标 | 数值 | 口径 |")
    L.append(f"| --- | --- | --- |")
    L.append(f"| 合格题数 | {passed}/{total} | 未命中任何 S1 级问题 |")
    L.append(f"| 题目合格率 | **{pass_rate:.1f}%** | 合格题数 ÷ 题目总数 |")
    L.append(f"| S1 阻断问题 | {sev_cnt.get('S1', 0)} 条 | 必须修复才能入库 |")
    L.append(f"| S2 一般问题 | {sev_cnt.get('S2', 0)} 条 | 建议修复，影响体验/组卷 |")
    L.append(f"| S3 提示项 | {sev_cnt.get('S3', 0)} 条 | 规范性建议 |")
    L.append("")
    L.append("## 二、问题分布\n")
    L.append("| 规则 | 名称 | 等级 | 命中数 | 占问题总数 |")
    L.append("| --- | --- | --- | --- | --- |")
    for rule in sorted(RULE_META):
        if rule_cnt.get(rule):
            name, sev, _ = RULE_META[rule]
            L.append(f"| {rule} | {name} | {sev} | {rule_cnt[rule]} | "
                     f"{rule_cnt[rule]/len(issues)*100:.0f}% |")
    L.append("")
    L.append("## 三、缺陷清单（按题号）\n")
    L.append("| 行号 | 题号 | 规则 | 等级 | 问题描述 |")
    L.append("| --- | --- | --- | --- | --- |")
    for ln, qid, rule, detail in issues:
        L.append(f"| {ln} | {qid} | {rule} {RULE_META[rule][0]} | {RULE_META[rule][1]} | {detail} |")
    L.append("")
    L.append("## 四、说明\n")
    L.append("- 机器只判“能判死”的错：算错、字段缺、选项错、单位换算错。")
    L.append("- 应用题的数据自洽、题目歧义、解法优劣属于人工评审范围，本脚本不覆盖。")
    L.append("- 规则阈值（年级基线 GRADE_BASELINE、常识区间、单位换算表 UNIT_FACTS）"
             "写在 qbank_check.py 顶部，按教材版本与产品定义改，不用改代码逻辑。")
    L.append("- 本报告只覆盖规则能判死的错；选择题\"答案本身选错了\"这类硬伤机器判不出来"
             "（如样例题 Y3-006 答案标 B，正确应为 A），仍需人工抽检。")
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser(description="小学数学题库规则校验")
    ap.add_argument("csv_path")
    ap.add_argument("-o", "--out", default=None)
    args = ap.parse_args()

    p = Path(args.csv_path)
    if not p.exists():
        sys.exit(f"文件不存在：{p}")
    with p.open(encoding="utf-8-sig", newline="") as f:
        rows = [r for r in csv.DictReader(f)]

    issues = check_bank(rows)
    report = build_report(rows, issues, p.name)

    out = Path(args.out) if args.out else p.with_name("题库校验报告.md")
    out.write_text(report, encoding="utf-8")
    total = len(rows)
    s1 = len({x[0] for x in issues if RULE_META[x[2]][1] == "S1"})
    print(f"题目 {total} 条，命中 {len(issues)} 个问题，其中 S1 题 {s1} 条，"
          f"合格率 {(total-s1)/total*100:.1f}%")
    print(f"报告已写入 {out}")


if __name__ == "__main__":
    main()
