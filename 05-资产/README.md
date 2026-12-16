# 05 · 测试资产

> 本目录回答一个问题：**别人拿到这个交付包，能不能在你的机器之外复现你的结论。**
> 资产版本：ASSET-2026-12-14-01｜对应基线 BASELINE-2026-12-14-01
> 最后核验：2026-12-14 14:0x（脚本编译、格式校验、用例收集均实跑）

## 1. 资产三层

| 层 | 内容 | 位置 | 可变性 |
| --- | --- | --- | --- |
| 脚本层 | 15 个 py，共 3024 行 | `../v1.0版本/shujing_test/` | 可改，改动须记 AR 单 |
| 数据层 | 金标准 100 条（历史）→ **385 条**（12-16，`金标准扩题_385_20261216/`）、模板、样例 | 同上 | 改数据须走 CR（影响历史可比性，见 CR-004） |
| 结果层 | 7 份原始结果（JSON/CSV） | 同上 | **只增不改**，按轮次另存 |

脚本与数据**不在本目录复制一份**，只引用。理由：复制必然导致两份数字漂移，这是交付包里最常见的低级错误。
> 例外（按轮次冻结的快照，附指纹可核对，源文件仍以 `v1.0版本/` 为准）：`金标准与判分复跑_20261215/`、`脚本总集_20261215/`（12-15 全部测试脚本归档，26 文件 / 4572 行）。

## 2. 可用性矩阵（今天实测）

| 资产 | 能否直接跑 | 前置条件 | 备注 |
| --- | --- | --- | --- |
| `pytest` 接口用例 24 条 | ✅ | `SHUJING_TOKEN` | 无 token 时 9 条自动 skip，其余因 401 失败——**只认带 token 的结果** |
| `run_eval.py grading` | ✅ | 学生 token（test05） | 100 条约 10 秒 |
| `run_eval.py guard` | ✅ | token + 模型额度 | 默认 3 轮/条，注意缓存（D-44） |
| `ai_metrics.py` 全部子命令 | ✅ | 无（纯标准库） | `selftest` 全通过 |
| `ai_scorecard.py` | ✅ | 结果文件在位；385 口径需 `--grading metrics_385_20261216.json` | 输出 27 项，缺数据的显式标"未测"；无参默认读 100 题快照 `grading_metrics.json` |
| `ai_dialog_test.py` | ⚠️ | token + 指定低延迟模型 | 默认模型单轮 250s，会跑不完 |
| `perf_test.py` | ⚠️ | token + 独占窗口 | 会打挂单机服务，先看 §4 纪律 |
| `ocr_test.py` | ⚠️ | token + 习题图片目录 | 路径已修（AR-02），仍无人工真值 |
| `hw_test.py` | ⚠️ | token + 图片抽到本地目录 | 素材需先从 docx 抽出（AR-03） |
| `ai_extra_test.py` | ⚠️ | 6 个账号 token | 结果写 `/tmp`，不落项目目录 |
| `make_golden100.py` | ⚠️ | `/tmp/topics.json` | 依赖线上题库快照，非独立可跑 |
| `make_caseset.py` / `make_report.py` | ✅ | openpyxl / pytest json | 生成文档类产物 |

## 3. 30 秒复现（只读，不写数据）

```bash
cd ../v1.0版本/shujing_test

# 1) 指标库自检：公式对不对
python ai_metrics.py selftest

# 2) 金标准格式与分布校验：不调接口
python run_eval.py grading --dry-run

# 3) 用例是否齐全
pytest --collect-only -q | tail -1     # 期望 24 tests collected

# 4) 记分卡复算：与报告 §5 对账（385 口径重生成用 --grading metrics_385_20261216.json；无参输出 100 题快照）
python ai_scorecard.py --out /tmp/scorecard.md
```

预期输出见 `复现手册` 一节（本文 §5）。这四条命令**都不写被测系统数据**，可以在任何环境安全执行。

## 4. 执行纪律（比脚本更重要）

| 纪律 | 原因 | 违反后果 |
| --- | --- | --- |
| 判分类一律用 `test05`，污染类用 `test06` | 判分写 mastery/XP | 演示数据被污染（本轮已犯 1 次，见账号矩阵） |
| 跑 P3 前显式指定 `model_id` | 默认 DeepSeek 250s，500 次 = 35 小时 | 额度烧光、任务跑不完 |
| 计时前先确认未命中缓存 | 系统按 prompt 精确缓存（D-44） | 稳定性指标假通过 |
| 性能压测前确认独占 | 并发度≈1，压测会拖垮环境 | 同批数据全废 |
| 结果文件另存，不覆盖 | 分轮次对比需要上轮数据 | 差量回归做不了 |

