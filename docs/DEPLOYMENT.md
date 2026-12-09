# Deployment (Docker Compose)

Run the TikTok marketing API and its Postgres database with Docker Compose.
The `pipeline` service (collection runs) is opt-in via the `tools` profile.

## Prerequisites

- Docker Engine with the Docker Compose plugin (`docker compose version`).
- For collection runs (the `pipeline` service): a server with an **Indonesian IP
  address** — TikTok serves the Indonesian feed based on the network location,
  not any configuration setting. The API alone has no such requirement.

## Setup

```bash
# 1. Local config
cp .env.example .env

# 2. Edit .env — in production these two are MANDATORY:
#    POSTGRES_PASSWORD  database password (the default "postgres" is not acceptable)
#    API_KEY            bearer token required on every API call (empty = no auth)
#    Optional: POSTGRES_DB, POSTGRES_USER, API_PORT, CORS_ORIGINS,
#              TT_DELAY, ALERT_WEBHOOK_URL

# 3. Writable host directory for collector/report/backup output
mkdir -p data
cp config/creators.example.txt data/creators.txt   # replace with your creators
```

## Start

```bash
docker compose up -d --build
```

This starts:

- `db` — Postgres 18, data in the named volume `pgdata`. Port 5432 is **not**
  published; only the other services reach it over the compose network.
- `migrate` — a one-shot job (same image as `api`) that applies `db/schema.sql`
  to the database as soon as `db` is healthy, then exits. The API does not
  start until it has succeeded, so the schema is always in place before the
  API serves a request.
- `api` — the FastAPI app, built from the repo Dockerfile, on
  `${API_PORT:-8000}`. It waits for `db` to report healthy and for `migrate`
  to complete successfully before starting.

### Health check

```bash
curl -fsS http://127.0.0.1:${API_PORT:-8000}/health
```

The endpoint answers without auth and reports database connectivity.

## First data load

The `migrate` service applies `db/schema.sql` automatically on every
`docker compose up`, so the first `up` already yields a healthy API against a
valid schema — no manual migration step and no need to run the pipeline first.
The loader still applies the schema idempotently on each run, so refreshing an
existing database stays safe.

```bash
docker compose --profile tools run --rm pipeline
```

This runs `scripts/run_daily.sh` (discovery → creator profiles → verification →
history snapshot → XLSX report → Postgres load) with `./data` mounted at
`/app/data`, so all outputs appear in the host `data/` directory. The profiles
step samples up to 100 posts per creator (a 150-post hard ceiling via
`MAX_PAGES`; full history is not collected) and merges the manual
`data/creators.txt` seed list with the day's top 20 trending-video authors —
carousel/image posts come from those creators' profiles, not from a native
photo/carousel trending feed. Run it again any time to refresh, e.g. from cron:

```
0 6 * * * cd /path/to/tiktok-marketing && docker compose --profile tools run --rm pipeline
```

Scheduling options are described in `docs/SCHEDULING.md`. Note that collection
still requires the Indonesian IP; a non-Indonesian server will collect the wrong
regional feed.

## Operations

```bash
docker compose logs -f api        # API logs
docker compose logs -f db         # database logs
docker compose ps                 # service status
docker compose down               # stop (keeps the pgdata volume)
docker compose down -v            # stop AND delete the database volume — destructive
```

### TLS / reverse proxy

The API serves plain HTTP on port 8000 inside the compose network. Put a
reverse proxy (nginx, Caddy, Traefik) in front for TLS termination and forward
to `127.0.0.1:${API_PORT:-8000}`. Restrict exposure:

- Firewall the API port so only the proxy (or trusted hosts) can reach it.
- Firewall 5432 — it is not published, but also enforce this at the host level
  if you ever add a port mapping.
- Keep `API_KEY` set: every endpoint except `/health` requires the bearer
  token when it is configured.

### Backups

Database backups written by `scripts/backup_db.sh` land in `data/backups`
(the host `./data` directory), alongside collector output in `data/history`,
`data/logs`, and `data/reports`. Back up `data/` and the `pgdata` volume
(`docker run --rm -v tiktok-marketing_pgdata:/data -v "$PWD":/backup alpine
tar czf /backup/pgdata.tar.gz -C /data .`).

## Warning

These are public repository docs: they must never contain passwords, API keys,
server hostnames, or IPs. All secrets live only in the untracked `.env`.
