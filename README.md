# TikTok Marketing Intelligence Toolkit

[![CI](https://github.com/IlhamFaturachman/tiktok-marketing/actions/workflows/ci.yml/badge.svg)](https://github.com/IlhamFaturachman/tiktok-marketing/actions/workflows/ci.yml)

TikTok-only collectors for marketing work, all running locally over plain HTTPS
with no paid API, no account, no browser, and no third-party service in the
path.

**Hard limits:** TikTok only — Instagram and YouTube collectors are not
implemented. True repost counts are NOT exposed by the creator API (only
`shareCount`); keyword/tag search is dead (CAPTCHA or empty payloads, verified
2026-12-08 — see `AGENTS.md`). Scraping must run on an **Indonesian IP**: the
feed is IP-region-aware and there is no locale override (see
`docs/OPERATIONS.md`).

## Install

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
```

Runtime dependencies: `yt-dlp`, `curl_cffi`, `openpyxl` (collectors + report),
`psycopg[binary,pool]` (Postgres), `fastapi` + `uvicorn[standard]` (API).

## Quickstart

### 1. Database

Copy `.env.example` to `.env`, set `DATABASE_URL` (dev cluster: Postgres 18 at
`127.0.0.1:5433`, user `postgres`, trust auth), then create the tables:

```bash
make db-init        # runs scripts/bootstrap_db.sh
```

### 2. Collect

```bash
cp config/creators.example.txt data/creators.txt   # replace with your creators

# Discovery sweep: what is trending right now per category?
.venv/bin/python -m tiktok_marketing.discovery --categories all --pages 4 --out data/trending.json

# Creator engagement: one CSV row per post plus a per-creator summary.
# The daily pipeline additionally expands the list with the top 20
# trending-video authors (from data/trending.json, ranked by total views,
# deduplicated against the manual list); carousel/image coverage comes from
# those creators' profiles, not from a native photo/carousel trending feed.
.venv/bin/python -m tiktok_marketing.profiles --users data/creators.txt --limit 100 --out data/creators.csv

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

Makefile shortcuts: `make discover`, `make profiles`, `make verify`,
`make report`, `make up`, `make pipeline`, `make backup`.

Each collector is also installed as a console script: `tiktok-discover`,
`tiktok-profiles`, `tiktok-history`, `tiktok-verify`, `tiktok-report`.

### 3. Load into Postgres

```bash
make db-load        # or: tiktok-load
# equivalent to:
.venv/bin/python -m tiktok_marketing.loader \
  --input data/trending.json \
  --creators data/creators.csv \
  --posts data/creators_posts.csv \
  --diff data/history/latest_diff.json \
  --verification data/verification.json
```

Idempotent: rerunning overwrites rows keyed by primary key.

### 4. Serve the API

```bash
make api            # or: tiktok-api
# equivalent to:
.venv/bin/python -m uvicorn tiktok_marketing.api:app --reload
```

Interactive docs at `http://127.0.0.1:8000/docs`. Set `API_KEY` in `.env` to
require bearer auth; see `docs/API.md` for every endpoint.

### 5. Production stack (Docker)

```bash
cp .env.example .env          # set POSTGRES_PASSWORD and API_KEY
mkdir -p data
make up                       # docker compose up -d --build
curl http://127.0.0.1:8000/health
make pipeline                 # one-off collection run inside the stack
make backup                   # timestamped custom-format dump
```

Compose runs Postgres 18, the read-only API, and a `tools` profile for the
daily collector. The loader applies `db/schema.sql`; the API does not create
tables. See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) for env, TLS, and firewall
notes, [docs/SCHEDULING.md](docs/SCHEDULING.md) for cron/systemd/launchd, and
[docs/BACKUP.md](docs/BACKUP.md) for restore and retention.

## Full daily pipeline

```bash
./scripts/run_daily.sh
```

Runs discovery → creator profiles → verification → history snapshot → report →
Postgres loader, sources `.env` first, logs failures to `data/logs/errors.log`,
and alerts `ALERT_WEBHOOK_URL` when set. The profiles step merges the manual
`data/creators.txt` seed list with the top 20 trending-video authors from that
day's `data/trending.json` (ranked by total views, deduplicated) using
`--include-trending data/trending.json --max-discovered 20`, and samples up to
100 posts per creator. Carousel/image posts enter the data through those
creators' profiles — there is no native photo/carousel trending feed.

## Outputs

| Path | Produced by |
|---|---|
| `data/trending.json` / `data/trending.csv` | discovery |
| `data/creators.csv` / `data/creators_posts.csv` | profiles |
| `data/verification.json` | verify |
| `data/history/latest_diff.json` | history |
| `data/reports/marketing_report.xlsx` | report |
| Postgres tables (see `docs/DATA_CONTRACT.md`) | loader |

## Layout

```
tiktok_marketing/
  discovery.py   # trending sweep via /api/explore/item_list/
  profiles.py    # creator engagement via /api/creator/item_list/
  verify.py      # live re-check of sampled items (yt-dlp)
  history.py     # snapshot diffing
  report.py      # XLSX export
  loader.py      # Postgres load (snapshots, trending_items, creators, ...)
  api.py         # FastAPI app (create_app)
  config.py      # shared USER_AGENT / DEFAULT_DELAY
  timeutils.py   # timestamp conversion
scripts/
  run_daily.sh   # full pipeline + loader
  bootstrap_db.sh
  backup_db.sh    # pg_dump + checksum + retention
config/
  creators.example.txt  # seed list; copy to data/creators.txt
deploy/          # launchd, systemd, cron templates
Dockerfile
docker-compose.yml
.github/         # CI workflow
docs/            # API.md, DATA_CONTRACT.md, OPERATIONS.md, COMPLIANCE.md,
                 # DEPLOYMENT.md, SCHEDULING.md, BACKUP.md
tests/
```

## Operational notes

- [AGENTS.md](AGENTS.md) — verified-dead endpoints, rate-limit rules, error
  statuses, troubleshooting, full data conventions.
- [docs/DATA_CONTRACT.md](docs/DATA_CONTRACT.md) — tables, columns, snapshot
  semantics, metric formulas.
- [docs/API.md](docs/API.md) — auth, CORS, endpoints, curl examples.
- [docs/OPERATIONS.md](docs/OPERATIONS.md) — local/managed Postgres, bootstrap,
  cron, backups, retention, alert webhook, Indonesian-IP requirement.
- [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) — Docker Compose stack, env, TLS,
  and firewall notes.
- [docs/SCHEDULING.md](docs/SCHEDULING.md) — launchd, systemd timer, and cron.
- [docs/BACKUP.md](docs/BACKUP.md) — pg_dump, checksums, restore, retention.
- [docs/COMPLIANCE.md](docs/COMPLIANCE.md) — ToS risk, PII minimization,
  retention, access control.
