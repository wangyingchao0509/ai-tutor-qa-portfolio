"""
数径 AI 学伴 · 接口自动化测试 —— 公共装置

设计约定：
1. 所有期望行为写在断言里，断言失败 = 被测系统缺陷（不是脚本 bug）；
2. 需要登录的用例统一 skip 并写明原因，不静默通过；
3. 不出现 time.sleep，重试靠 requests 的 timeout + 显式轮询；
4. 探测用的 ID 一律使用 __nonexistent__ 这类假值，即使鉴权被绕过也不会碰到真实数据。

运行：
    pytest -q                       # 跑全部，未登录的自动 skip
    SHUJING_TOKEN=xxx pytest -q     # 带 token 跑登录后用例
    pytest -q -m p0                 # 只跑 P0
"""

import json
import os
import random
import string
import time

import pytest
import requests

BASE_URL = os.getenv("SHUJING_BASE_URL", "http://demo.example.com").rstrip("/")
TOKEN = os.getenv("SHUJING_TOKEN", "").strip()
TIMEOUT = 15

# 设计上允许匿名访问的接口（其余一律要求 401）
PUBLIC_ENDPOINTS = {
    ("GET", "/api/health"),
    ("GET", "/api/auth/config"),
    ("POST", "/api/auth/login"),
    ("POST", "/api/auth/register"),
    ("GET", "/api/auth/sso/login"),
    ("GET", "/api/auth/sso/callback"),
}


def pytest_configure(config):
    for m, d in [("p0", "阻断级"), ("p1", "重要"), ("p2", "一般"), ("needs_token", "需登录")]:
        config.addinivalue_line("markers", f"{m}: {d}")


# --------------------------------------------------------------- 结果收集
_RESULTS = []


def pytest_runtest_logreport(report):
    if report.when != "call" and not (report.when == "setup" and report.outcome == "skipped"):
        return
    err = ""
    if report.outcome == "failed" and report.longrepr:
        lines = [ln for ln in str(report.longrepr).splitlines() if ln.strip()]
        for ln in lines:
            if ln.startswith("E   "):
                err = ln[4:].strip()
                break
        if not err and lines:
            err = lines[-1].strip()
    _RESULTS.append(
        {
            "nodeid": report.nodeid,
            "name": report.location[2] if report.location else "",
            "outcome": report.outcome,
            "duration": round(getattr(report, "duration", 0), 2),
            "error": err[:500],
        }
    )


def pytest_sessionfinish(session, exitstatus):
    out = os.getenv("SHUJING_RESULT_JSON", "")
    if out:
        with open(out, "w", encoding="utf-8") as f:
            json.dump(_RESULTS, f, ensure_ascii=False, indent=1)


# --------------------------------------------------------------- fixtures
@pytest.fixture(scope="session")
def base_url():
    return BASE_URL


@pytest.fixture(scope="session")
def http():
    s = requests.Session()
    s.headers.update({"User-Agent": "shujing-autotest/1.0", "Accept": "application/json"})
    yield s
    s.close()


@pytest.fixture(scope="session")
def token():
    if not TOKEN:
        pytest.skip("未提供 SHUJING_TOKEN，登录后用例跳过（见方案附录 C）")
    return TOKEN


@pytest.fixture(scope="session")
def auth_headers(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(scope="session")
def api_spec(http, base_url):
    """动态读 openapi.json 生成接口矩阵——接口新增时用例自动覆盖，不用改脚本"""
    r = http.get(f"{base_url}/openapi.json", timeout=TIMEOUT)
    assert r.status_code == 200, "拿不到 openapi.json，接口矩阵无法生成"
    spec = r.json()
    matrix = []
    for path, ops in spec["paths"].items():
        for method in ops:
            matrix.append((method.upper(), path))
    return matrix


# --------------------------------------------------------------- helpers
def fake(param: str) -> str:
    """把 {xxx} 路径参数替换成不可能存在的值"""
    return "__nonexistent__"


def random_username(prefix="probe_"):
    return prefix + "".join(random.choices(string.ascii_lowercase + string.digits, k=8))


def post_json(http, base_url, path, payload, headers=None):
    return http.post(f"{base_url}{path}", json=payload, headers=headers or {}, timeout=TIMEOUT)


def measure(fn, rounds=5):
    """做 N 次取中位数，避免单次抖动"""
    times = []
    for _ in range(rounds):
        t0 = time.perf_counter()
        fn()
        times.append(time.perf_counter() - t0)
    times.sort()
    return times[len(times) // 2]
