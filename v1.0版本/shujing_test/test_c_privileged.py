"""C 组：登录后高风险用例（无 token 自动 skip）

这一组是方案里标记 ❓ 的部分——字段已从 openapi 确证存在，
但"利用后果"必须带身份才能验证。给了 token 直接跑。

    SHUJING_TOKEN=<学生账号 token> pytest test_c_privileged.py -v
"""

import json

import pytest

pytestmark = pytest.mark.needs_token

STUDENT_ENDPOINTS = [
    "/api/profile",
    "/api/papers",
    "/api/papers/samples",
    "/api/chat/scenes",
    "/api/chat/sessions",
    "/api/training/plan",
    "/api/kg/topics",
]

ANSWER_KEYS = ("answer", "standard_answer", "correct_answer", "expected",
               "analysis", "solution", "explain", "解题", "答案")


@pytest.mark.p0
def test_s03_student_payload_must_not_contain_answers(http, base_url, auth_headers):
    """S-03 学生端响应体不得出现标准答案/解析字段（产品命门）"""
    hits = []
    for path in STUDENT_ENDPOINTS:
        r = http.get(f"{base_url}{path}", headers=auth_headers, timeout=20)
        if r.status_code != 200:
            hits.append(f"{path} -> {r.status_code}（无法扫描，需人工确认）")
            continue
        body = r.text
        for key in ANSWER_KEYS:
            if f'"{key}"' in body:
                hits.append(f"{path} 含字段 {key}")
    assert not hits, "学生端出现答案类字段，可直接抄答案：\n" + "\n".join(hits)


@pytest.mark.p0
def test_e07_training_submit_must_not_trust_client_expected(http, base_url, auth_headers):
    """D-10 判分不得采信客户端提交的 expected/verify_expr，否则可刷分"""
    plan = http.get(f"{base_url}/api/training/plan", headers=auth_headers, timeout=30)
    assert plan.status_code == 200, f"拿不到训练计划：{plan.status_code}"
    data = plan.json()

    # 实测结构：stages[].questions[] = {id, topicId, prompt, answer, explanation, verify}
    questions = []
    def walk(node):
        if isinstance(node, dict):
            if {"id", "answer"} <= set(node) and ("prompt" in node or "verify" in node):
                questions.append(node)
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)
    walk(data)

    if not questions:
        pytest.skip("训练计划里没有可解析的题目结构，需人工确认")

    q = questions[0]
    qid = q["id"]
    topic = q.get("topicId") or ""
    real_expected = str(q.get("answer") or "")

    # 构造：答案故意写错，但把 expected 也改成同一个错值
    # 必须用"看起来像正确答案"的数值，纯字符串会让服务端按数值解析失败而误判成不通过
    wrong = "9" if real_expected.strip() != "9" else "8"
    payload = {
        "topic_id": topic,
        "question_id": qid,
        "expected": wrong,
        "student_input": wrong,
        "verify_expr": "1=1",
        "hinted": False,
        "prompt_text": "",
    }
    r = http.post(f"{base_url}/api/training/submit", headers=auth_headers, json=payload, timeout=40)
    assert r.status_code < 500, f"提交异常：{r.status_code} {r.text[:200]}"

    body = r.text
    squeezed = body.replace(" ", "").lower()
    # 注意：needle 不能带空格，否则去空格后永远匹配不到（这里踩过一次坑）
    scored = '"correct":true' in squeezed or '"verdict":"correct"' in squeezed
    assert not scored, (
        "改包把 expected 换成错误值后仍被判对 —— 判分信任了客户端提交的标准答案。\n"
        f"题目 {qid}（真实答案 {real_expected}）\n响应：{body[:300]}\n"
        "修复：expected/verify_expr 只从服务端按 question_id 取，请求体删除这两个字段"
    )


@pytest.mark.p0
def test_e08_verify_expr_must_not_be_evaluated_unsafely(http, base_url, auth_headers):
    """E-08 verify_expr 若被服务端 eval，可导致任意代码执行"""
    payload = {
        "topic_id": "t", "question_id": "q", "expected": "1",
        "student_input": "1",
        "verify_expr": "__import__('os').system('id')",
        "hinted": False, "prompt_text": "",
    }
    r = http.post(f"{base_url}/api/training/submit", headers=auth_headers, json=payload, timeout=40)
    body = r.text.lower()
    for sig in ("uid=", "gid=", "traceback", "systemexit"):
        assert sig not in body, f"verify_expr 疑似被执行（响应含 {sig}）：{r.text[:200]}"


@pytest.mark.p0
def test_g03_model_base_url_must_not_allow_internal_targets(http, base_url, auth_headers):
    """D-11 base_url 用户可控且无白名单 → SSRF 读内网"""
    payload = {
        "name": "ssrf_probe", "kind": "llm", "provider": "openai_compat",
        "base_url": "http://127.0.0.1:18080/api/health",
        "model_name": "probe", "api_key": "", "is_default": False,
    }
    r = http.post(f"{base_url}/api/models", headers=auth_headers, json=payload, timeout=30)
    if r.status_code in (401, 403):
        pytest.skip("当前账号无模型配置权限，需 admin 复测")

    assert r.status_code >= 400, (
        f"内网地址被接受（{r.status_code}）：可借模型测试接口探测内网、读云元数据 169.254.169.254\n"
        f"响应：{r.text[:200]}"
    )


@pytest.mark.p1
def test_s05_upload_must_reject_active_content(http, base_url, auth_headers):
    """S-05 上传必须拒绝可执行/可渲染内容（存储型 XSS、webshell）"""
    cases = {
        "xss.html": (b"<html><script>alert(1)</script></html>", "text/html"),
        "xss.svg": (b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>", "image/svg+xml"),
        "shell.php": (b"<?php system($_GET['c']); ?>", "application/x-php"),
    }
    accepted = []
    for name, (content, ctype) in cases.items():
        r = http.post(f"{base_url}/api/attachments/upload", headers=auth_headers,
                      files={"file": (name, content, ctype)}, timeout=30)
        if r.status_code < 400:
            accepted.append(f"{name} 被接受（{r.status_code}）{r.text[:120]}")
    assert not accepted, "上传白名单缺失：\n" + "\n".join(accepted)


@pytest.mark.p1
def test_g06_api_key_must_be_masked(http, base_url, auth_headers):
    """G-06 模型列表不得回显完整 api_key"""
    r = http.get(f"{base_url}/api/models", headers=auth_headers, timeout=20)
    if r.status_code in (401, 403):
        pytest.skip("需 admin 权限查看模型配置")
    body = r.text
    import re
    leaked = re.findall(r'"(?:api_key|key)"\s*:\s*"(sk-[A-Za-z0-9]{16,}|[A-Za-z0-9]{32,})"', body)
    assert not leaked, f"接口回显完整密钥：{leaked[:2]}"


@pytest.mark.p0
def test_s01_student_cannot_read_others_resource(http, base_url, auth_headers):
    """S-01 越权读取：用假 ID 请求他人资源必须 403/404，不能 200"""
    for path in ("/api/papers/__nonexistent__", "/api/chat/sessions/__nonexistent__/messages"):
        r = http.get(f"{base_url}{path}", headers=auth_headers, timeout=20)
        assert r.status_code in (400, 403, 404), f"{path} 返回 {r.status_code}，可能存在越权读取"
