#!/usr/bin/env bash
# Daily TikTok marketing pipeline: discovery sweep -> verification -> history snapshot -> XLSX report.
set -euo pipefail
cd "$(dirname "$0")/.."

PY=.venv/bin/python
[ -x "$PY" ] || PY=python3

mkdir -p data/history data/logs

"$PY" -m tiktok_marketing.discovery \
  --categories all \
  --pages 4 \
  --out data/trending.json

"$PY" -m tiktok_marketing.verify \
  --input data/trending.json \
  --sample 10 \
  --top 5

"$PY" -m tiktok_marketing.history \
  --snapshot data/trending.json

"$PY" -m tiktok_marketing.report \
  --input data/trending.json \
  --creators data/creators.csv \
  --diff data/history/latest_diff.json \
  --out data/reports/marketing_report.xlsx

echo "Outputs:"
echo "  data/trending.json"
echo "  data/trending.csv"
echo "  data/verification.json"
echo "  data/history/latest_diff.json"
echo "  data/reports/marketing_report.xlsx"
