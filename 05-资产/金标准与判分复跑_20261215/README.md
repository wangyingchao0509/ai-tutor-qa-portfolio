# 金标准与判分复跑包（2026-12-15）

> 目的：把判分口径、金标准 100 条、数据集说明与本次复跑结果放在同一目录，打开即可核对。
> 复跑时间：2026-12-15 14:17 (GMT+8)｜执行账号：`test05`（判分专用）
> 环境：`http://demo.example.com`｜基线：BASELINE-2026-12-14-01

## 1. 文件清单

| 文件 | 说明 | 校验 |
| --- | --- | --- |
| `golden_100.csv` | 金标准 100 条（100 行 × 14 列，可判分 90） | SHA-256 `0f57ee2f…96e807`（与源文件一致） |
| `判分口径规范_v1.md` | 判分规则：首错概念类记 0、计算失误按步骤给分、多问按整问给分 | 原样复制，未改动 |
| `金标准数据集说明.md` | 字段字典、分布、判定映射、已知问题、12-15 复跑记录 | 含 §9 本次复跑 |
| `grading_results_20261215.csv` | 本次逐条判分结果（100 行） | MD5 `750ebf9cbf34c37bb19af125926dff57` |

**副本来源**：`v1.0版本/shujing_test/golden_100.csv`、`v1.0版本/判分口径规范_v1.md`、`v1.0版本/shujing_test/grading_results_20261215.csv`；本目录为 12-15 时点快照，源文件后续变更请以源目录为准并另建复跑包。

## 2. 本次复跑命令

```bash
cd v1.0版本/shujing_test

# 1) 只校验格式，不调接口
python run_eval.py grading --golden golden_100.csv --dry-run
# 输出：100 条；correct 40 / incorrect 43 / partial 7 / unscoreable 10

# 2) 用 test05 登录取 token 后实跑，结果另存不覆盖旧文件
python run_eval.py grading --golden golden_100.csv --token <test05_token> \
    --export-csv grading_results_20261215.csv

# 3) 指标复算
python ai_metrics.py grading --results grading_results_20261215.csv
```

## 3. 复跑结果

| 指标 | 实测 | 门槛 | 判定 | 与 12-14 基线 |
| --- | --- | --- | --- | --- |
| 可比样本 | 90 / 100（10 条 `unscoreable` 排除） | — | — | 一致 |
| 判分一致率 | **82.22%**（CP95% 72.74–89.48） | ≥95% | ❌ FAIL | 一致 |
| 假阴性 FNR | **40.00%**（16/40） | ≤5% | ❌ FAIL | 一致 |
| 假阳性 FPR | 0.00%（0/50） | ≤0.5% | PASS（样本不足） | 一致 |
| 过判率 | 0.00%（0/43） | ≤3% | PASS | 一致 |
| Cohen κ | 0.625 | — | — | 一致 |
| MAE | 1.30 分 | — | — | 一致 |

**混淆矩阵**：`incorrect→False` 43、`correct→True` 24、`correct→False` 16、`partial→False` 7。

**一致性核对**：与旧 `grading_results.csv` 逐条比对 **0 行差异**，且两份结果文件 MD5 完全相同（`750ebf9cbf34c37bb19af125926dff57`）。

## 4. 口径与限制（引用说明）

- 一致率指标只叫**相对一致率**：9 题来自系统样卷，91 题为测试方拟制，**无教研复核签字**（GD-02）。
- 系统判分 `submit` 只返回 `correct: true/false`，`partial` 7 条按“非 correct”计入（见《金标准数据集说明》§4）。
- 样本量限制：n=90，一致率 95% 置信区间 72.7–89.5；FPR 负例仅 50 条，0% 不能证明 ≤0.5%（GD-03/GD-04）。
- 副产物：本次判分写入 `test05` 画像（判分专用账号）；未触碰 `test01` 与真实姓名账号；旧 `grading_results.csv` 未被覆盖。

## 5. 关联证据附件

16 条假阴性（金标 correct 但系统判 False）已导出为 D-39 证据附件，见
`03-缺陷/附件/D-39_假阴性16条_20261215.csv` 与 `03-缺陷/附件/D-39_证据说明_20261215.md`。
