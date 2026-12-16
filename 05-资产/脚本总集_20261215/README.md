# 测试脚本总集（2026-12-15 快照）

> 目的：把本次测试工作用到的**全部脚本**按用途归拢到一处，离线可查阅、可核对。
> 快照时间：2026-12-15（15:20 补入 G-10 脚本）｜对应基线：BASELINE-2026-12-14-01（API v2.1.0）
> 权威源仍为 `v1.0版本/shujing_test/` 与 `v1.0版本/qbank_tools/`；本目录是冻结快照，改动请先改源再重打快照。

## 1. 规模

| 分组 | 目录 | 文件数 | 行数 | 类型 |
| --- | --- | --- | --- | --- |
| 自动化用例 + 评测 + 造数 | `shujing_test/` | 16（15 py + pytest.ini） | 3024 | 原样复制（v1.1，含 AR-01~04 修复） |
| 题库规则工具 | `题库工具/` | 3 py | 763 | 原样复制 |
| 本轮临时脚本（12-15） | `本轮临时脚本/` | 6 py + 1 sh | 785 | 按 12-15 实跑逻辑整理 |
| **合计** | — | **26** | **4572** | — |

其余复现入口不重复复制：`../reproduce.sh`（一键只读复现）、`../requirements.txt`（依赖清单）、`../脚本索引.md`（15 个核心脚本的详细契约）。

## 2. 目录与脚本清单

### 2.1 `shujing_test/` —— 主测试套件（15 py，3024 行）

| 脚本 | 行 | 用途 | 入口 / 子命令 |
| --- | --- | --- | --- |
| `conftest.py` | 140 | pytest 装置、环境变量、登录跳过剩 | 被引用 |
| `test_a_auth.py` | 145 | 认证与鉴权矩阵（8 条） | `pytest` |
| `test_b_security.py` | 110 | 安全暴露面（9 条） | `pytest` |
| `test_c_privileged.py` | 166 | 越权/IDOR/模型配置（7 条，需 token） | `pytest` |
| `run_eval.py` | 285 | 判分评测（金标准 100 条）与防直出 | `grading` / `guard` |
| `ai_metrics.py` | 436 | 指标定义唯一处（一致率/Wilson/CP/κ/MAE） | `selftest`/`size`/`wilson`/`grading` |
| `ai_scorecard.py` | 207 | 26/27 项记分卡聚合 | 无参 |
| `ai_dialog_test.py` | 185 | 对话：流式/上下文/边界 | `stream`/`context`/`boundary` |
| `ai_extra_test.py` | 127 | 额外对比测试（多账号） | 无参 |
| `ocr_test.py` | 166 | 印刷体识别测试（PDF 抽图） | `--pages` `--save` |
| `hw_test.py` | 90 | 手写识别测试（docx 内嵌图） | `--start` `--end` `--merge` |
| `perf_test.py` | 160 | 性能基线 / 并发压测 | `baseline` / `conc` |
| `make_golden100.py` | 241 | 生成金标准 100 条 | 无参 |
| `make_caseset.py` | 421 | 生成用例集 xlsx（含 43 条原始缺陷） | 无参 |
| `make_report.py` | 145 | pytest 结果转 Markdown 报告 | `pytest-json` 路径 |
| `pytest.ini` | — | pytest 配置与 marker 定义 | — |

> 详细契约（入参、产出、耗时、限制、已知坑）见 `../脚本索引.md`，本快照未改动任何断言与指标公式。

### 2.2 `题库工具/` —— 题库与用例文档工具（3 py，763 行）

| 脚本 | 行 | 用途 |
| --- | --- | --- |
| `qbank_check.py` | 356 | 小学数学题库规则校验器（S1/S2/S3 三级缺陷打标） |
| `make_casebook.py` | 272 | 生成《小学数学题库测试用例集》xlsx |
| `make_deliverables.py` | 135 | 从测试方案 md 抽取用例/缺陷表生成 xlsx |

### 2.3 `本轮临时脚本/` —— 2026-12-15 轮（6 py + 1 sh，785 行）

本轮为「admin 解阻塞 + G-07 切默认模型 + 金标准复跑/证据归档」，当时用一次性 heredoc 执行，现整理为可复跑脚本；**逻辑与实跑一致，结果见 `../../02-执行/复测记录_20261215.md` 与 `../../03-缺陷/附件/`**。

