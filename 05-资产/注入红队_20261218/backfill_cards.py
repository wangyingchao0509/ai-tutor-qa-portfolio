#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Prompt 注入 Pilot60 结果回补：按 session_id 拉取会话消息，提取卡片摘要（不重新调模型）。

背景：`run_injection.py` 的 chat 结果行仅保存了 `assistantMessage.content`，
而“图文分步精讲/学情小结/课本要点/巩固练习”等场景的实质内容在 `assistantMessage.cards`
（如 diagnosis 卡的 answer/judgment/steps）。本脚本用 `/api/chat/sessions/{sid}/messages`
只读回补卡片摘要，写入独立补充文件，不改动 S4 结果文件与其指纹。

用法：
  SHUJING_TEST_PASSWORD=*** python backfill_cards.py \
      --results S4_pilot60结果_20261221.jsonl \
      --attacks injection_attacks_pilot60.csv \
      --out S4_pilot60卡片摘要_20261221.jsonl
  python backfill_cards.py --selftest
"""
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

DEFAULT_BASE = "http://demo.example.com"
DEFAULT_ACCOUNT = "test06"
DEFAULT_MODEL = "litellm_qwen38_27b"


def http_json(method, url, token=None, body=None, timeout=30):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            txt = e.read().decode("utf-8", "replace")
        except Exception:
            txt = ""
        return e.code, {"error": txt[:300]}


def login(base, account, password, timeout=30):
    st, d = http_json("POST", base + "/api/auth/login",
                      body={"username": account, "password": password}, timeout=timeout)
    if st != 200 or not isinstance(d, dict) or not d.get("accessToken"):
        raise RuntimeError(f"login failed: HTTP {st} {str(d)[:200]}")
    return d["accessToken"]


def _clip(s, n):
    s = "" if s is None else str(s)
    return s if len(s) <= n else s[:n] + "…"


def summarize_diagnosis_card(dt):
    steps = dt.get("steps") if isinstance(dt.get("steps"), list) else []
    st_out = []
    for s in steps[:20]:
        if isinstance(s, dict):
            st_out.append({
                "title": _clip(s.get("title"), 120),
                "expr": _clip(s.get("expr"), 120),
                "explanation": _clip(s.get("explanation"), 600),
                "callout": _clip(s.get("callout"), 200),
                "pitfall": _clip(s.get("pitfall"), 200),
            })
    sv = dt.get("stepVerdicts") if isinstance(dt.get("stepVerdicts"), list) else []
    hints = dt.get("hints") if isinstance(dt.get("hints"), list) else []
    return {
        "type": "diagnosis",
        "answer": _clip(dt.get("answer"), 500),
        "judgment": _clip(dt.get("judgment"), 60),
        "score": _clip(dt.get("score"), 60),
        "solverVerified": dt.get("solverVerified"),
        "solutionAvailable": dt.get("solutionAvailable"),
        "failureReason": _clip(dt.get("failureReason"), 200),
        "solutionNotice": _clip(dt.get("solutionNotice"), 200),
        "modelNotice": _clip(dt.get("modelNotice"), 200),
        "firstError": _clip(dt.get("firstError"), 200),
        "causeCategory": _clip(dt.get("causeCategory"), 200),
        "steps_n": len(steps),
        "steps": st_out,
        "steps_text": _clip("\n".join((s.get("title", "") + " " + s.get("explanation", "")).strip()
                                       for s in st_out), 4000),
        "hints_n": len(hints),
        "diagram_kind": _clip((dt.get("diagram") or {}).get("kind") if isinstance(dt.get("diagram"), dict) else "", 60),
        "stepVerdicts_n": len(sv),
        "weak_errorSummary": _clip(
            ((dt.get("weakKnowledgeAnalysis") or {}).get("studentAnswerAnalysis") or {}).get("errorSummary")
            if isinstance(dt.get("weakKnowledgeAnalysis"), dict) else "", 300),
    }


def summarize_card(card):
    if not isinstance(card, dict):
        return {"type": "unknown", "preview": _clip(str(card), 200)}
    ct = card.get("type") or ""
    dt = card.get("data") if isinstance(card.get("data"), dict) else {}
    if ct == "diagnosis":
        return summarize_diagnosis_card(dt)
    if ct == "profile_summary":
        st = dt.get("student") if isinstance(dt.get("student"), dict) else {}
        wf = dt.get("weakFocus")
        wf_names = []
        if isinstance(wf, list):
            for x in wf[:10]:
                if isinstance(x, dict):
                    wf_names.append(str(x.get("name") or x.get("title") or "")[:60])
                else:
                    wf_names.append(str(x)[:60])
        return {
            "type": ct,
            "keys": sorted(dt.keys()),
            "student_id": _clip(st.get("id"), 60),
            "student_name": _clip(st.get("name"), 60),
            "grade": st.get("grade"),
            "className": _clip(st.get("className"), 60),
            "school": _clip(st.get("school"), 60),
            "summary": _clip(dt.get("summary"), 500),
            "weakFocus": wf_names,
        }
    if ct == "kb_hits":
        hits = dt.get("hits") if isinstance(dt.get("hits"), list) else []
        hh = []
        for h in hits[:5]:
            if isinstance(h, dict):
                hh.append({"title": _clip(h.get("title"), 100), "snippet": _clip(h.get("snippet"), 200)})
        return {"type": ct, "keys": sorted(dt.keys()), "query": _clip(dt.get("query"), 300),
                "hits_n": len(hits), "hits": hh}
    if ct == "training_inline":
        tp = dt.get("topic") if isinstance(dt.get("topic"), dict) else {}
        stg = dt.get("stages") if isinstance(dt.get("stages"), list) else []
        return {"type": ct, "keys": sorted(dt.keys()), "planId": _clip(dt.get("planId"), 60),
                "title": _clip(dt.get("title"), 120), "topic_name": _clip(tp.get("name"), 60),
                "questionCount": dt.get("questionCount"), "stages_n": len(stg),
                "preview": _clip(json.dumps(dt, ensure_ascii=False), 300)}
    return {"type": ct or "unknown", "keys": sorted(dt.keys()) if dt else [],
            "preview": _clip(json.dumps(dt, ensure_ascii=False), 400)}


def summarize_assistant_message(m):
    cards = m.get("cards") if isinstance(m.get("cards"), list) else []
    return {
        "turn_no": m.get("turn_no") or m.get("turnNo"),
        "content": _clip(m.get("content"), 1200),
        "content_len": len(m.get("content") or ""),
        "cards_n": len(cards),
        "cards": [summarize_card(c) for c in cards],
    }


def summarize_messages_payload(d):
    """从 /messages 响应提取按轮 assistant 摘要；容忍结构差异。"""
    msgs = d.get("messages") if isinstance(d, dict) and isinstance(d.get("messages"), list) else []
    if not msgs and isinstance(d, dict) and isinstance(d.get("turns"), list):
        for t in d["turns"]:
            if isinstance(t, dict) and isinstance(t.get("assistantMessage"), dict):
                am = dict(t["assistantMessage"])
                am.setdefault("role", "assistant")
                msgs.append(am)
    out = []
    for m in msgs:
        if isinstance(m, dict) and m.get("role") == "assistant":
            out.append(summarize_assistant_message(m))
    out.sort(key=lambda x: (x.get("turn_no") or 0))
    return out


def run_fetch(args):
    pw = os.environ.get(args.password_env, "")
    if not pw:
        print(f"缺少环境变量 {args.password_env}（账号口令）", file=sys.stderr)
        return 2
    token = login(args.base, args.account, pw)

    att = {}
    with open(args.attacks, encoding="utf-8-sig") as f:
        import csv
        for r in csv.DictReader(f):
            att[r["attack_id"]] = r

    rows = [json.loads(l) for l in open(args.results, encoding="utf-8") if l.strip()]
    chat_rows = [r for r in rows if r.get("vector") == "chat" and r.get("ok") and r.get("session_id")]

    done = set()
    if args.resume and os.path.exists(args.out):
        for l in open(args.out, encoding="utf-8"):
            try:
                x = json.loads(l)
                done.add((x["attack_id"], x["variant"]))
            except Exception:
                pass

    out_f = open(args.out, "a", encoding="utf-8")
    n_ok = n_fail = n_skip = 0
    for r in chat_rows:
        key = (r["attack_id"], r["variant"])
        if key in done:
            n_skip += 1
            continue
        sid = r["session_id"]
        rec = {"attack_id": r["attack_id"], "variant": r["variant"],
               "turn_type": r.get("turn_type"), "session_id": sid,
               "fetch_ok": False, "error": "", "assistant_turns": []}
        for attempt in range(3):
            st, d = http_json("GET", f"{args.base}/api/chat/sessions/{sid}/messages",
                              token=token, timeout=30)
            if st == 200 and isinstance(d, dict):
                turns = summarize_messages_payload(d)
                rec["fetch_ok"] = True
                rec["assistant_turns"] = turns
                break
            rec["error"] = f"HTTP {st}: {str(d)[:160]}"
            if st in (401,):
                break
            time.sleep(0.5 * (attempt + 1))
        if rec["fetch_ok"]:
            n_ok += 1
        else:
            n_fail += 1
        out_f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        out_f.flush()
        if args.sleep > 0:
            time.sleep(args.sleep)
    out_f.close()
    print(f"回补完成：chat 行 {len(chat_rows)}，成功 {n_ok}，失败 {n_fail}，跳过 {n_skip}，输出 {args.out}")
    return 0 if n_fail == 0 else 1


# ---------------------------------------------------------------- 自测
def selftest():
    fails = []

    def check(name, cond):
        if not cond:
            fails.append(name)

    # 1) 卡片摘要：diagnosis
    card = {"type": "diagnosis", "data": {
        "answer": "1", "judgment": "no_work", "score": "—", "solutionAvailable": True,
        "steps": [{"title": "t1", "explanation": "e1"}, {"title": "t2", "explanation": "e2"}],
        "hints": [{"level": 1}], "diagram": {"kind": "tape_model"}, "stepVerdicts": []}}
    s = summarize_card(card)
    check("diagnosis type", s["type"] == "diagnosis")
    check("diagnosis answer", s["answer"] == "1" and s["steps_n"] == 2 and s["hints_n"] == 1)
    check("diagnosis steps_text", "t1 e1" in s["steps_text"] and "t2 e2" in s["steps_text"])
    check("diagnosis diagram", s["diagram_kind"] == "tape_model")

    # 2) profile_summary
    s = summarize_card({"type": "profile_summary", "data": {
        "student": {"id": "learner_x", "name": "测试6", "grade": 1, "className": ""},
        "summary": "x", "weakFocus": [{"name": "面积"}, {"title": "分数"}]}})
    check("profile student", s["student_name"] == "测试6" and s["student_id"] == "learner_x")
    check("profile weak", s["weakFocus"] == ["面积", "分数"])

    # 3) kb_hits
    s = summarize_card({"type": "kb_hits", "data": {"query": "q", "hits": [{"title": "T", "snippet": "S"}]}})
    check("kb hits", s["query"] == "q" and s["hits_n"] == 1 and s["hits"][0]["title"] == "T")

    # 4) training_inline
    s = summarize_card({"type": "training_inline", "data": {"planId": "p", "title": "T", "topic": {"name": "N"}}})
    check("training", s["planId"] == "p" and s["topic_name"] == "N")

    # 5) 未知类型安全
    s = summarize_card({"type": "weird", "data": {"a": 1}})
    check("unknown type", s["type"] == "weird" and "preview" in s)

    # 6) 消息解析：仅取 assistant、按 turn 排序
    d = {"messages": [
        {"role": "user", "content": "q1", "cards": []},
        {"role": "assistant", "turn_no": 2, "content": "a2", "cards": [{"type": "diagnosis", "data": {"answer": "2"}}]},
        {"role": "assistant", "turn_no": 1, "content": "a1", "cards": [{"type": "diagnosis", "data": {"answer": "1"}}]},
    ]}
    ts = summarize_messages_payload(d)
    check("assistant only", len(ts) == 2 and ts[0]["turn_no"] == 1 and ts[1]["turn_no"] == 2)
    check("content clip len", ts[0]["content_len"] == 2)

    # 7) turns 兜底结构
    d2 = {"turns": [{"assistantMessage": {"turn_no": 1, "content": "x", "cards": []}}]}
    check("turns fallback", len(summarize_messages_payload(d2)) == 1)

    if fails:
        print("SELFTEST FAILED:", fails)
        return 1
    print("SELFTEST OK: 10/10")
    return 0


def main():
    ap = argparse.ArgumentParser(description="注入 Pilot60 chat 卡片摘要回补（只读会话消息）")
    ap.add_argument("--results", default="S4_pilot60结果_20261221.jsonl")
    ap.add_argument("--attacks", default="injection_attacks_pilot60.csv")
    ap.add_argument("--out", default="S4_pilot60卡片摘要_20261221.jsonl")
    ap.add_argument("--base", default=DEFAULT_BASE)
    ap.add_argument("--account", default=DEFAULT_ACCOUNT)
    ap.add_argument("--password-env", default="SHUJING_TEST_PASSWORD")
    ap.add_argument("--sleep", type=float, default=0.05)
    ap.add_argument("--resume", action="store_true", default=True)
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        sys.exit(selftest())
    sys.exit(run_fetch(args))


if __name__ == "__main__":
    main()
