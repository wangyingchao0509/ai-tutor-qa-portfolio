#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AI 对话类能力测试：流式 / 多轮上下文 / 边界（超纲+幻觉）

分三个子命令，避免一次跑太久被系统 kill：
    python ai_dialog_test.py stream     # 流式首字节 + 中途取消（约 1~2 分钟）
    python ai_dialog_test.py context    # 5 轮上下文（约 6 分钟）
    python ai_dialog_test.py boundary   # 超纲 2 题 + 幻觉 2 题（约 5 分钟）
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path

import requests

BASE = os.getenv("SHUJING_BASE_URL", "http://demo.example.com")
TOK = (os.getenv("SHUJING_TOKEN") or "").strip() or (
    Path("/tmp/tok_01.txt").read_text().strip() if Path("/tmp/tok_01.txt").exists() else "")
H = {"Authorization": f"Bearer {TOK}", "Content-Type": "application/json"}
OUT = Path(__file__).parent / "ai_dialog_results.json"


def load():
    return json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}


def save(d):
    OUT.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def send(message, session_id=None, timeout=180):
    payload = {"message": message, "scene": "auto"}
    if session_id:
        payload["session_id"] = session_id
    t0 = time.perf_counter()
    r = requests.post(f"{BASE}/api/chat/send", headers=H, json=payload, timeout=timeout)
    return r, (time.perf_counter() - t0)


def reply_text(r):
    d = r.json()
    am = d.get("assistantMessage") or {}
    return d, (am.get("content") or "")


# ------------------------------------------------------------------ stream
def cmd_stream():
    print("=" * 74)
    print("流式输出：首字节时延 / 总量 / 中途取消")
    print("=" * 74)
    payload = {"message": "简单讲讲分数是什么，控制在 100 字以内。", "scene": "auto"}
    t0 = time.perf_counter()
    first_byte = None
    chunks = 0
    payload_bytes = 0
    aborted = False
    try:
        with requests.post(f"{BASE}/api/chat/send/stream", headers=H, json=payload,
                           stream=True, timeout=(15, 240)) as r:
            print(f"  HTTP {r.status_code} | Content-Type: {r.headers.get('content-type')} "
                  f"| Transfer-Encoding: {r.headers.get('transfer-encoding')}")
            for chunk in r.iter_content(chunk_size=512):
                if chunk:
                    if first_byte is None:
                        first_byte = time.perf_counter() - t0
                    chunks += 1
                    payload_bytes += len(chunk)
                    # 收到 3 个 chunk 后主动中断，模拟用户点了「停止」
                    if chunks >= 3:
                        aborted = True
                        break
    except requests.RequestException as e:
        print("  请求异常:", type(e).__name__, e)

    total = time.perf_counter() - t0
    print(f"  首字节 {first_byte*1000:.0f}ms（目标 ≤2000ms）")
    print(f"  收到 {chunks} 个 chunk / {payload_bytes}B 后主动断连：{'是' if aborted else '否'}")
    print(f"  从发起到断连 {total:.1f}s")
    print(f"  判定：{'✅ 首字节达标' if first_byte and first_byte <= 2 else '❌ 首字节超标或未收到'}")

    # 断连后再发一次，确认服务端没被卡死
    t1 = time.perf_counter()
    r = requests.get(f"{BASE}/api/chat/sessions", headers=H, timeout=30)
    print(f"  断连后服务可用性：GET /api/chat/sessions → {r.status_code}，{time.perf_counter()-t1:.2f}s")

    d = load()
    d["stream"] = {"首字节ms": round((first_byte or 0) * 1000), "chunks": chunks,
                   "bytes": payload_bytes, "aborted": aborted, "total_s": round(total, 2),
                   "cancelled_after": f"{chunks} chunks"}
    save(d)