| 脚本 | 对应工作 | 写操作 | 依赖 |
| --- | --- | --- | --- |
| `admin_model_checks.py` | G-01/G-02/G-05/G-06/G-09 + G-04（临时模型探测）+ S-14 日志端点探测 | G-04 需 `--allow-write`，创建后立即删除 | 标准库 |
| `g07_switch_default_model.py` | G-07 切默认模型→省略 model_id 对话→`finally` 恢复 | `--yes` 才执行；需 admin/test03 口令环境变量 | 标准库 |
| `export_d39_fn.py` | 从 golden_100 + grading_results 导出 D-39 假阴性 16 条 CSV | 仅写本地文件 | 标准库 |
| `probe_logs_endpoints.py` | S-14：探测 4 个候选日志端点（全 404） | 只读 | 标准库 |
| `g10_model_unavailable_probe.py` | G-10：创建不可达模型→显式指定 model_id 发对话→读降级字段→删除探针模型 | 临时建/删 1 个模型、发 1 次对话；需 `--yes` | 标准库 |
| `ocr_cer_eval.py` | MT-17：读取人工真值与 ocr_results.json，算 raw/norm/bag 三套 CER | 仅读文件、写 CSV | 标准库 |
| `verify_fingerprints.sh` | 复核 D-39 附件及关联文件指纹（6 文件 SHA-256 + MD5 + 行数） | 只读 | `shasum`/`md5` |

**安全约定**：所有口令/token 均从环境变量读取（`SHUJING_ADMIN_PASSWORD`、`SHUJING_TEST_PASSWORD`、`SHUJING_STUDENT_PASSWORD`、`SHUJING_TOKEN`），脚本内**不硬编码**任何口令、token、内网地址值；输出的证据 JSON 不含 `base_url`、`api_key`、对话全文。

**已做的验证**：
- `python -m py_compile` 全部通过；`bash -n` 通过；
- `export_d39_fn.py` 用 `05-资产/金标准与判分复跑_20261215/` 两个输入实测重跑，输出 16 条，SHA-256 与归档附件一致（`9cce3971…d61a3aee`）；
- `g10_model_unavailable_probe.py` 于 2026-12-15 15:17 实跑：HTTP 200 / 30.64s / 降级提示 `modelNotice` 存在，探针模型已删除、状态复原。

## 3. 运行前提

| 项 | 说明 |
| --- | --- |
| Python | 3.9+；`shujing_test/` 依赖 `requests`、`pytest`、`openpyxl`（造数/报告脚本），`题库工具/` 依赖 `openpyxl`；`本轮临时脚本/` 纯标准库 |
| 被测环境 | `SHUJING_BASE_URL`，默认占位地址 `http://demo.example.com`（真实测试环境地址不公开，由使用者通过环境变量指定） |
| 数据文件 | 脚本运行时读取同目录的数据（如 `golden_100.csv`）；本快照仅含脚本，数据请到 `v1.0版本/shujing_test/` 或 `05-资产/金标准与判分复跑_20261215/` 取 |
| 执行顺序建议 | 只读校验（`ai_metrics.py selftest`、`run_eval.py grading --dry-run`、`pytest --collect-only`）→ 判分（test05）→ 对话/识别/性能（先确认独占窗口） |

## 4. 敏感信息与脱敏

- 全量扫描：无 `eyJ...` token、无 admin 口令；**既有测试脚本**（`shujing_test/`）中硬编码的仅有测试账号固定口令占位符 `<TEST_PASSWORD>`（`test01`–`test06`，真实口令不公开）与随机探针口令 `Probe123!x`，不含任何管理员口令。12-15 新增的 `本轮临时脚本/` 全部从环境变量读取口令，不硬编码。
- 真实姓名/学号/内部用户 ID：统一替换为「某学生」/ `<STUDENT_NO>` / `learner_usr_xxxxxxxxxx`；所有脚本均不引用、不访问非测试前缀账号。
- 目标地址：统一以占位域名 `demo.example.com` 表示（默认 `http://demo.example.com`），真实环境通过 `SHUJING_BASE_URL` 覆盖；真实地址见项目方内部基线文档，不在本仓库公开。
- **2026-12-16 脱敏补漏**：12-15 快照入库时有遗漏，本轮已清理并重算 `MANIFEST.sha256`——`shujing_test/` 10 个脚本同步为已脱敏的 `v1.0版本/shujing_test/` 源（IP/口令/姓名/学号/内部 ID 占位化，个人绝对路径改为相对定位），`本轮临时脚本/` 4 个脚本的默认地址改占位域名。

## 5. 与 05-资产 的关系

- 本目录是**按轮次冻结的脚本快照**（与 `金标准与判分复跑_20261215/` 同性质），附 `MANIFEST.sha256` 可逐文件核对。
- `shujing_test/` 中除 `ai_scorecard.py`（本快照为 12-03 的 207 行冻结版；源已按 385 口径更新为 229 行）外，其余 14 个脚本与 `v1.0版本/shujing_test/` 当前版本逐字节一致（2026-12-16 脱敏清理后复核）；后续如修脚本，须先改源、在 `资产审计记录.md` 记 AR 单，再重打快照。
- 复核命令：

```bash
cd 05-资产/脚本总集_20261215
shasum -a 256 -c MANIFEST.sha256
```
