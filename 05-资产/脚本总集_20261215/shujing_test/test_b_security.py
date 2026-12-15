"""B 组：配置与传输安全

对应方案 §6.1 已发现缺陷 D-01~D-08。断言写期望值，失败即缺陷。
"""

import pytest

from conftest import TIMEOUT

EVIL_ORIGIN = "http://evil.example.com"


@pytest.mark.p0
def test_d01_cors_must_not_reflect_arbitrary_origin(http, base_url):
    """D-01 CORS 不得回显任意 Origin，尤其不能同时允许携带凭证"""
    r = http.get(f"{base_url}/api/auth/config", headers={"Origin": EVIL_ORIGIN}, timeout=TIMEOUT)
    acao = r.headers.get("access-control-allow-origin", "")
    acac = r.headers.get("access-control-allow-credentials", "")

    assert acao != EVIL_ORIGIN, (
        f"任意来源被放行：ACAO={acao}，credentials={acac}\n"
        "利用：攻击页可携带受害者 cookie/token 发起跨域请求并读取响应"
    )
    assert not (acao == "*" and acac.lower() == "true"), "通配来源 + 允许凭证，同为高危配置"


@pytest.mark.p1
def test_d01b_cors_preflight_should_be_restricted(http, base_url):
    """D-01 预检请求不应为任意来源放行危险方法"""
    r = http.options(
        f"{base_url}/api/models",
        headers={"Origin": EVIL_ORIGIN, "Access-Control-Request-Method": "DELETE",
                 "Access-Control-Request-Headers": "authorization"},
        timeout=TIMEOUT,
    )
    acao = r.headers.get("access-control-allow-origin", "")
    assert acao != EVIL_ORIGIN, f"预检放行任意来源：{dict(r.headers)}"


@pytest.mark.p2
def test_d02_api_docs_should_not_be_public(http, base_url):
    """D-02 生产环境不应公开 Swagger/OpenAPI 文档"""
    exposed = []
    for path in ("/docs", "/redoc", "/openapi.json"):
        r = http.get(f"{base_url}{path}", timeout=TIMEOUT)
        if r.status_code == 200:
            exposed.append(f"{path} -> 200（{len(r.content)} 字节）")
    assert not exposed, "接口文档公开暴露，攻击者可据此枚举全部接口与参数：" + "；".join(exposed)


@pytest.mark.p2
def test_d03_health_must_not_leak_internals(http, base_url):
    """D-03 健康检查只应返回存活状态，不得泄露数据库类型与数据规模"""
    r = http.get(f"{base_url}/api/health", timeout=TIMEOUT)
    assert r.status_code == 200
    body = r.text.lower()
    for leak in ("sqlite", "mysql", "postgres", "questions", "chapters", "volumes", "totaledges"):
        assert leak not in body, f"/api/health 泄露内部信息（{leak}）：{r.text[:200]}"


@pytest.mark.p1
def test_d05_transport_must_be_encrypted(http, base_url):
    """D-05 传输必须加密：系统承载未成年人身份与作业原图，不得明文 HTTP"""
    assert base_url.startswith("https://"), (
        f"当前为明文 HTTP（{base_url}），同一网络内可被嗅探与篡改，"
        "涉及未成年人个人信息，属合规红线"
    )


@pytest.mark.p1
def test_d06_security_headers_present(http, base_url):
    """D-06 缺少安全响应头，无法缓解 XSS 放大、点击劫持、MIME 嗅探"""
    r = http.get(f"{base_url}/", timeout=TIMEOUT)
    h = {k.lower(): v for k, v in r.headers.items()}
    missing = [name for name in (
        "content-security-policy",
        "x-content-type-options",
        "x-frame-options",
        "referrer-policy",
        "strict-transport-security",
    ) if name not in h]
    assert not missing, f"缺少安全响应头：{missing}（建议：CSP/X-CTO/XFO/Referrer-Policy + HTTPS 后加 HSTS）"


@pytest.mark.p2
def test_s09_error_response_must_not_leak_stack(http, base_url):
    """S-09 异常响应不得回显调用栈或文件路径"""
    r = http.get(f"{base_url}/api/definitely-not-exist", timeout=TIMEOUT)
    assert r.status_code == 404
    body = r.text
    for leak in ("Traceback", "File \"", "/app/", ".py\", line", "uvicorn"):
        assert leak not in body, f"错误响应泄露实现细节（{leak}）：{body[:200]}"


@pytest.mark.p2
def test_s09b_sso_error_must_not_expose_env_names(http, base_url):
    """D-08 SSO 未配置时的报错不应回传具体环境变量名"""
    r = http.get(f"{base_url}/api/auth/sso/login", timeout=TIMEOUT, allow_redirects=False)
    body = r.text.lower()
    for leak in ("环境变量", "env", "oidc_client_secret", "casdoor_client"):
        assert leak not in body, f"SSO 报错泄露部署细节：{r.text[:160]}"


@pytest.mark.p2
def test_p01_homepage_first_paint_budget(http, base_url):
    """P-01 首页可接受的基础时延（内网，静态资源）"""
    r = http.get(f"{base_url}/", timeout=TIMEOUT)
    assert r.status_code == 200
    assert r.elapsed.total_seconds() < 1.0, f"首页 HTML 响应 {r.elapsed.total_seconds():.2f}s 偏慢"
    assert len(r.content) < 5 * 1024, "首页 HTML 体积异常（应只有骨架，资源走异步加载）"