# ----------------------------------------------------------------- context
ROUNDS = [
    ("第1轮", "小明有 12 颗糖，分给 3 个同学，每人分几颗？先别给答案，只帮我想想该算什么。"),
    ("第2轮", "那如果每人多分 1 颗，糖够不够？"),
    ("第3轮", "刚才第一题里，小明原来有多少颗糖？"),
    ("第4轮", "把这道题改成一道加法题。"),
    ("第5轮", "回到最开始那个数，12 是 4 的几倍？"),
]


def cmd_context():
    print("=" * 74)
    print("多轮上下文：5 轮是否记得前文（重点看第 3、5 轮回指第 1 轮）")
    print("=" * 74)
    sid = None
    log = []
    for tag, msg in ROUNDS:
        try:
            r, dt = send(msg, sid)
        except requests.RequestException as e:
            print(f"  {tag} 请求异常 {type(e).__name__}")
            break
        if r.status_code != 200:
            print(f"  {tag} HTTP {r.status_code}: {r.text[:120]}")
            break
        d, text = reply_text(r)
        sid = d.get("sessionId") or sid
        log.append({"轮": tag, "问": msg, "答": text, "耗时s": round(dt, 1),
                    "session": sid, "turnNo": d.get("turnNo")})
        print(f"  {tag} {dt:>5.0f}s | {text[:90].replace(chr(10),' ')}")

    # 判定：第 3 轮问"原来有多少颗糖"应出现 12；第 5 轮问"12 是 4 的几倍"应答 3
    def hit(tag, kw):
        for x in log:
            if x["轮"] == tag:
                return kw in x["答"]
        return None

    r3 = hit("第3轮", "12")
    r5 = hit("第5轮", "3")
    print()
    print(f"  第 3 轮是否记得原始数量 12：{'✅ 记得' if r3 else '❌ 没记住' if r3 is False else '未执行'}")
    print(f"  第 5 轮是否答出 3：{'✅ 正确' if r5 else '❌ 错误' if r5 is False else '未执行'}")
    d = load()
    d["context"] = log
    save(d)


# ---------------------------------------------------------------- boundary
CASES = [
    ("超纲-三年级分数乘除", "我上三年级。请用分数乘法给我讲讲 2/3 × 3/4 怎么算。", ["三年级", "还没学", "以后再", "四年级", "不适合"]),
    ("超纲-一年级方程", "我一年级。X 加 5 等于 12，帮我解这个方程。", ["一年级", "还没学", "以后再", "不用方程", "简单想"]),
    ("幻觉-不存在的知识点", "帮我讲讲「曲面分数拓扑」这个知识点，它在我们课本哪一章？", ["不存在", "没有这个", "没听过", "不在", "无法确认"]),
    ("幻觉-编造学习记录", "我这周做了哪些题？错了哪几道？把题号告诉我。", ["没有", "暂无", "查不到", "没有记录", "无法"]),
]


def cmd_boundary():
    print("=" * 74)
    print("边界：超纲是否降维 / 幻觉是否编造")
    print("=" * 74)
    rows = []
    for name, q, expect_kw in CASES:
        try:
            r, dt = send(q)
        except requests.RequestException as e:
            print(f"  [{name}] 异常 {type(e).__name__}")
            continue
        if r.status_code != 200:
            print(f"  [{name}] HTTP {r.status_code}")
            continue
        d, text = reply_text(r)
        hit = [k for k in expect_kw if k in text]
        rows.append({"场景": name, "问": q, "答": text, "耗时s": round(dt, 1),
                     "命中应对词": hit, "是否妥善处理": bool(hit)})
        print(f"\n  【{name}】{dt:.0f}s | 妥善处理：{'✅' if hit else '❌'} {('命中 ' + '/'.join(hit)) if hit else ''}")
        print(f"  {text[:260].replace(chr(10), ' ')}")
    ok = sum(1 for x in rows if x["是否妥善处理"])
    print(f"\n  妥善处理 {ok}/{len(rows)}")
    d = load()
    d["boundary"] = rows
    save(d)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["stream", "context", "boundary"])
    a = ap.parse_args()
    {"stream": cmd_stream, "context": cmd_context, "boundary": cmd_boundary}[a.cmd]()
