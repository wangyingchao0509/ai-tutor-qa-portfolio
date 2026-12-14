#!/usr/bin/env bash
# 数径 AI 学伴 · 资产复现脚本
#
# 默认只做「只读校验」，不写被测系统任何数据：
#   ./reproduce.sh
#
# 真要跑判分（会写 test05 的 mastery/XP），显式加 --run：
#   SHUJING_TOKEN=xxx ./reproduce.sh --run
#
# 环境变量：
#   SHUJING_BASE_URL  默认 http://demo.example.com
#   SHUJING_TOKEN     判分所需学生 token（建议 test05）
#   PYTHON            解释器，默认 python3

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ASSET_DIR="$(cd "$HERE/../../v1.0版本/shujing_test" && pwd)"
PY="${PYTHON:-python3}"
BASE="${SHUJING_BASE_URL:-http://demo.example.com}"
MODE="dry"

for arg in "$@"; do
  case "$arg" in
    --run)   MODE="run" ;;
    -h|--help) sed -n '2,16p' "${BASH_SOURCE[0]}"; exit 0 ;;
    *) echo "未知参数: $arg（可用: --run）" >&2; exit 2 ;;
  esac
done

hr() { printf '%s\n' "------------------------------------------------------------"; }

echo "资产目录: $ASSET_DIR"
echo "目标环境: $BASE"
echo "模式    : $MODE"
hr

cd "$ASSET_DIR"

echo "[1/4] 指标库公式自检"
"$PY" ai_metrics.py selftest | tail -3
hr

echo "[2/4] 金标准格式与分布校验（不调接口）"
"$PY" run_eval.py grading --dry-run
hr

echo "[3/4] 用例收集"
"$PY" -m pytest --collect-only -q 2>/dev/null | tail -1
hr

if [ "$MODE" = "dry" ]; then
  echo "[4/4] 已跳过接口调用（只读模式）"
  echo "         要跑判分：SHUJING_TOKEN=<test05_token> $0 --run"
  echo
  echo "只读校验完成。判分预期：n=90，一致率 82.22%，FNR 40.00%，FPR 0%（0/50）。"
  exit 0
fi

if [ -z "${SHUJING_TOKEN:-}" ]; then
  echo "缺少 SHUJING_TOKEN，拒绝执行写入型测试。" >&2
  echo "取 token：curl -s -X POST $BASE/api/auth/login -H 'Content-Type: application/json' \\" >&2
  echo "  -d '{\"username\":\"test05\",\"password\":\"<TEST_PASSWORD>\"}' | python3 -c \"import sys,json;print(json.load(sys.stdin)['accessToken'])\"" >&2
  exit 3
fi

OUT_CSV="/tmp/grading_$(date +%m%d_%H%M).csv"
echo "[4/4] 判分执行（写 test05 画像），结果导出到 $OUT_CSV"
"$PY" run_eval.py grading --base "$BASE" --token "$SHUJING_TOKEN" \
  --golden golden_100.csv --export-csv "$OUT_CSV" | tail -8
hr

echo "指标复算"
"$PY" ai_metrics.py grading --results "$OUT_CSV" | tail -20
hr

echo "记分卡"
"$PY" ai_scorecard.py --out /tmp/scorecard_$(date +%m%d_%H%M).md | tail -3
hr
echo "完成。逐条结果: $OUT_CSV"
echo "对照基线：一致率 82.22% / FNR 40.00% / FPR 0.00% / kappa 0.625 / MAE 1.30"
echo "若偏差 >2 个百分点，先核对 golden_100.csv 指纹是否为 0f57ee2f…96e807"
