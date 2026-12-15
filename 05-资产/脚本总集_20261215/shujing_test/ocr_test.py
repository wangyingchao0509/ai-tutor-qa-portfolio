#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""习题图片 AI 识别测试

素材：<项目根>/习题图片/*.pdf
流程：PDF 抽内嵌原图 → 上传 /api/attachments/upload → 取识别结果 → 结构化评估

评估口径（重要）：
本批 PDF 均为扫描图，无文字层，因此**无法计算字符错误率 CER**。
改用四个可自动化、可复核的指标：
  1) 版面结构：[图：...] 误判块数、标题/题号是否分层
  2) 题目完整性：题号序列是否连续、题干是否被截断
  3) 数学自洽：抽出的 "算式=结果" 逐条复算，错的比例即识别或排版错误
  4) 异常字符：非法字符、乱码、单位缺失

用法：
    python ocr_test.py --pages 12
"""

import argparse
import json
import os
import re
import statistics
import time
from pathlib import Path

import requests
from pypdf import PdfReader

BASE = os.getenv("SHUJING_BASE_URL", "http://demo.example.com")
TOKEN_FILE = "/tmp/tok_01.txt"
def _default_img_dir() -> Path:
    """向上查找仓库内的 习题图片/ 目录（v1.0版本/习题图片 或 习题图片）。"""
    here = Path(__file__).resolve()
    for base in here.parents:
        for cand in (base / "v1.0版本" / "习题图片", base / "习题图片"):
            if cand.exists():
                return cand
    return here.parents[1] / "习题图片"


SRC = Path(os.getenv("SHUJING_IMAGE_DIR") or _default_img_dir())
TMP = Path("/tmp/qimg")

# (文件, 取页, 说明)
SAMPLES = [
    ("二年级下册数学每日一练（口算+思维应用题20套）20页-高清无水印完整版本.pdf", 1, "口算页·横排多列"),
    ("二年级下册数学每日一练（口算+思维应用题20套）20页-高清无水印完整版本.pdf", 10, "混合页"),
    ("【二下数学】易错应用题每日一练-高清无水印完整版本.pdf", 1, "应用题·文字为主"),
    ("【二下数学】易错应用题每日一练-高清无水印完整版本.pdf", 8, "应用题·文字为主"),
    ("二下数学期末复习混合运算七大类型应用题（含答案30页）(1).pdf", 1, "含标题页"),
    ("二下数学期末复习混合运算七大类型应用题（含答案30页）(1).pdf", 15, "含答案页"),
    ("三年级数学人教版上册25秋《教材帮》练习帮(1).pdf", 1, "三年级·字更密"),
    ("三年级数学人教版上册25秋《教材帮》练习帮(1).pdf", 25, "三年级·字更密"),
    ("加法模型和乘法模型巩固排查卷(1).pdf", 1, "单页试卷"),
    ("扫描全能王 2026-11-17 13.41.pdf", 1, "手机拍照件"),
    ("扫描全能王 2026-11-17 13.41.pdf", 3, "手机拍照件"),
]

OPS = {"+": lambda a, b: a + b, "-": lambda a, b: a - b,
       "×": lambda a, b: a * b, "÷": lambda a, b: a / b if b else None}


def extract(page_file, page_no, tag):
    TMP.mkdir(exist_ok=True)
    r = PdfReader(str(SRC / page_file))
    if page_no > len(r.pages):
        return None
    page = r.pages[page_no - 1]
    if not page.images:
        return None
    # 关键：多图页里第一张常是 logo / 水印 / 页码，取像素面积最大的那张才是正文扫描图
    best = max(page.images, key=lambda im: (im.image.size[0] * im.image.size[1]))
    out = TMP / f"{tag}_p{page_no}.jpeg"
    out.write_bytes(best.data)
    return out


def upload(path, token):
    t0 = time.perf_counter()
    with open(path, "rb") as fh:
        r = requests.post(
            f"{BASE}/api/attachments/upload",
            headers={"Authorization": f"Bearer {token}"},
            files={"file": (path.name, fh, "image/jpeg")},
            timeout=300,
        )
    dt = (time.perf_counter() - t0) * 1000
    return r.status_code, (r.json() if r.headers.get("content-type", "").startswith("application/json") else {}), dt


def check_format(text):
    """客观、可复核的格式指标。

    原计划的"算式复算"在本批素材上失效：口算题是横排多题、题间无分隔，
    OCR 输出成 "42÷7×6= 2×3×4=" 这种连写，正则会把 "7×6= 2" 读成一道题。
    因此改用三个不会误判的指标。
    """
    latex = len(re.findall(r"\\times|\\div|\\frac", text))          # LaTeX 化输出
    times = text.count("×") + text.count("÷")                             # 正常数学符号
    # 单行内出现 >=3 个等号 → 多题粘连，下游无法按题切分
    glued = sum(1 for line in text.splitlines() if line.count("=") >= 3)
    # 多步算式（一段内 >=2 个运算符）数量，作为题目密度参考
    steps = len(re.findall(r"\d+\s*(?:[+\-×÷]\s*\d+\s*){2,}", text))
    return {"latex": latex, "符号": times, "粘连行": glued, "多步算式": steps}


def check_numbers(text):
    """题号连续性：抽行首 '1.' '2.' '3.' 序列"""
    nums = [int(x) for x in re.findall(r"(?m)^\s*(\d{1,2})[.、]", text)]
    if len(nums) < 3:
        return None
    uniq = []
    for n in nums:
        if not uniq or n != uniq[-1]:
            uniq.append(n)
    expect = list(range(1, len(uniq) + 1))
    return {"found": uniq[:15], "连续": uniq[:len(expect)] == expect}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pages", type=int, default=len(SAMPLES))
    ap.add_argument("--save", default=str(Path(__file__).parent / "ocr_results.json"))
    args = ap.parse_args()

    token = Path(TOKEN_FILE).read_text().strip()
    results = []
    for i, (f, pg, tag) in enumerate(SAMPLES[: args.pages], 1):
        short = re.sub(r"[^\u4e00-\u9fa5A-Za-z0-9]", "", Path(f).stem)[:10]
        img = extract(f, pg, f"{i:02d}_{short}")
        if not img:
            print(f"[{i}] {f} p{pg} 页不存在，跳过")
            continue
        code, body, dt = upload(img, token)
        text = body.get("extractedText", "") if code == 200 else ""
        meta = body.get("meta", {}) if code == 200 else {}
        layout = meta.get("layout", {})
        fig_blocks = len(re.findall(r"\[图[：:]", text))
        fmt = check_format(text)
        seq = check_numbers(text)
        weird = len(re.findall(r"[\ufffd\u0000-\u0008]", text))
        results.append({
            "序号": i, "文件": Path(f).stem[:28], "页": pg, "场景": tag,
            "HTTP": code, "耗时ms": round(dt), "引擎": meta.get("engine", ""),
            "文本长度": len(text), "blocks": layout.get("blocks"), "figures": layout.get("figures"),
            "图块误判": fig_blocks, "LaTeX化": fmt["latex"], "数学符号": fmt["符号"],
            "粘连行": fmt["粘连行"], "多步算式": fmt["多步算式"],
            "题号连续性": seq, "异常字符": weird,
            "warning": meta.get("warning", ""),
            "文本": text,
        })
        print(f"[{i}] {tag:<14} {dt:>6.0f}ms | 文本{len(text):>4}字 | 图块{fig_blocks}"
              f" | LaTeX{fmt['latex']}/符号{fmt['符号']} | 粘连行{fmt['粘连行']}"
              f" | 题号{'✓' if seq and seq['连续'] else ('-' if not seq else '✗')}")

    ok = [r for r in results if r["HTTP"] == 200]
    if ok:
        lat = [r["耗时ms"] for r in ok]
        valid = [r for r in ok if r["文本长度"] >= 100]
        print("\n================ 汇总 ================")
        print(f"样本 {len(results)} 页 | 有效识别 {len(valid)} 页（文本≥100字）| 耗时 P50 {statistics.median(lat):.0f}ms / MAX {max(lat)}ms")
        print(f"图块误判 {sum(r['图块误判'] for r in ok)} 处 | LaTeX 化输出 {sum(r['LaTeX化'] for r in ok)} 处 / 正常符号 {sum(r['数学符号'] for r in ok)} 个")
        print(f"粘连行（单行≥3 个等号）{sum(r['粘连行'] for r in ok)} 行 | 涉及 {sum(1 for r in ok if r['粘连行'])} 页")
        print(f"平均文本长度 {statistics.mean([r['文本长度'] for r in ok]):.0f} 字")

    Path(args.save).write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n明细已存 {args.save}")


if __name__ == "__main__":
    main()
