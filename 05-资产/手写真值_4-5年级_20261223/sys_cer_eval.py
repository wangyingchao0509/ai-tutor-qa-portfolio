#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""数径系统识别结果 × 158 张手写真值：CER 与分层诊断（2026-12-23）

输入：
  truth/imgNNN.txt                 AI 辅助初稿真值
  sys_results_20261223.json        系统 /api/attachments/upload 返回的 extractedText
输出：
  sys_cer_20261223.csv             逐张明细
  sys_cer_summary_20261223.md      汇总
口径：
  raw  = 仅去空白
  norm = 去页眉/整行括号备注；去 HTML 标签；[图：x]→x、[图]→空；
         LaTeX 归一（\frac{a}{b}→a/b、a\frac{b}{c}→a又b/c、\sqrt{x}→√x、
         \times/div/circ/angle/le/ge/neq/approx/pi 等符号化、去 $ 与其余 \命令）；
         NFKC；去空白；保留汉字/字母/数字与 +-×÷=.%∠°π≤≥≈:/^()[]√≠
  bag  = 在 norm 基础上排序后再算编辑距离
分层：复用 layer_cer_20261223.py 的行级 P/H 标注与精确 Levenshtein 归因。
"""
import csv
import json
import os
import re
import unicodedata
from collections import Counter

import importlib.util

spec = importlib.util.spec_from_file_location("layer", os.path.join(os.path.dirname(__file__), "layer_cer_20261223.py"))
layer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(layer)

KEEP = set("+-×÷=.%∠°π≤≥≈:/^()[]√≠")


def latex_norm(s):
    for _ in range(5):
        s2 = re.sub(r"(\d+)\s*\\[dt]?frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}", r"\1又\2/\3", s)
        s2 = re.sub(r"\\[dt]?frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}", r"\1/\2", s2)
        if s2 == s:
            break
        s = s2
    s = re.sub(r"\\sqrt\s*\{([^{}]*)\}", r"√\1", s)
    s = re.sub(r"\\(text|mathrm|mathit|mathbf|mathbb|boxed)\s*\{([^{}]*)\}", r"\2", s)
    for a, b in [("\\left", ""), ("\\right", ""), ("\\,", ""), ("\\;", ""), ("\\!", ""),
                 ("\\ ", ""), ("\\quad", ""), ("\\qquad", ""),
                 ("\\leq", "≤"), ("\\le", "≤"), ("\\geq", "≥"), ("\\ge", "≥"),
                 ("\\neq", "≠"), ("\\approx", "≈"), ("\\times", "×"), ("\\div", "÷"),
                 ("\\cdot", "·"), ("\\circ", "°"), ("\\angle", "∠"), ("\\pi", "π")]:
        s = s.replace(a, b)
    return re.sub(r"\\[a-zA-Z]+", "", s).replace("$", "").replace("\\", "")


def norm_text(s, mode="norm"):
    if mode == "raw":
        return re.sub(r"\s+", "", s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"\[图[:：]\s*([^\]]*)\]", r"\1", s)
    s = re.sub(r"\[图\]", "", s)
    s = latex_norm(s)
    s = unicodedata.normalize("NFKC", s)
    s = re.sub(r"\s+", "", s)
    return "".join(ch for ch in s if ch.isalnum() or ("\u4e00" <= ch <= "\u9fff") or ch in KEEP)


def truth_clean(txt):
    return "\n".join(
        l for l in txt.splitlines()
        if l.strip()
        and not (l.strip().startswith("（") and l.strip().endswith("）"))
        and not re.fullmatch(r"(四|五)年级\s*[上下]册", l.strip())
        and not re.fullmatch(r"第\d+页", l.strip()))


def lev(a, b):
    if a == b:
        return 0
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb))
        prev = cur
    return prev[-1]


def main():
    res = json.load(open("sys_results_20261223.json", encoding="utf-8"))
    hyp_by_n = {int(re.search(r"\d+", r["图"]).group()): r for r in res}
    rows = []
    S = {m: [0, 0] for m in ("raw", "norm", "bag")}
    LP = LH = DP = DH = 0
    tot_r = tot_h = 0
    ov = {"P": 0, "H": 0, "all": 0}
    for i in range(1, 159):
        rec = hyp_by_n[i]
        hyp = rec.get("文本", "")
        txt = open(f"truth/img{i:03d}.txt", encoding="utf-8").read()
        ref_txt = truth_clean(txt)
        vals = {}
        for mode in ("raw", "norm", "bag"):
            r, h = norm_text(ref_txt, mode), norm_text(hyp, mode)
            if mode == "bag":
                r, h = "".join(sorted(r)), "".join(sorted(h))
            d = lev(r, h)
            vals[mode] = (len(r), d)
            S[mode][0] += d
            S[mode][1] += len(r)
        rn, hn = norm_text(ref_txt), norm_text(hyp)
        cr, chh = Counter(rn), Counter(hn)
        ov["all"] += sum(min(v, chh.get(k, 0)) for k, v in cr.items())
        tot_r += len(rn); tot_h += len(hn)
        ref = []
        pc, hc = Counter(), Counter()
        for line in txt.splitlines():
            for lab, seg in layer.segments(line):
                if lab in ("P", "H"):
                    for chx in layer.norm_chars(seg):
                        ref.append((chx, lab))
                        (pc if lab == "P" else hc)[chx] += 1
        for lab, cnt in (("P", pc), ("H", hc)):
            ov[lab] += sum(min(v, chh.get(k, 0)) for k, v in cnt.items())
        pre = re.sub(r"<[^>]+>", " ", hyp)
        pre = re.sub(r"\[图[:：]\s*([^\]]*)\]", r"\1", pre).replace("[图]", "")
        hy = layer.norm_chars(unicodedata.normalize("NFKC", latex_norm(pre)))
        charge, _ = layer.align_charge(ref, hy)
        p = charge.get("P", [0, 0, 0]); h = charge.get("H", [0, 0, 0])
        lenP = sum(1 for _, l in ref if l == "P"); lenH = sum(1 for _, l in ref if l == "H")
        LP += lenP; LH += lenH; DP += sum(p); DH += sum(h)
        rows.append({
            "序号": i, "HTTP": rec.get("HTTP", ""), "系统耗时ms": rec.get("耗时ms", ""),
            "引擎": rec.get("engine", ""),
            "真值字数_norm": len(rn), "系统文本_norm": len(hn),
            "膨胀比": round(len(hn) / len(rn), 2) if rn else "",
            "编辑距离_raw": vals["raw"][1], "CER_raw": round(vals["raw"][1] / vals["raw"][0], 4) if vals["raw"][0] else "",
            "编辑距离_norm": vals["norm"][1], "CER_norm": round(vals["norm"][1] / vals["norm"][0], 4) if vals["norm"][0] else "",
            "编辑距离_bag": vals["bag"][1], "CER_bag": round(vals["bag"][1] / vals["bag"][0], 4) if vals["bag"][0] else "",
            "字数_P": lenP, "字数_H": lenH,
            "CER_P": round(sum(p) / lenP, 4) if lenP else "",
            "CER_H": round(sum(h) / lenH, 4) if lenH else "",
        })

    with open("sys_cer_20261223.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader(); w.writerows(rows)

    L = []
    for m in ("raw", "norm", "bag"):
        d, n = S[m]
        L.append(f"micro CER_{m:<4} = {d}/{n} = {d / n:.4f}")
    for m in ("norm", "bag"):
        k = f"CER_{m}"
        L.append(f"macro {k:<8} = {sum(float(r[k]) for r in rows) / len(rows):.4f}")
    L.append(f"分层 micro: P CER={DP / LP:.4f}（{LP} 字）  H CER={DH / LH:.4f}（{LH} 字）")
    L.append(f"字符不计顺序：整体召回={ov['all'] / tot_r:.4f} 精度={ov['all'] / tot_h:.4f}；"
             f"P 召回={ov['P'] / LP:.4f}；H 召回={ov['H'] / LH:.4f}")
    L.append(f"系统文本总字数(norm)={tot_h} 真值总字数={tot_r} 膨胀={tot_h / tot_r:.2f} 倍")
    cers = sorted(float(r["CER_norm"]) for r in rows)
    L.append(f"CER_norm ≤ 8%：{sum(1 for r in rows if float(r['CER_norm']) <= 0.08)} / {len(rows)}；"
             f"中位数 {cers[len(cers)//2]:.4f}")
    over = [(r["序号"], r["膨胀比"]) for r in rows if float(r["膨胀比"]) >= 2]
    L.append("膨胀比≥2（疑似复读/幻觉）：" + ", ".join(f"img{int(a):03d}(×{b})" for a, b in over))
    print("\n".join(L))
    open("sys_cer_summary_20261223.md", "w", encoding="utf-8").write("\n".join(L) + "\n")


if __name__ == "__main__":
    main()
