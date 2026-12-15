#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""A 档补充测试：训练计划策略 / 分角色话术一致性

项 1：训练计划是否真的"按薄弱点出题"
  判据：plan.topic.id 是否落在该学生画像的 weak/untested 集合里；
        同一学生连续请求是否稳定（不该每次换题）。
项 6：家长与学生对同一份数据的结论文案是否自相矛盾
  限制：教师账号绑的是另一个学生（某学生），无法与 test01 对齐，只能对比 parent vs student。
"""

import json
import os
import statistics
from pathlib import Path

import requests

BASE = os.getenv("SHUJING_BASE_URL", "http://demo.example.com")
TOK = {n: (Path(f"/tmp/tok_{n}.txt").read_text().strip() if Path(f"/tmp/tok_{n}.txt").exists() else "")
       for n in ("01", "02", "03", "04", "05", "06")}
H = lambda t: {"Authorization": f"Bearer {t}"}


def profile(tok):
    d = requests.get(f"{BASE}/api/profile", headers=H(tok), timeout=30).json()
    return d


def plan(tok):
    return requests.get(f"{BASE}/api/training/plan", headers=H(tok), timeout=60).json()


def topic_states(p):
    """画像里的主题掌握状态"""
    out = {}
    for t in p.get("topics") or []:
        out[t.get("id")] = t.get("state")
    return out


def item1():
    print("=" * 78)
    print("项 1：训练计划是否按薄弱点出题")
    print("=" * 78)
    rows = []
    for name in ("01", "02", "06"):
        p = profile(TOK[name])
        states = topic_states(p)
        plans = [plan(TOK[name]) for _ in range(3)]
        topics = [x.get("topic", {}) for x in plans]
        ids = [t.get("id") for t in topics]
        # 计划里的题目主题
        q_topics = set()
        for x in plans[0].get("stages") or []:
            for q in x.get("questions") or []:
                q_topics.add(q.get("topicId"))
        weak = [k for k, v in states.items() if v in ("weak", "review", "check")]
        rows.append({
            "学生": name,
            "画像主题数": len(states),
            "薄弱/待复习数": len(weak),
            "计划主题": ids[0],
            "计划主题名": topics[0].get("name"),
            "3 次请求是否稳定": len(set(ids)) == 1,
            "题目主题": sorted(x for x in q_topics if x),
            "计划主题状态": states.get(ids[0], "不在画像里"),
            "当前掌握度": plans[0].get("currentMastery"),
            "目标掌握度": plans[0].get("targetMastery"),
            "题量": plans[0].get("questionCount"),
        })
    print(f"{'学生':<6}{'主题数':<7}{'薄弱数':<7}{'计划主题':<14}{'状态':<12}{'稳定':<6}{'掌握度':<12}{'题量'}")
    print("-" * 78)
    for r in rows:
        print(f"{r['学生']:<6}{r['画像主题数']:<7}{r['薄弱/待复习数']:<7}{str(r['计划主题']):<14}"
              f"{r['计划主题状态']:<12}{'✓' if r['3 次请求是否稳定'] else '✗':<6}"
              f"{r['当前掌握度']}→{r['目标掌握度']:<6}{r['题量']}")
    print()
    for r in rows:
        print(f"  [{r['学生']}] {r['计划主题名']}  | 题目涉及主题 {r['题目主题']}")
    # 判定
    bad = [r for r in rows if r["计划主题状态"] not in ("weak", "review", "check", "untested")]
    print()
    if bad:
        print(f"⚠️ {len(bad)} 个学生的计划主题不在薄弱/待复习/未测集合里：{[r['学生'] for r in bad]}")
    else:
        print("✅ 三个学生的计划主题都属于薄弱/待复习/未测，符合按薄弱点出题")
    unstable = [r["学生"] for r in rows if not r["3 次请求是否稳定"]]
    print("稳定性：" + ("✅ 同一学生 3 次请求计划主题一致" if not unstable else f"✗ 不稳定：{unstable}"))
    Path("/tmp/a1.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")


def item6():
    print()
    print("=" * 78)
    print("项 6：家长 vs 学生 对同一份数据的结论文案")
    print("=" * 78)
    sp = profile(TOK["01"])   # 学生看自己（测试1）
    pp = profile(TOK["04"])   # 家长看孩子（测试1）
    print(f"学生视角姓名: {sp.get('student', {}).get('name')} | 家长视角姓名: {pp.get('student', {}).get('name')}")

    def pick(d, *keys):
        for k in keys:
            if k in d and d[k]:
                return d[k]
        return None

    s_text = pick(sp, "narrative", "summary", "comment", "message")
    p_text = pick(pp, "narrative", "summary", "comment", "message")
    print("\n[学生视角] 文案字段:", s_text if s_text else "（接口未直接返回话术，需读子字段）")
    print("[家长视角] 文案字段:", p_text if p_text else "（接口未直接返回话术，需读子字段）")

    # 结构对比：哪些顶层字段不同
    s_keys, p_keys = set(sp), set(pp)
    print("\n字段差异：仅学生有", sorted(s_keys - p_keys) or "无", "| 仅家长有", sorted(p_keys - s_keys) or "无")
    for k in ("fiveDimensions", "literacy", "matrix", "risks", "behavior", "errorDistribution"):
        a, b = sp.get(k), pp.get(k)
        same = json.dumps(a, ensure_ascii=False, sort_keys=True) == json.dumps(b, ensure_ascii=False, sort_keys=True)
        print(f"  {k:<20} 学生={'有' if a else '无':<2} 家长={'有' if b else '无':<2} 内容{'一致' if same else '不同'}")
    Path("/tmp/a6_student.json").write_text(json.dumps(sp, ensure_ascii=False, indent=1), encoding="utf-8")
    Path("/tmp/a6_parent.json").write_text(json.dumps(pp, ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n建议：接口没有直接给'话术'，需前端把结构渲染成三套文案。已把两个角色的完整响应落盘供逐字段比对。")


if __name__ == "__main__":
    item1()
    item6()