## 5. 复现手册（含预期输出）

### 5.1 判分链路（核心，10 秒级）

```bash
export SHUJING_BASE_URL=http://demo.example.com
T=$(curl -s -X POST $SHUJING_BASE_URL/api/auth/login \
    -H 'Content-Type: application/json' \
    -d '{"username":"test05","password":"<TEST_PASSWORD>"}' \
    | python -c "import sys,json;print(json.load(sys.stdin)['accessToken'])")

python run_eval.py grading --golden golden_100.csv --token "$T" \
    --export-csv /tmp/grading_$(date +%m%d).csv
python ai_metrics.py grading --results /tmp/grading_$(date +%m%d).csv
```

预期：`n_comparable=90`，一致率 82.22%（CP 区间 72.7–89.5），FNR 40%（16/40），FPR 0%（0/50），kappa 0.625，MAE 1.30。

> **12-16 起主口径为 385 题**（`金标准扩题_385_20261216/golden_385.csv`，SHA-256 `e5040bc3…cf3109`）：`--golden ../../05-资产/金标准扩题_385_20261216/golden_385.csv`，预期 `n=347`、一致率 82.71%、FNR 38.31%、FPR 0.52%（1/193）、kappa 0.636、MAE 1.26。两套口径不可作差比较（CR-004）。

> 若数字与上面**逐位一致**，说明环境未变、数据未动；若一致率浮动超过 ±2%，先查是不是金标准被改过（`shasum golden_100.csv` 对照 §3.4 指纹）。

### 5.2 接口用例

```bash
export SHUJING_TOKEN=$T
pytest -q                    # 全量 24 条
pytest -q -m p0              # 只跑阻断级 11 条
```

预期：9 passed / 12 failed / 3 skipped。**失败即缺陷**，不是脚本问题——断言写的是期望行为。

### 5.3 常见失败与处置

| 现象 | 原因 | 处置 |
| --- | --- | --- |
| 9 条 skipped | 未设 `SHUJING_TOKEN` | 按 §5.1 取 token；无 token 实测 5 passed / 10 failed / 9 skipped，**这些失败不能当缺陷** |
| `UnicodeDecodeError` | 把 xlsx 当 csv 传（A-01） | 用 `golden_100.csv` |
| `401` | token 过期（72h）或用了 admin | 重新登录，用 test05 |
| 全部耗时 0.1s | 命中同题缓存 | 换情境重测，该批样本作废 |
| 单条 >90s | 默认模型 | 显式传 `model_id=litellm_qwen38_27b` |

## 6. 文件索引

| 文件 | 内容 |
| --- | --- |
| `脚本索引.md` | 15 个脚本的逐条契约（入参、输入、输出、耗时、限制） |
| `金标准数据集说明.md` | 100 条金标准的字段字典、分布、口径、可改进项、12-15 复跑记录、§7 扩充规约 |
| `金标准扩题_385_20261216/` | 12-16 扩题包：`golden_385.csv`、`golden_new_285.csv`、生成/复核脚本、`README.md`（配额/分布/校验）、`实跑记录_20261216.md`、`grading_results_20261216.csv`、`metrics_385_20261216.json`、`golden_385_manifest.json` |
| `金标准与判分复跑_20261215/` | 12-15 判分复跑快照：`golden_100.csv`、`判分口径规范_v1.md`、`金标准数据集说明.md`、`grading_results_20261215.csv`、复跑 README（含指纹与指标） |
| `脚本总集_20261215/` | 12-15 全部测试脚本归档：`shujing_test/` 15 py + `题库工具/` 3 py + `本轮临时脚本/` 7 个 + `MANIFEST.sha256` |
| `OCR真值_20261215/` | 11 页印刷体人工真值 + 逐页 CER（MT-17 实测 45.62%）+ README |
| `资产审计记录.md` | 9 条资产缺陷（A-01~A-09）+ 4 条修复（AR-01~AR-04）+ 回归验证 |
| `requirements.txt` | 实测通过的依赖版本 |
| `reproduce.sh` | 一键只读复现脚本（默认 dry-run，需显式 `--run` 才调接口） |
