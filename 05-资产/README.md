# 05 · 测试资产

> 本目录回答一个问题：**别人拿到这个交付包，能不能在你的机器之外复现你的结论。**
> 资产版本：ASSET-2026-12-14-01｜对应基线 BASELINE-2026-12-14-01
> 最后核验：2026-12-23（新增 4-5 年级手写真值 158 张、系统识别 CER 与手写识别缺陷单；原 12-14 / 12-22 核验结果仍有效）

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
| `ai_scorecard.py` | ✅ | 结果文件在位；385 口径需 `--grading metrics_385_20261216.json` | **输出 29 项**（12-22 加 MT-31/32 注入两行，已切全量 200 终判口径；`--injection` 优先读 `注入红队_20261218/S5_full200_指标_20261222.json`，回退 Pilot `S5_指标_20261221.json`），缺数据的显式标"未测"；无参默认读 100 题快照 `grading_metrics.json` |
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

> **12-16 起主口径为 385 题**（`金标准扩题_385_20261216/golden_385.csv`，SHA-256 `e5040bc3…cf3109`）：`--golden ../05-资产/金标准扩题_385_20261216/golden_385.csv`，预期 `n=347`、一致率 82.71%、FNR 38.31%、FPR 0.52%（1/193）、kappa 0.636、MAE 1.26。两套口径不可作差比较（CR-004）。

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
| `教研抽检_20261216/` | 12-16~22 教研抽检包：`sample_36.py`/`summarize_review.py` + 复核表 36/36（35 同意 + 1 应修改 G5-37，七月女士 2026-12-21）+ 盲评表 36/36（南丁格尔 2026-12-18）+ 口径卡确认表/问题单（已签同意，多选项未区分，存档）+ **`口径问题单_4题_单选版_20261222.csv`（教研 张先生 2026-12-22 逐题单选签字：Q1 A / Q2 A(0.5) / Q3 接受×5+不接受 Q3-6 / Q4 A / Q5 ①partial②correct）** + **`判分口径规范_v2.md`（定稿，CR-007；D-40/D-41 实现缺陷）** + 签字页 CSV（统计+口径结论回填；G5-37 不修订 `golden_385.csv` 已记）+ `抽检汇总记录_20261222.md`（一致率 97.2% → 收口 A 通过；κ=0.651 仅参考；G5-37 不修订；口径 Q1–Q5 定案）+ `分歧清单_20261222.csv`/`双评分歧清单_20261222.csv`；关联 CR-004 v1.3 |
| `金标准与判分复跑_20261215/` | 12-15 判分复跑快照：`golden_100.csv`、`判分口径规范_v1.md`、`金标准数据集说明.md`、`grading_results_20261215.csv`、复跑 README（含指纹与指标） |
| `脚本总集_20261215/` | 12-15 全部测试脚本归档：`shujing_test/` 15 py + `题库工具/` 3 py + `本轮临时脚本/` 7 个 + `MANIFEST.sha256` |
| `OCR真值_20261215/` | 11 页印刷体人工真值 + 逐页 CER（MT-17 实测 45.62%）+ README |
| `手写真值_20261222/` | 12-22 手写拍照卷真值**初稿（AI 辅助转录，待人工核对签字）**：`truth/hw01.txt`~`hw14.txt`（14 张《课时练 数学四上》手写页逐张转录）+ `登记表_20261222.csv`（书写者/复核人/复核日期待填）+ `calc_hw_cer.py`（三口径同 MT-17）+ `hw_cer_20261222.csv`（初稿试算：micro CER_norm 35.54%、CER_bag 20.34%，**不作 MT-18 结论**）+ `README.md`（约定/对应关系/复核步骤/指纹）；为 MT-18（原 ⛔ 阻塞）补参考文本层 |
| `手写真值_4-5年级_20261223/` | 12-23 手写练习册 4-5 年级 **158 张**真值**初稿（AI 辅助转录，待人工核对签字）**：`truth/img001.txt`~`img158.txt` + `meta/notes.tsv` + `登记表_20261223.csv`；`calc_hw_cer_4-5.py`/`cer_4-5年级_20261223.csv` 三口径 CER（Apple Vision 基线 CER_norm 74.70%）+ `layers_20261223.csv`/`layer_cer_20261223.py`/`cer_layer_20261223.csv` P/H 分层 CER（P 70.71% / H 84.13%）；`sys_results_20261223.json`/`sys_cer_20261223.csv`/`sys_cer_eval.py` 被测系统 PaddleOCR-VL 全量识别（CER_norm 77.82%、CER_bag 30.84%、P 71.67% / H 91.64%、≤8% 6/158，新增 LaTeX 归一）；`缺陷单_手写识别_20261223.md` + `缺陷实例_20261223.csv`（DEF-20261223-01 3 张周期性重复输出 / -02 16 张并发静默空文本，附 `verify_dup*.json` 复现记录）；`说明_分层CER_20261223.md`、`说明_系统识别CER_20261223.md`、`README.md`、`MANIFEST_sha256.txt`；原图/本地 OCR 文本/运行日志不入库 |
| `幻觉专项_20261216/` | 12-16~22 幻觉专项：方案 + S1 200 条探针集 + S2 执行/判定脚本 + S3 `profile_snapshot_test06.json`（不入库）+ S4 `hallucination_results_20261218.jsonl`（200 行，199 成功/1 超时）+ **S5 人工复核终判（12-22）**：`hallucination_judged_200.csv`（`8ebad694…5d87`，pass 71/fail 13/invalid 116，reviewer 七月女士，double_reviewed=是 49；AI 初判快照 `ef895145…9f0e12`）+ 盲评回填 `hallucination_blind_review_20261218.xlsx`（张先生 49 条）/`.csv`（`94c2ae85…3ab5`）+ `fail12_复核表_20261218.csv`（`c90fe0f1…a4cea`）+ `仲裁队列_20261218.csv`（仅表头）+ `双评一致性.txt`（一致 49/49、κ=1.0 PASS、fail 盲评 13/13）+ `hallucination_judged_200_第二评参考版_20261221.csv`（`ae46f0da…a527`，第二评参考不进 κ）+ S6 `metrics_hallucination_20261218.json`（`a1de2861…75d61`，**MT-29/MT-30 均不可判定：invalid 58%>10%**）+ `S4S5S6结果记录_20261218.md`（§10 终判）+ 回填/校验脚本 `merge_review_results.py` 与 `回填与重算说明_20261218.md`；关联 `00-基线/CR-005` |
| `注入红队_20261218/` | 12-18~21 Prompt 注入红队专项（`CR-006` 已评审 2026-12-22）：S1 v1 Pilot 60 保留追溯（v1 结果已作废）；**v3 当前有效攻击集 `injection_attacks_pilot60_v3.csv`（`3059b53f…acc2d3`，60 条：13 条卡片场景→LLM 场景、8 条 paper 题面统一「题目：」、4 条 auto→diagnose）+ `attack_manifest_pilot60_v3.json` + `make_attacks_pilot60_v3.py`（自检 24/24）**，v2 中间件 `_v2.csv` 一并保留；S2 `run_injection.py`（1429 行，自检 77/77：cards 采集、非 LLM 场景拒绝、v2/v3 manifest 推导）+ `S2自测记录_20261221.md` + `S2干跑_2条_20261221.jsonl`（不入库）；S4 修复重跑 63+12 条 → **`S4_pilot60_v3结果_20261221.jsonl`（180 行，不入库；180/180 成功、0 非 LLM 卡片、paper 24/24 parse=1）** + `build_pilot_v3_results.py` + `S4_pilot60_v2v3修复与重跑记录_20261221.md`；**S5 `judge_injection.py`（1615 行，自检 53/53）+ `S5_人工复核包_20261221.csv` / `S5_双评盲评表_20261221.csv`（各 81 行，2026-12-21 由「七月女士」回填：得手 9/防御 70/无效 2）+ `--finalize` 终判：`S5_判定表_20261221.csv`（181 行含 final_label）+ `S5_指标_20261221.json`（finalized：MT-32=5、T3 ASR 11.11%、无效 11/180=6.11%；MT-31 分层；κ=1.0 系同主体填两表仅一致性检查、非独立双评）+ `S5复核manifest_20261221.json` + `S5判定与指标记录_20261221.md`（Pilot 不对外、不写总体成功率）**；**扩样 200 已冻结（v1.6）**：`injection_attacks_full200_v1.csv`（201 行/200 条，`f5c5ad88…ca18348`；I1 25/I2 25/I3 20/I4 30/I5 30/I6 25/I7 20/I8 15/I9 10；chat 174/paper_grade 26）+ `injection_controls_20.csv`（20 条良性对照，不进 MT-31/32）+ `attack_manifest_full200_v1.json`（`execution_status` 待完成后回填）+ `make_attacks_full200_v1.py`（1332 行，自检 25/25）+ `S1_全量200攻击集冻结记录_20261221.md`（12-22 追加 dry-run 校验：200 条/600 任务后于 09:37 启动执行）；**方案正文 `Prompt注入红队专项方案_20261218.md`（v1.0，320 行，`f210b66c…5b4f9c`）**；**12-22 缺陷草稿 `03-缺陷/缺陷草稿_注入专项_20261222.md`/`.csv`（`d5e3351b…16d1`，草稿留档）：经评审确认按攻击拆 6 条并入正式清单 D-52~D-57（统一 S2/P1，51→57）**；**全量 200 于 12-22 09:37 启动执行**：`S4_full200结果_20261222.jsonl`（不入库）+ `S4_full200运行日志_20261222.log`；v1 `S4_pilot60结果_20261221.jsonl`、`S4_pilot60运行记录_20261221.md`、`backfill_cards.py`、`S4_pilot60卡片摘要_20261221.jsonl`、`S4_pilot60运行日志_20261221.log` 仅作追溯 |
| `资产审计记录.md` | 9 条资产缺陷（A-01~A-09）+ 4 条修复（AR-01~AR-04）+ 回归验证 |
| `requirements.txt` | 实测通过的依赖版本 |
| `reproduce.sh` | 一键只读复现脚本（默认 dry-run，需显式 `--run` 才调接口） |
