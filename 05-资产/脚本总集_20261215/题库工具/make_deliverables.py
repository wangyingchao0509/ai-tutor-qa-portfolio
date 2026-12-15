#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从测试方案 md 中抽取用例与缺陷表，生成交付用 xlsx。
用法：python make_deliverables.py 数径AI学伴_测试方案.md
"""
import re
import sys
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

HEAD_FILL = PatternFill("solid", fgColor="1F4E79")
HEAD_FONT = Font(color="FFFFFF", bold=True, size=11)
THIN = Side(style="thin", color="BFBFBF")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
PRI_FILL = {"P0": PatternFill("solid", fgColor="FCE4E4"),
            "P1": PatternFill("solid", fgColor="FFF2CC"),
            "P2": PatternFill("solid", fgColor="E2EFDA")}
SEV_FILL = {"S1": PatternFill("solid", fgColor="F7C1C1"),
            "S2": PatternFill("solid", fgColor="FAC775"),
            "S3": PatternFill("solid", fgColor="FFF2CC"),
            "S4": PatternFill("solid", fgColor="E2EFDA")}


def clean(t):
    return re.sub(r"[`*]", "", t).strip()


def cells(line):
    return [clean(c) for c in line.strip().strip("|").split("|")]


def style(ws, widths, freeze="A2"):
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    for c in range(1, len(widths) + 1):
        h = ws.cell(row=1, column=c)
        h.fill, h.font = HEAD_FILL, HEAD_FONT
        h.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        h.border = BORDER
    ws.row_dimensions[1].height = 26
    ws.freeze_panes = freeze
    for r in range(2, ws.max_row + 1):
        for c in range(1, len(widths) + 1):
            cl = ws.cell(row=r, column=c)
            cl.border = BORDER
            cl.alignment = Alignment(vertical="top", wrap_text=True)


def main():
    md = Path(sys.argv[1] if len(sys.argv) > 1 else "数径AI学伴_测试方案.md")
    text = md.read_text(encoding="utf-8").splitlines()

    cases, defects, pending = [], [], []
    module = ""
    in_pending = False
    for line in text:
        if line.startswith("### "):
            module = re.sub(r"^###\s*", "", line).strip()
            module = re.sub(r"（[A-Z]\s*组.*?）", "", module)
            module = re.sub(r"^\d+(\.\d+)*\s*", "", module)
            module = re.sub(r"[（(].*", "", module).strip()
            in_pending = "需要账号" in line
            continue
        if line.startswith("## "):
            in_pending = "需要账号" in line
            if line.startswith("## 附录 C"):
                in_pending = True
        if not line.startswith("|"):
            continue
        row = cells(line)
        if not row or row[0] in ("编号", "ID") or set(row[0]) <= set("-: "):
            continue
        if re.fullmatch(r"D-\d+", row[0]) and re.match(r"\**S\d", row[-1]):
            # 缺陷表：ID|位置|问题|证据|等级（先判，避免被 [A-H] 规则吃掉）
            if len(row) >= 5:
                defects.append([row[0], row[1], row[2], row[3], row[4]])
        elif re.fullmatch(r"[A-H]-\d+", row[0]):
            if len(row) >= 4:
                cases.append([row[0], module, row[1], row[2], row[3]])
        elif re.fullmatch(r"S-\d+", row[0]):
            if len(row) >= 4:
                cases.append([row[0], module, row[1], row[2], row[3]])
        elif in_pending and re.match(r"^\d+\.", row[0]):
            pending.append([row[0].rstrip("."), row[1]])

    # 附录 C 是编号列表，单独抓
    pending = []
    grab = False
    for line in text:
        if line.startswith("## 附录 C"):
            grab = True
            continue
        if grab and re.match(r"^\d+\.\s", line.strip()):
            pending.append([line.strip().split(".")[0], re.sub(r"^\d+\.\s*", "", line.strip())])

    wb = Workbook()
    ws = wb.active
    ws.title = "测试用例"
    ws.append(["用例编号", "所属模块", "测试点", "预期结果", "优先级"])
    for c in cases:
        ws.append(c)
    style(ws, [11, 22, 46, 52, 8])
    for r in range(2, ws.max_row + 1):
        p = ws.cell(row=r, column=5).value
        ws.cell(row=r, column=5).fill = PRI_FILL.get(p, PatternFill())
        ws.cell(row=r, column=5).alignment = Alignment(horizontal="center", vertical="center")
        ws.cell(row=r, column=1).alignment = Alignment(horizontal="center", vertical="center")
    ws.auto_filter.ref = f"A1:E{ws.max_row}"

    ws2 = wb.create_sheet("初始缺陷")
    ws2.append(["缺陷ID", "位置", "问题描述", "证据", "等级"])
    for d in defects:
        ws2.append(d)
    style(ws2, [8, 24, 50, 44, 8])
    for r in range(2, ws2.max_row + 1):
        v = (ws2.cell(row=r, column=5).value or "").strip()
        ws2.cell(row=r, column=5).fill = SEV_FILL.get(v[:2], PatternFill())
        ws2.cell(row=r, column=5).alignment = Alignment(horizontal="center", vertical="center")

    ws3 = wb.create_sheet("待确认项")
    ws3.append(["序号", "需登录/需业务确认的问题"])
    for p in pending:
        ws3.append(p)
    style(ws3, [8, 90])

    out = "数径AI学伴_用例与缺陷清单.xlsx"
    wb.save(out)
    print(f"{out}: 用例 {len(cases)} 条, 缺陷 {len(defects)} 条, 待确认 {len(pending)} 项")


if __name__ == "__main__":
    main()
