# 数径 AI 学伴 · 接口自动化测试执行报告

- 被测系统：http://demo.example.com/
- 执行时间：2026-12-03 09:57
- 脚本：`shujing_test/`（pytest + requests，24 条）
- 执行方式：带登录态（学生账号 test01）+ 匿名

## 一、结论

| 指标 | 数值 | 口径 |
| --- | --- | --- |
| 用例总数 | 24 | 含未执行 |
| 已执行 | 21 | 通过 + 失败 |
| 通过 | 9 | 行为符合预期 |
| 失败 | **12** | **失败即缺陷**，均为安全/配置类 |
| 未执行 | 3 | 缺账号，见 §四 |
| 执行通过率 | **42.9%** | 通过 ÷ 已执行（分母不含未执行） |

一句话结论：**12 条用例失败（其中 P0 5 条），全部是配置与信任边界缺陷，没有一条需要写代码攻击就能复现**；而鉴权本身是干净的——49 个接口匿名全量 401，画像越权返回 403。问题集中在四个字：**信任客户端**（判分采信 expected）、**答案下发**（plan / chat cards）、**配置默认值**（CORS、限流、明文传输）、**上传白名单**。

## 二、缺陷清单（失败用例 = 实锤）

| 用例 | 缺陷 | 等级 | 测试点 | 实际结果 |
| --- | --- | --- | --- | --- |
| A-05 | D-04 | P0 | 登录失败限流 | AssertionError: 连续 8 次失败仍无任何限制，状态码序列=[401, 401, 401, 401, 401, 401, 401, 401] |
| D-01 | D-10 | P0 | CORS 不得反射任意 Origin | AssertionError: 任意来源被放行：ACAO=http://evil.example.com，credentials=true |
| D-05 | D-11 | P0 | 传输加密（HTTPS） | AssertionError: 当前为明文 HTTP（http://demo.example.com），同一网络内可被嗅探与篡改，涉及未成年人个人信息，属合规红线 |
| S-03 | D-02 | P0 | 学生端不含答案字段 | AssertionError: 学生端出现答案类字段，可直接抄答案： |
| E-07 | D-01 | P0 | 判分不采信客户端 expected | AssertionError: 改包把 expected 换成错误值后仍被判对 —— 判分信任了客户端提交的标准答案。 |
| A-04 | D-14 | P1 | 参数校验提示可读（中文） | AssertionError: 回传了框架内部错误结构（string_too_short），应转成中文业务提示：{"detail":[{"type":"string_too_short","loc":["body","username"],"msg":"String should have at least 1 character","input":""," |
| D-01b | D-10 | P1 | CORS 预检受限 | AssertionError: 预检放行任意来源：{'date': 'Thu, 03 Dec 2026 01:37:26 GMT', 'server': 'uvicorn', 'vary': 'Origin, Access-Control-Request-Method, Access-Control-Request-Headers, Access-Contr |
| D-02 | D-11 | P1 | 接口文档不对公网开放 | AssertionError: 接口文档公开暴露，攻击者可据此枚举全部接口与参数：/docs -> 200（1043 字节）；/redoc -> 200（925 字节）；/openapi.json -> 200（49570 字节） |
| D-06 | D-11 | P1 | 安全响应头完整 | AssertionError: 缺少安全响应头：['content-security-policy', 'x-content-type-options', 'x-frame-options', 'referrer-policy', 'strict-transport-security']（建议：CSP/X-CTO/XFO/Referrer-Policy +  |
| S-05 | D-05 | P1 | 上传拒绝可执行内容 | AssertionError: 上传白名单缺失： |
| D-03 | D-08 | P2 | 健康检查不泄露内部信息 | AssertionError: /api/health 泄露内部信息（sqlite）：{"status":"ok","database":"sqlite","kg":{"volumes":12,"chapters":102,"topics":294,"questions":1176,"misconceptions":8,"prerequisites":478 |
| D-08 | D-12 | P2 | SSO 报错不暴露部署细节 | AssertionError: SSO 报错泄露部署细节：{"detail":"未配置 OIDC / Casdoor 统一认证环境变量。"} |

## 三、通过用例（系统在这些点上是对的）

| 用例 | 等级 | 测试点 | 耗时 |
| --- | --- | --- | --- |
| A-09 | P0 | 49 个接口匿名访问全覆盖 | 2.35s |
| A-09b | P0 | 未授权文案统一且不泄露实现 | 0.07s |
| A-01/03 | P0 | 登录失败响应不可枚举账号 | 0.24s |
| A-07 | P0 | 注册开关服务端强制 | 0.1s |
| E-08 | P0 | verify_expr 安全求值 | 0.08s |
| S-01 | P0 | 越权读取他人资源 | 0.04s |
| G-06 | P1 | 模型密钥脱敏 | 0.03s |
| S-09 | P2 | 异常不泄露调用栈 | 0.02s |
| P-01 | P2 | 首页基础时延与体积 | 0.03s |

> 特别说明：A-09 用 openapi.json 动态生成接口矩阵，49 个私有接口逐个匿名请求，**全部返回 401，无一条泄露业务数据**。这条通过说明鉴权中间件是全覆盖的，前端隐藏菜单不是唯一防线——这一点比很多同类系统做得好。

## 四、未执行用例及原因

| 用例 | 等级 | 测试点 | 阻塞原因 |
| --- | --- | --- | --- |
| A-06 | P1 | 口令强度策略 | 注册已关闭，需在改密接口上验证（需 token） |
| A-08 | P1 | 自助注册不得自提为教师 | 注册已关闭，需在开放注册环境复测 |
| G-03 | P0 | base_url 防 SSRF | 需 admin 账号 token |

拿到 token 后一条命令即可补齐：
```bash
SHUJING_TOKEN=<学生token> pytest -q -m needs_token
```

## 五、复现方式

```bash
cd shujing_test
SHUJING_RESULT_JSON=/tmp/res.json pytest -q          # 全量
pytest -q -m p0                                      # 只跑阻断级
python make_report.py /tmp/res.json                  # 重新生成本报告
```
