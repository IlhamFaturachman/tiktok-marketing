# Operations Guide

Related runbooks: [DEPLOYMENT.md](DEPLOYMENT.md) (Docker stack),
[SCHEDULING.md](SCHEDULING.md) (launchd/systemd/cron), and
[BACKUP.md](BACKUP.md) (dumps, checksums, restore).

## Environments

### Local dev: Postgres 18 on this machine

The dev cluster runs at `127.0.0.1:5433`, user `postgres`, trust auth (no
password). Databases: `tiktok_marketing` (dev) and `tiktok_marketing_test`
(pytest).

```bash
# Init a fresh cluster (first time only); -p fixes the port at 5433
initdb -D /usr/local/var/postgres18 -U postgres
echo "port = 5433" >> /usr/local/var/postgres18/postgresql.conf

# Start / stop / status
pg_ctl -D /usr/local/var/postgres18 -l /usr/local/var/postgres18.log -o "-p 5433" start
pg_ctl -D /usr/local/var/postgres18 status
pg_ctl -D /usr/local/var/postgres18 stop

# Create the databases
createdb -p 5433 -U postgres tiktok_marketing
createdb -p 5433 -U postgres tiktok_marketing_test
```

Point the tools at it via `.env` (copy `.env.example` and adjust; trust auth,
so no password in the DSN):

```bash
DATABASE_URL=postgresql://postgres@127.0.0.1:5433/tiktok_marketing
TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:5433/tiktok_marketing_test
```

### Managed Postgres for the team

Use any managed Postgres 16+ for shared data. Put the connection string in
`DATABASE_URL`; the loader and API read it. Provision a second database (or
schema) for tests and set `TEST_DATABASE_URL` accordingly. Use TLS and a real
password (`postgresql://user:pass@host:5432/db?sslmode=require`).

## Bootstrap and load

```bash
# Create tables (idempotent; rerunnable)
./scripts/bootstrap_db.sh

# Full daily pipeline: discovery -> creator profiles (manual seed list plus
#   the top 20 trending-video authors, up to 100 posts/creator with a 150-post
#   hard ceiling; carousel/image posts come from creator profiles, not a
#   photo trending feed) -> verify -> history -> report -> loader
./scripts/run_daily.sh

# Loader only, from existing pipeline outputs
make db-load
# or
.venv/bin/python -m tiktok_marketing.loader \
  --input data/trending.json \
  --creators data/creators.csv \
  --posts data/creators_posts.csv \
  --diff data/history/latest_diff.json \
  --verification data/verification.json
```

The loader is idempotent: rerunning against the same inputs overwrites rows by
primary key instead of duplicating them.

## Scheduling (cron)

Every day at 07:00, logging to a file, alerting via webhook on failure:

```cron
0 7 * * * cd /path/to/tiktok-marketing && ./scripts/run_daily.sh >> data/logs/cron.log 2>&1
```

`run_daily.sh` sources `.env` first, so `DATABASE_URL`, `TT_DELAY`, and
`ALERT_WEBHOOK_URL` set there apply to the run.

## Rate limit: `--delay` floor

Every collector rejects a `--delay` below **2.5 seconds** (`TT_DELAY` sets the
default), and `discovery` also sleeps between categories, not only between
pages of one category. Do not lower it: the floor is the difference between a
working sweep and a CAPTCHA or an empty feed. A CAPTCHA is terminal for that
URL — never retry it.

## Backups

```bash
# Full logical backup of the dev database
pg_dump -p 5433 -U postgres -Fc tiktok_marketing > backups/tiktok_marketing_$(date +%Y%m%d).dump

# Restore
pg_restore -p 5433 -U postgres --clean --if-exists -d tiktok_marketing backups/tiktok_marketing_YYYYMMDD.dump
```

For managed Postgres use the provider's snapshots in addition; `pg_dump` output
is the portable copy.

## Retention

- `data/history/` keeps the last N snapshot/diff JSON pairs (the history tool
  rotates old files; `--keep` controls how many).
- `data/` holds scraped personal data and deliverables: **never commit it**,
  and delete old reports/CSVs when a campaign ends (see `docs/COMPLIANCE.md`).
- Postgres grows monotonically with every snapshot. Re-ingesting a snapshot
  replaces its rows; drop `snapshots`/`trending_items` rows older than the
  retention window you decide on if the database gets large.

## Alert webhook

Set `ALERT_WEBHOOK_URL` in `.env` to a webhook that accepts a JSON body of
`{"text": "..."}` (Slack-compatible). When any pipeline step fails, the `ERR`
trap in `run_daily.sh` appends a timestamped line to `data/logs/errors.log`
and POSTs the failure to the webhook (best effort — a failed notification
never masks the original error). Leave it blank to disable.

## CRITICAL: Indonesian IP required

**The TikTok feed is IP-region-aware. All scraping must run on an Indonesian
IP.** There is no locale parameter that changes the feed region — running the
collectors from another region silently returns a different, wrong feed (or
blocked/empty responses). Verify egress IP before every scheduled run; a VPN
or an Indonesian host is the only reliable way.
