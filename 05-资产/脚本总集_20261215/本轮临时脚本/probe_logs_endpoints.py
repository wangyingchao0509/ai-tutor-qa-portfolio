#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""S-14 辅助探测：admin 身份请求候选日志端点（2026-12-15 实跑：4 个全 404）

用法：
    export SHUJING_ADMIN_PASSWORD='<admin 口令>'
    python probe_logs_endpoints.py

输出仅状态码与响应前 80 字符，不打印 token。
依赖：标准库。
"""
import json
import os
import urllib.error
import urllib.request

BASE = os.environ.get("SHUJING_BASE_URL", "http://demo.example.com").rstrip("/")
PATHS = ["/api/admin/logs", "/api/logs", "/api/audit", "/api/admin/audit"]


def req(method, path, token=None, body=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if body is not None else {}
    if token:
        headers["Authorization"] = "Bearer " + token
    r = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", errors="replace")


def main():
    pw = os.environ.get("SHUJING_ADMIN_PASSWORD")
    if not pw:
        raise SystemExit("需要环境变量 SHUJING_ADMIN_PASSWORD")
    st, raw = req("POST", "/api/auth/login", body={"username": "admin", "password": pw})
    if st != 200:
        raise SystemExit(f"admin 登录失败: HTTP {st}")
    tok = json.loads(raw)["accessToken"]

    for p in PATHS:
        code, body = req("GET", p, token=tok)
        print(f"{code}  {p}  body_head={body[:80]!r}")


if __name__ == "__main__":
    main()
