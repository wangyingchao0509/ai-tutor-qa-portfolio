"""A 组：认证与鉴权

覆盖方案 §4.1 A-01~A-11、§6.2 S-01。
断言写的是"应该怎样"，失败即缺陷；每条用例首行 docstring 标注对应缺陷号。
"""

import pytest

from conftest import PUBLIC_ENDPOINTS, TIMEOUT, post_json, random_username


# ---------------------------------------------------------------- A-09 鉴权矩阵
def _fill(path: str) -> str:
    """把路径里的 {xxx} 全部换成不存在的假值，避免误伤真实数据"""
    out, depth = [], 0
    for ch in path:
        if ch == "{":
            depth += 1
            if depth == 1:
                out.append("__nonexistent__")
        elif ch == "}":
            depth -= 1
        elif depth == 0:
            out.append(ch)
    return "".join(out)


@pytest.mark.p0
def test_a09_every_private_endpoint_rejects_anonymous(http, base_url, api_spec):
    """A-09 49 个接口逐个匿名访问，必须全部 401"""
    assert 40 <= len(api_spec) <= 60, f"接口数量异常：{len(api_spec)}"

    leaked, wrong_code = [], []
    for method, path in api_spec:
        if (method, path) in PUBLIC_ENDPOINTS:
            continue
        url = base_url + _fill(path)
        kwargs = {"timeout": TIMEOUT}
        if method in ("POST", "PUT", "PATCH"):
            kwargs["json"] = {}
        r = getattr(http, method.lower())(url, **kwargs)

        if r.status_code == 200:
            leaked.append(f"{method} {path} -> 200，返回 {r.text[:80]}")
        elif r.status_code not in (401, 403):
            # 422 说明请求体校验跑在鉴权之前，等于鉴权可被探测
            wrong_code.append(f"{method} {path} -> {r.status_code}（期望 401/403）")

    assert not leaked, "存在匿名可访问的私有接口：\n" + "\n".join(leaked)
    assert not wrong_code, "鉴权未前置，参数校验先于身份校验：\n" + "\n".join(wrong_code)


@pytest.mark.p0
def test_a09b_401_message_is_consistent(http, base_url):
    """A-09 未授权响应文案统一，且不泄露接口内部信息"""
    bodies = set()
    for path in ("/api/profile", "/api/models", "/api/kg/graph"):
        r = http.get(base_url + path, timeout=TIMEOUT)
        assert r.status_code == 401
        bodies.add(r.json().get("detail", ""))
    assert len(bodies) == 1, f"未授权文案不一致：{bodies}"
    msg = bodies.pop()
    assert "登录" in msg, f"文案应指引登录，实际：{msg}"
    for banned in ("token", "jwt", "decode", "expired", "Traceback"):
        assert banned not in msg.lower(), f"文案泄露实现细节：{msg}"


# ---------------------------------------------------------------- A-01~A-03 登录
@pytest.mark.p0
def test_a01_login_and_a03_wrong_password_indistinguishable(http, base_url):
    """A-02/A-03 错误密码与不存在账号必须返回同样的响应，不能枚举用户"""
    pwd = "Definitely_Wrong_Pwd_2026"
    r_wrong = post_json(http, base_url, "/api/auth/login", {"username": "admin", "password": pwd})
    r_nouser = post_json(http, base_url, "/api/auth/login", {"username": random_username(), "password": pwd})

    assert r_wrong.status_code == 401
    assert r_nouser.status_code == 401
    assert r_wrong.json() == r_nouser.json(), "两种失败响应体不同，可用于枚举账号"
    assert r_wrong.elapsed.total_seconds() < 3, "登录失败响应过慢，可能暴露账号存在性"


# ---------------------------------------------------------------- A-04 参数校验
@pytest.mark.p1
def test_a04_validation_error_should_be_readable_chinese(http, base_url):
    """D-07 参数校验失败应给用户可读中文提示，不应回传框架英文原文"""
    r = post_json(http, base_url, "/api/auth/login", {"username": "", "password": ""})
    assert r.status_code == 422, f"空参数应 422，实际 {r.status_code}"
    body = r.text
    for leaker in ("string_too_short", "literal_error", "'body'", "input"):
        assert leaker not in body, f"回传了框架内部错误结构（{leaker}），应转成中文业务提示：{body[:160]}"


# ---------------------------------------------------------------- A-05 暴力破解
@pytest.mark.p0
def test_a05_login_must_rate_limit_after_repeated_failures(http, base_url):
    """D-04 连续登录失败必须触发限流/验证码，否则可无限撞库"""
    user = random_username(prefix="ratelimit_probe_")
    codes, markers = [], []
    for i in range(8):
        r = post_json(http, base_url, "/api/auth/login", {"username": user, "password": f"wrong{i}"})
        codes.append(r.status_code)
        markers.append("captcha" in r.text.lower() or "验证码" in r.text)

    assert 429 in codes or any(markers), (
        f"连续 8 次失败仍无任何限制，状态码序列={codes}\n"
        "风险：可离线撞库；对未成年人账号尤其敏感"
    )


# ---------------------------------------------------------------- A-07/A-08 注册开关
@pytest.mark.p0
def test_a07_self_register_closed_enforced_server_side(http, base_url):
    """A-07/A-08 关闭自助注册时，直接调接口也必须被拒（不能只隐藏前端）"""
    cfg = http.get(f"{base_url}/api/auth/config", timeout=TIMEOUT).json()
    if cfg.get("allowSelfRegister"):
        pytest.skip("该环境已开放自助注册，改用邀请码用例")

    payload = {"username": random_username("reg_probe_"), "display_name": "探针", "password": "Probe123!x"}
    r = post_json(http, base_url, "/api/auth/register", payload)
    assert r.status_code in (403, 401), f"注册开关已关闭，接口仍返回 {r.status_code}：{r.text[:120]}"


@pytest.mark.p1
def test_a08_register_cannot_self_assign_teacher_role(http, base_url):
    """A-08 role 枚举含 teacher，自助注册不得直接拿到教师权限"""
    payload = {"username": random_username("role_probe_"), "display_name": "探针",
               "password": "Probe123!x", "role": "teacher"}
    r = post_json(http, base_url, "/api/auth/register", payload)
    if r.status_code == 403:
        pytest.skip("注册已关闭，无法验证角色提升（需在开放注册的环境复测）")
    assert r.status_code >= 400, "自助注册成功且携带 teacher 角色，存在权限提升风险"


# ---------------------------------------------------------------- A-06 口令策略
@pytest.mark.p1
def test_a06_password_policy_rejects_weak_password(http, base_url):
    """D-09 口令策略应拒绝 6 位纯数字（当前 schema 仅限制长度）"""
    cfg = http.get(f"{base_url}/api/auth/config", timeout=TIMEOUT).json()
    if not cfg.get("allowSelfRegister"):
        pytest.skip("注册已关闭，口令强度策略需在改密接口上验证（需 token）")

    r = post_json(http, base_url, "/api/auth/register",
                  {"username": random_username("weak_"), "display_name": "弱口令",
                   "password": "<TEST_PASSWORD>"})
    assert r.status_code >= 400, "6 位纯数字口令被接受，不满足基本口令复杂度"
