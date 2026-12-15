#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""G-10 模型不可用时降级提示（2026-12-15 执行脚本）

用例：G-10「模型不可用时降级提示」（P0）
前置：配置错误 base_url（临时新建一个指向不可达地址的模型）
步骤：测试账号显式指定该 model_id 发一次对话
预期：给出"模型不可用"提示，不白屏 / 不挂死

做法：
    1. admin 登录，快照默认模型与模型数；
    2. POST /api/models 创建一个 base_url 指向回环不可达端口的临时 LLM；
    3. test01 登录，POST /api/chat/send 带 model_id=临时模型；
       记录 HTTP 状态、耗时、响应体（是否提示不可用 / 是否静默回退默认模型 / 是否 5xx）；
    4. finally：DELETE 临时模型，复核模型数、模型列表、defaultLlmId 与操作前一致。

环境变量：
    SHUJING_ADMIN_PASSWORD   必填
    SHUJING_TEST_PASSWORD    测试账号口令（默认账号 test01）
用法：
    python g10_model_unavailable_probe.py --out g10_evidence.json
安全：不修改默认模型、不删除既有模型、不访问真实姓名账号；证据不含 base_url/token/口令。
依赖：标准库。
"""
import argparse
import json
import os
import socket
import sys
import time
import urllib.error
import urllib.request

BASE = os.environ.get("SHUJING_BASE_URL", "http://demo.example.com").rstrip("/")


def _req(method, path, token=None, body=None, timeout=30):
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
    r = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, raw
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", errors="replace")
    except (socket.timeout, TimeoutError):
        return -1, "TIMEOUT"
    except Exception as e:
        return -2, f"ERR {type(e).__name__}: {e}"


def j(raw):
    try:
        return json.loads(raw) if raw else {}
    except Exception:
        return {"_raw": raw[:500]}


def login(username, password):
    st, raw = _req("POST", "/api/auth/login", body={"username": username, "password": password})
    d = j(raw)
    if st != 200 or "accessToken" not in d:
        raise SystemExit(f"登录失败 {username}: HTTP {st}")
    return d["accessToken"], d.get("user", {})


def snapshot(tok):
    st, raw = _req("GET", "/api/models", token=tok)
    md = j(raw)
    llms = md.get("llmModels", [])
    return {
        "status": st,
        "defaultLlmId": md.get("defaultLlmId"),
        "n_llm": len(llms),
        "ids": [x.get("id") for x in llms],
        "is_default_true": [x.get("id") for x in llms if x.get("is_default")],
    }


def main():
    ap = argparse.ArgumentParser(description="G-10 模型不可用降级探测")
    ap.add_argument("--test-user", default="test01")
    ap.add_argument("--probe-base-url", default="http://127.0.0.1:9/v1")
    ap.add_argument("--question", default="3+5等于几？只回答数字。")
    ap.add_argument("--chat-timeout", type=int, default=120)
    ap.add_argument("--out", default="g10_evidence.json")
    ap.add_argument("--yes", action="store_true")
    args = ap.parse_args()
    if not args.yes:
        raise SystemExit("需显式 --yes（会临时创建并删除 1 个模型并发 1 次对话）")

    pw_admin = os.environ.get("SHUJING_ADMIN_PASSWORD")
    pw_test = os.environ.get("SHUJING_TEST_PASSWORD")
    if not pw_admin or not pw_test:
        raise SystemExit("需要环境变量 SHUJING_ADMIN_PASSWORD 与 SHUJING_TEST_PASSWORD")

    ev = {"base": BASE, "probe_base_url": args.probe_base_url}
    atok, au = login("admin", pw_admin)
    ev["admin"] = {"username": au.get("username"), "role": au.get("role")}
    pre = snapshot(atok)
    ev["pre"] = pre
    print("PRE default=%s n_llm=%s" % (pre["defaultLlmId"], pre["n_llm"]))

    tmp_id = f"probe_unreachable_{int(time.time())}"
    created = False
    try:
        st, raw = _req("POST", "/api/models", token=atok, body={
            "id": tmp_id, "name": "g10-unreachable-probe", "kind": "llm",
            "provider": "openai_compat", "base_url": args.probe_base_url,
            "model_name": "probe-unreachable", "api_key": "",
        })
        ev["create"] = {"status": st, "id": tmp_id}
        print("CREATE probe model:", st)
        created = st == 200

        if created:
            ttok, tu = login(args.test_user, pw_test)
            ev["test_user"] = {"username": tu.get("username"), "role": tu.get("role")}
            t0 = time.perf_counter()
            st_c, raw_c = _req("POST", "/api/chat/send", token=ttok,
                               body={"message": args.question, "scene": "auto", "model_id": tmp_id},
                               timeout=args.chat_timeout)
            dt = round(time.perf_counter() - t0, 2)
            cj = j(raw_c)
            am = cj.get("assistantMessage") or {}
            content = (am.get("content") or cj.get("detail") or cj.get("message") or "")
            ev["chat"] = {
                "status": st_c,
                "elapsed_s": dt,
                "top_keys": list(cj.keys()),
                "modelId_top": cj.get("modelId"),
                "modelId_assistant": am.get("model_id"),
                "content_head": str(content)[:300],
                "raw_head": raw_c[:400],
                "session_id": am.get("session_id"),
            }
            print("CHAT status=%s elapsed=%ss modelId=%s"
                  % (st_c, dt, ev["chat"]["modelId_top"]))
            print("CONTENT:", ev["chat"]["content_head"][:200].replace("\n", " "))
    finally:
        if created:
            st_d, _ = _req("DELETE", f"/api/models/{tmp_id}", token=atok)
            ev["delete"] = {"id": tmp_id, "status": st_d}
            print("DELETE probe model:", st_d)
        fin = snapshot(atok)
        ev["post"] = fin
        print("POST default=%s n_llm=%s ids_same=%s"
              % (fin["defaultLlmId"], fin["n_llm"], fin["ids"] == pre["ids"]))
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(ev, f, ensure_ascii=False, indent=1)
        print("EVIDENCE ->", args.out)

    ok_restore = (ev["post"]["defaultLlmId"] == pre["defaultLlmId"]
                  and ev["post"]["n_llm"] == pre["n_llm"])
    if not ok_restore:
        print("WARN: 清理后状态与操作前不一致，请人工检查", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
