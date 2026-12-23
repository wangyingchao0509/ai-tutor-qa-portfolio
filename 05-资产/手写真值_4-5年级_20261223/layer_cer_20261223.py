#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""真值分层（印刷题干 P / 学生手写作答 H）+ 分层 CER 试算（2026-12-23）

输入：truth/imgNNN.txt（158 张 AI 辅助初稿）
输出：
  layers_20261223.csv      逐行/逐段标签（img,行号,层,文本）
  cer_layer_20261223.csv   逐张分层 CER
口径说明（见 README）：
  - HEAD（年级/页码/单元标题）、NOTE（整行括号备注）不计入任何层；
  - 行级规则 + 题干括号内填空答案切分（启发式，初稿，待人工复核）；
  - 与 OCR（ocr_txt/imageN.txt）做字符级对齐，按参考字符所属层归因：
      替换/删除记到被改真值字符所在层；
      插入记到前一个真值字符所在层（无前字则后一字符，再无为 P）；
  - 插入归因是近似（乱认的字在图上没有对应参考字符），单列 ins 供判断。
"""
import csv
import os
import re
import unicodedata


def norm_chars(text):
    s = (text.replace("^\\circ", "°").replace("\\circ", "°")
             .replace("\\times", "×").replace("\\div", "÷").replace("\\cdot", "·")
             .replace("\\le", "≤").replace("\\ge", "≥").replace("\\angle", "∠")
             .replace("\\%", "%").replace("\\pi", "π"))
    s = re.sub(r"\\[,;!:]|\\quad|\\qquad", "", s)
    s = s.replace("$", "")
    s = re.sub(r"\\[a-zA-Z]+", "", s)
    s = unicodedata.normalize("NFKC", s)
    s = re.sub(r"\s+", "", s)
    keep = set("+-×÷=.%∠°π≤≥≈:/^()[]")
    return [ch for ch in s if ch.isalnum() or ("\u4e00" <= ch <= "\u9fff") or ch in keep]


UNITS = {"元", "角", "分", "米", "千米", "厘米", "分米", "毫米", "克", "千克", "吨", "时", "分", "秒",
         "分钟", "小时", "个", "只", "本", "支", "张", "块", "棵", "人", "排", "件", "盒", "袋",
         "天", "年", "月", "日", "页", "题", "空", "组", "次", "辆", "架", "台", "箱", "瓶", "杯",
         "层", "根", "条", "双", "套", "份"}


def is_answer_in_bracket(c):
    c = c.strip().replace("\u3000", "")
    if not c:
        return False
    if re.fullmatch(r"[A-D]", c):
        return True
    if re.fullmatch(r"\d+\s*[,，]\s*\d+", c):
        return True
    if re.fullmatch(r"[+-]?\d+(\.\d+)?(又\d+/\d+|/\d+)?°?", c):
        return True
    if re.fullmatch(r"\d+/\d+", c):
        return True
    if re.fullmatch(r"[北南东西](偏[北南东西])?\d*°?", c) or re.fullmatch(r"[北南东西]偏[北南东西]\d*°?", c):
        return True
    if re.fullmatch(r"[\u4e00-\u9fff]{1,4}", c) and c not in UNITS:
        return True
    return False


def segments(line):
    """返回 [(层, 原文片段)]；整行先判定 HEAD/NOTE/H/P，再对 P 行拆括号内答案。"""
    s = line.strip()
    if not s:
        return []
    if s.startswith("（") and s.endswith("）"):
        return [("NOTE", s)]
    if re.fullmatch(r"(四|五)年级\s*[上下]册", s) or re.fullmatch(r"第\d+页", s):
        return [("HEAD", s)]
    if re.match(r"^(答[：:]|解[：:]|设x|设[：:])", s):
        return [("H", s)]
    core = re.sub(r"[（(][^（）()]*[）)]\s*$", "", s).strip()
    if "=" in core and not re.search(r"[\u4e00-\u9fff？A-D]", core):
        return [("H", s)]
    if re.match(r"^\d+\|", s):
        return [("H", s)]
    if "短除" in s and "？" not in s:
        return [("H", s)]
    if re.fullmatch(r"\d+[.、]", s):
        return [("P", s)]
    if re.search(r"\d", core) and not re.search(r"[\u4e00-\u9fff？]", core) and not re.match(r"^[A-D][.、]", s):
        return [("H", s)]
    # P 行：切括号内填空答案（行首括注编号、长句说明、单位、空括号不算）
    out = []
    pos = 0
    for m in re.finditer(r"[（(]([^（）()]*)[）)]", s):
        if m.start() == 0 and re.fullmatch(r"\d+", m.group(1).strip()):
            continue
        inner = m.group(1)
        if is_answer_in_bracket(inner) and not re.search(r"[。？！，；]", inner):
            # 仅保留括号内的答案字符为 H，括号本身随前后印刷文字
            start, end = m.span(1)
            if start > pos:
                out.append(("P", s[pos:start]))
            out.append(("H", s[start:end]))
            pos = end
    if pos < len(s):
        out.append(("P", s[pos:]))
    return out or [("P", s)]


def align_charge(ref, hyp):
    """精确 Levenshtein 回溯归因。
    ref: [(ch, layer)]；返回 ({layer: [subst, dele, ins]}, 总距离, 参考字数P, 参考字数H)
    规则：替换/删除记到被改真值字符所在层；插入记到其左侧真值字符所在层
    （行首插入记到右侧首个真值字符层）。
    """
    n, m = len(ref), len(hyp)
    rc = [c for c, _ in ref]
    ptr = [bytearray(m + 1) for _ in range(n + 1)]  # 0 diag, 1 up(del ref), 2 left(ins hyp)
    prev = list(range(m + 1))
    for j in range(1, m + 1):
        ptr[0][j] = 2
    for i in range(1, n + 1):
        cur = [i] + [0] * m
        ptr[i][0] = 1
        a = rc[i - 1]
        pi = ptr[i]
        for j in range(1, m + 1):
            cost = prev[j - 1] + (a != hyp[j - 1])
            d = prev[j] + 1
            l = cur[j - 1] + 1
            if cost <= d and cost <= l:
                cur[j] = cost
                pi[j] = 0
            elif d <= l:
                cur[j] = d
                pi[j] = 1
            else:
                cur[j] = l
                pi[j] = 2
        prev = cur
    dist = prev[m]
    charge = {}
    i, j = n, m
    while i > 0 or j > 0:
        p = 2 if i == 0 else (1 if j == 0 else ptr[i][j])
        if p == 0:
            if rc[i - 1] != hyp[j - 1]:
                L = ref[i - 1][1]
                charge.setdefault(L, [0, 0, 0])[0] += 1
            i -= 1
            j -= 1
        elif p == 1:
            L = ref[i - 1][1]
            charge.setdefault(L, [0, 0, 0])[1] += 1
            i -= 1
        else:
            L = ref[i - 1][1] if i > 0 else (ref[0][1] if ref else "P")
            if L not in ("P", "H"):
                L = "P"
            charge.setdefault(L, [0, 0, 0])[2] += 1
            j -= 1
    return charge, dist


def main():
    rows = []
    layer_rows = []
    for i in range(1, 159):
        txt = open(f"truth/img{i:03d}.txt", encoding="utf-8").read()
        ref = []
        for ln, line in enumerate(txt.splitlines(), 1):
            for lab, seg in segments(line):
                if not seg.strip():
                    continue
                layer_rows.append([i, ln, lab, seg])
                if lab in ("P", "H"):
                    for ch in norm_chars(seg):
                        ref.append((ch, lab))
        hyp = norm_chars(open(f"ocr_txt/image{i}.txt", encoding="utf-8").read())
        charge, dist = align_charge(ref, hyp)
        lenP = sum(1 for _, l in ref if l == "P")
        lenH = sum(1 for _, l in ref if l == "H")
        sP, dP, iP = charge.get("P", [0, 0, 0])
        sH, dH, iH = charge.get("H", [0, 0, 0])
        # 兜底：ref 为空时不让除零
        rows.append({
            "序号": i, "真值字数_P": lenP, "真值字数_H": lenH,
            "替换_P": sP, "删除_P": dP, "插入_P": iP,
            "CER_P": round((sP + dP + iP) / lenP, 4) if lenP else "",
            "替换_H": sH, "删除_H": dH, "插入_H": iH,
            "CER_H": round((sH + dH + iH) / lenH, 4) if lenH else "",
            "总编辑距离": dist,
            "CER_总": round(dist / (lenP + lenH), 4) if (lenP + lenH) else "",
            "OCR字数": len(hyp),
        })

    with open("layers_20261223.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["序号", "行号", "层", "文本"])
        w.writerows(layer_rows)

    with open("cer_layer_20261223.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    def summarise(layer):
        lenk, sk, dk, ik = f"真值字数_{layer}", f"替换_{layer}", f"删除_{layer}", f"插入_{layer}"
        totL = sum(r[lenk] for r in rows)
        totS = sum(r[sk] for r in rows)
        totD = sum(r[dk] for r in rows)
        totI = sum(r[ik] for r in rows)
        cers = [r[f"CER_{layer}"] for r in rows if r[f"CER_{layer}"] != ""]
        print(f"[{layer}] 真值字数={totL} 替换={totS} 删除={totD} 插入={totI}")
        print(f"     micro CER={((totS+totD+totI)/totL if totL else 0):.4f} "
              f"(不含插入 {(totS+totD)/totL if totL else 0:.4f}) "
              f"macro={sum(cers)/len(cers):.4f} 覆盖图数={len(cers)}")

    summarise("P")
    summarise("H")
    from collections import Counter
    c = Counter(r[2] for r in layer_rows)
    print("层行数:", dict(c))
    print("文件：layers_20261223.csv / cer_layer_20261223.csv")


if __name__ == "__main__":
    main()
