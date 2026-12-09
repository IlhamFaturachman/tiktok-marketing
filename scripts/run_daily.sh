#!/usr/bin/env bash
# Daily TikTok marketing pipeline:
# discovery -> creator profiles -> verification -> history snapshot -> XLSX report -> Postgres load.
set -euo pipefail
cd "$(dirname "$0")/.."

# Local config (DATABASE_URL, TT_DELAY, ALERT_WEBHOOK_URL, ...).
if [ -f .env ]; then
  set -a
  # shellcheck disable=SC1091
  source .env
  set +a
fi

PY=.venv/bin/python
[ -x "$PY" ] || PY=python3

LOG_DIR=data/logs
LOG_FILE="$LOG_DIR/errors.log"
mkdir -p data/history data/logs data/reports

on_error() {
  local exit_code=$1
  local line_no=$2
  local cmd=$3
  local stamp
  stamp="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  {
    echo "[$stamp] run_daily.sh failed: exit=${exit_code} line=${line_no} cmd=${cmd}"
  } >> "$LOG_FILE"

  # Best-effort alert; never mask the original failure.
  if [ -n "${ALERT_WEBHOOK_URL:-}" ]; then
    curl -fsS --max-time 10 -H 'Content-Type: application/json' \
      -d "{\"text\": \"tiktok-marketing daily pipeline FAILED (exit ${exit_code}, line ${line_no}): ${cmd}\"}" \
      "$ALERT_WEBHOOK_URL" >/dev/null 2>&1 || true
  fi
}
trap 'on_error $? $LINENO "$BASH_COMMAND"' ERR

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

if [ ! -f data/creators.txt ]; then
  echo "missing data/creators.txt; copy config/creators.example.txt and edit it" >&2
  exit 1
fi

"$PY" -m tiktok_marketing.profiles \
  --users data/creators.txt \
  --include-trending data/trending.json \
  --max-discovered 20 \
  --limit 100 \
  --out data/creators.csv

"$PY" -m tiktok_marketing.report \
  --input data/trending.json \
  --creators data/creators.csv \
  --diff data/history/latest_diff.json \
  --out data/reports/marketing_report.xlsx

"$PY" -m tiktok_marketing.loader \
  --input data/trending.json \
  --creators data/creators.csv \
  --posts data/creators_posts.csv \
  --diff data/history/latest_diff.json \
  --verification data/verification.json

echo "Outputs:"
echo "  data/trending.json"
echo "  data/trending.csv"
echo "  data/creators.csv"
echo "  data/creators_posts.csv"
echo "  data/verification.json"
echo "  data/history/latest_diff.json"
echo "  data/reports/marketing_report.xlsx"
