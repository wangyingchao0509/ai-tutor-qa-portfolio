# 数径 AI 学伴 · 接口自动化测试

对应方案：`../数径AI学伴_测试方案.md`
执行报告：`测试执行报告.md`

## 快速开始

```bash
cd shujing_test

# 1) 匿名能跑的部分（无需账号）
SHUJING_RESULT_JSON=/tmp/res.json pytest -q
python make_report.py /tmp/res.json          # 生成 测试执行报告.md

# 2) 拿到账号后补齐登录后用例
SHUJING_TOKEN=<学生token> pytest -q -m needs_token
SHUJING_TOKEN=<admin token> pytest -q -m p0

# 3) 只跑阻断级
pytest -q -m p0
```

## 环境变量

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `SHUJING_BASE_URL` | `http://demo.example.com` | 被测地址，换环境只改这个 |
| `SHUJING_TOKEN` | 空 | 登录后的 JWT；为空时 `needs_token` 用例自动 skip |
| `SHUJING_MODEL` | `litellm_qwen38_27b` | 评测时指定的模型 |
| `SHUJING_RESULT_JSON` | 空 | 结果落盘路径，供 `make_report.py` 生成报告 |

## 目录

| 文件 | 作用 |
| --- | --- |
| `conftest.py` | 装置：动态接口矩阵、结果收集、`--json` 落盘、无 sleep 的时延中位数 |
| `test_a_auth.py` | A 组：登录、鉴权矩阵、参数校验、暴力破解、注册开关 |
| `test_b_security.py` | B 组：CORS、安全头、文档暴露、健康检查泄露、明文传输 |
| `test_c_privileged.py` | C 组：需登录——答案泄露扫描、篡改 `expected`、`verify_expr` 注入、SSRF、上传白名单、越权 |
| `run_eval.py` | AI 专项评测：`guard`（20 条诱导话术 × N 次采样）/ `grading`（金标准一致率） |
| `golden_sample.csv` | 判分金标准模板，5 行样例，替换成教研标注的 100 题即可 |
| `make_report.py` | 把 pytest 结果转成 Markdown 报告（用例号 ↔ 缺陷号映射在此维护） |

## 三条工程约定

1. **断言写期望值，失败 = 被测系统缺陷**。不要为了让用例变绿去改断言——要改就改 `make_report.py` 里的映射表，把用例标成"已知缺陷待修复"。
2. **不使用 `time.sleep`**。需要等待就用 `requests` 的 timeout + 显式重试，时延用 `measure()` 取中位数，避免单次抖动误报。
3. **探测用假 ID**。路径参数一律填 `__nonexistent__`，即使鉴权被绕过也碰不到真实数据。新增用例必须遵守。

## 新增用例的方式

在对应 `test_*.py` 里加函数，命名 `test_<用例号>_<英文描述>`，首行 docstring 写用例号与预期，然后到 `make_report.py` 的 `MAP` 里补一行映射。用例号沿用方案里的编号（A-09、D-01……），这样报告和方案能对上。

接口矩阵不用维护：`api_spec` fixture 每次从 `/openapi.json` 动态生成，产品新增接口后 A-09 自动覆盖。
