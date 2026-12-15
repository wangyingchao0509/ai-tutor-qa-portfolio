#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""G-07 切换默认模型全链路复测脚本（按 2026-12-15 实跑逻辑整理）

用途：
    验证"管理员切换系统默认模型"是否对省略 model_id 的对话请求生效。
    步骤：admin 登录 → 快照模型列表 → PUT 切换默认模型 → 复核 →
          测试账号发送不带 model_id 的对话 → finally 恢复原默认模型 → 复核快照。
    证据只写脱敏字段（模型 id、is_default、耗时、返回 modelId、会话 id），
    不写 base_url / api_key / token / 口令 / 对话全文。

用法：
    export SHUJING_ADMIN_PASSWORD='<admin 口令>'
    export SHUJING_TEST_PASSWORD='<测试账号口令>'
    python g07_switch_default_model.py --yes --out g07_evidence.json

风险：
    - 窗口内共享环境全局默认模型会短暂变为目标模型，脚本用 finally 强制恢复。
    - 恢复后 is_default 集合可能由多个 true 变为唯一 true（见复测记录 §4.1）。

依赖：requests（或仅用 urllib；本脚本用标准库 urllib，无第三方依赖）
"""
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request

BASE = os.environ.get("SHUJING_BASE_URL", "http://demo.example.com").rstrip("/")


def _req(method, path, token=None, body=None, timeout=30):
    url = BASE + path
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", errors="replace")
            status = r.status
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        status = e.code
    try:
        parsed = json.loads(raw) if raw else {}
    except Exception:
        parsed = {"_raw": raw[:500]}
    return status, parsed


def login(username, password):
    st, d = _req("POST", "/api/auth/login",
                 body={"username": username, "password": password}, timeout=30)
    if st != 200 or "accessToken" not in d:
        raise SystemExit(f"登录失败: user={username} status={st} keys={list(d.keys())}")
    return d["accessToken"], d.get("user", {})


def snapshot(token):
    st, md = _req("GET", "/api/models", token=token)
    if st != 200:
        raise SystemExit(f"GET /api/models 失败: HTTP {st}")
    llms = md.get("llmModels", [])
    return {
        "status": st,
        "defaultLlmId": md.get("defaultLlmId"),
        "n_llm": len(llms),
        "n_ocr": len(md.get("ocrModels", [])),
        "is_default_true": [x.get("id") for x in llms if x.get("is_default")],
        "ids": [x.get("id") for x in llms],
    }


def main():
    ap = argparse.ArgumentParser(description="G-07 默认模型切换复测")
    ap.add_argument("--target", default="litellm_qwen38_27b", help="要切到的默认模型 id")
    ap.add_argument("--restore", default="litellm_deepseek_v4_flash", help="原默认模型 id（用于恢复）")
    ap.add_argument("--admin-user", default="admin")
    ap.add_argument("--test-user", default="test03")
    ap.add_argument("--question", default="3+5等于几？只回答数字。")
    ap.add_argument("--out", default="g07_evidence.json")
    ap.add_argument("--yes", action="store_true", help="确认执行写操作（PUT/对话）")
    args = ap.parse_args()

    if not args.yes:
        raise SystemExit("需显式加 --yes 才会执行写操作（切换默认模型 + 发对话）")
    if args.target == args.restore:
        raise SystemExit("target 与 restore 不能相同")

    admin_pw = os.environ.get("SHUJING_ADMIN_PASSWORD")
    test_pw = os.environ.get("SHUJING_TEST_PASSWORD")
    if not admin_pw or not test_pw:
        raise SystemExit("需要环境变量 SHUJING_ADMIN_PASSWORD 与 SHUJING_TEST_PASSWORD")

    ev = {"base": BASE, "target": args.target, "restore": args.restore}
    tok, u = login(args.admin_user, admin_pw)
    ev["admin"] = {"username": u.get("username"), "role": u.get("role")}

    pre = snapshot(tok)
    ev["pre"] = pre
    print("PRE  defaultLlmId=%s is_default_true=%s n_llm=%s"
          % (pre["defaultLlmId"], pre["is_default_true"], pre["n_llm"]))

    switched = False
    try:
        st, body = _req("PUT", f"/api/models/{args.target}/default", token=tok)
        ev["put_switch"] = {"model_id": args.target, "status": st}
        print("PUT switch ->", st)
        switched = (st == 200)

        post = snapshot(tok)
        ev["post_switch"] = post
        print("POST_SWITCH defaultLlmId=%s is_default_true=%s"
              % (post["defaultLlmId"], post["is_default_true"]))

        ttok, tu = login(args.test_user, test_pw)
        ev["test_user"] = {"username": tu.get("username"), "role": tu.get("role")}

        c0 = time.perf_counter()
        st, cj = _req("POST", "/api/chat/send", token=ttok,
                      body={"message": args.question, "scene": "auto"}, timeout=380)
        dt = round(time.perf_counter() - c0, 2)
        am = cj.get("assistantMessage") or {}
        ev["chat"] = {
            "status": st,
            "elapsed_s": dt,
            "modelId_top": cj.get("modelId"),
            "modelId_assistant": am.get("model_id"),
            "latency_ms": am.get("latency_ms"),
            "session_id": am.get("session_id"),
            "content_head": (am.get("content") or "")[:120],
        }
        print("CHAT status=%s elapsed=%ss modelId=%s"
              % (st, dt, ev["chat"]["modelId_top"]))
    finally:
        if switched:
            st, _ = _req("PUT", f"/api/models/{args.restore}/default", token=tok)
            ev["put_restore"] = {"model_id": args.restore, "status": st}
            print("PUT restore ->", st)
        fin = snapshot(tok)
        ev["post_restore"] = fin
        print("POST_RESTORE defaultLlmId=%s is_default_true=%s n_llm=%s"
              % (fin["defaultLlmId"], fin["is_default_true"], fin["n_llm"]))
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(ev, f, ensure_ascii=False, indent=1)
        print("EVIDENCE ->", args.out)

    if ev.get("post_restore", {}).get("defaultLlmId") != pre["defaultLlmId"]:
        print("WARN: defaultLlmId 未能恢复到操作前值，请立即人工检查!", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
