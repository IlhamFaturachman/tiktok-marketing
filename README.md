# TikTok Marketing Intelligence Toolkit

TikTok-only collectors for marketing work, all running locally over plain HTTPS
with no paid API, no account, no browser, and no third-party service in the
path.

**Hard limits:** TikTok only — Instagram and YouTube collectors are not
implemented. True repost counts are NOT exposed by the creator API (only
`shareCount`); keyword/tag search is dead (CAPTCHA or empty payloads, verified
2026-12-08 — see `AGENTS.md`).

## Install

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
```

## Quickstart

```bash
# Discovery sweep: what is trending right now per category?
.venv/bin/python -m tiktok_marketing.discovery --categories all --pages 4 --out data/trending.json

# Creator engagement: one CSV row per post plus a per-creator summary.
.venv/bin/python -m tiktok_marketing.profiles --users data/creators.txt --limit 30 --out data/creators.csv

# History snapshot: diff today's sweep against yesterday's stored counts.
.venv/bin/python -m tiktok_marketing.history --snapshot data/trending.json

# Verification: re-check sampled discovery items live through yt-dlp.
.venv/bin/python -m tiktok_marketing.verify --input data/trending.json --sample 10 --top 5

# XLSX marketing report (9 sheets) from all of the above.
.venv/bin/python -m tiktok_marketing.report \
  --input data/trending.json \
  --creators data/creators.csv \
  --diff data/history/latest_diff.json \
  --out data/reports/marketing_report.xlsx
```

Each module is also installed as a console script: `tiktok-discover`,
`tiktok-profiles`, `tiktok-history`, `tiktok-verify`, `tiktok-report`.

## Full daily pipeline

```bash
./scripts/run_daily.sh
```

## Outputs

| Path | Produced by |
|---|---|
| `data/trending.json` / `data/trending.csv` | discovery |
| `data/creators.csv` / `data/creators_posts.csv` | profiles |
| `data/verification.json` | verify |
| `data/history/latest_diff.json` | history |
| `data/reports/marketing_report.xlsx` | report |

## Layout

```
tiktok_marketing/
  discovery.py   # trending sweep via /api/explore/item_list/
  profiles.py    # creator engagement via /api/creator/item_list/
  verify.py      # live re-check of sampled items (yt-dlp)
  history.py     # snapshot diffing
  report.py      # XLSX export
  config.py      # shared USER_AGENT / DEFAULT_DELAY
  timeutils.py   # timestamp conversion
scripts/run_daily.sh
tests/
```

## Operational notes

See [AGENTS.md](AGENTS.md) for verified-dead endpoints, rate-limit rules
(`--delay` at or above 2.5s), error statuses, troubleshooting, and the
full data conventions.
