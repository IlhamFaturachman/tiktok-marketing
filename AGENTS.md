# TikTok Marketing Intelligence Toolkit

TikTok-only collectors for marketing work, all running locally over plain HTTPS
with no paid API, no account, no browser, and no third-party service in the
path.

| Collector | Answers | Method | Verified |
|---|---|---|---|
| `tiktok_marketing/discovery.py` | What content is trending right now in category X? | Direct HTTPS to `/api/explore/item_list/`, 30 items per request, fixed `device_id` | 2026-12-08 |
| `tiktok_marketing/profiles.py` | Who is this creator, and what is their engagement? | HTTP creator API `/api/creator/item_list/`; `secUid` bootstrapped by yt-dlp `--flat-playlist` | 2026-12-08 |
| `tiktok_marketing/verify.py` | Does the stored discovery data match live TikTok? | Re-pulls sampled items through yt-dlp and compares counts | 2026-12-08 |

**Cross-platform note:** only TikTok is implemented. Instagram and YouTube
collectors would need separate tooling and their own API access/credentials;
they are not covered here.

## Verified dead - do not waste time on it

Tested live on 2026-12-08 from an Indonesian residential IP:

- `tiktok.com/tag/<tag>` - slider CAPTCHA, no feed in the DOM
- `tiktok.com/search?q=<term>` - slider CAPTCHA on the Video tab
- `tiktok.com/api/search/*` - HTTP 200 with an empty body
- `api16-normal-c-useast1a.tiktokv.com/aweme/v1/*` - HTTP 200, zero-length body
- `TikTokApi` (davidteather 7.3.6) - `status_code: 0`, empty payload
- Hashtag feed through yt-dlp - `No working app info is available`

## Verified working

- `tiktok.com/api/explore/item_list/` - direct HTTPS, no browser; full item payload, 21 categories, region-aware. `count` above 30 returns `statusCode 10201`; repeating the request with the same fixed `device_id` and `X-Bogus=1` returns fresh batches.
- `tiktok.com/api/creator/item_list/` - direct HTTPS, no cookies, no browser; works with `count=15` (`count=30` returns `statusCode 10201`), a fixed `device_id`, and `X-Bogus=1`. Covers every post type: video, carousel, and image posts. `secUid` is bootstrapped per creator via `yt-dlp --flat-playlist` (the top-level `id`).
- `tiktok.com/@<user>` through yt-dlp - per-post views, likes, comments, shares, duration, timestamp, caption

## Install

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
```

Runtime deps: `yt-dlp`, `curl_cffi`, `openpyxl`, `psycopg[binary,pool]`,
`fastapi`, `uvicorn[standard]`.

## Commands

```bash
# Discovery sweep: pure HTTP, no browser. 'all' runs the 20 specific
# categories (the mixed All feed is excluded); results are deduplicated by
# video_id. --pages 4 means up to 4 x 30 items per category.
.venv/bin/python -m tiktok_marketing.discovery --categories all --pages 4 --out data/trending.json

# Single category, faster
.venv/bin/python -m tiktok_marketing.discovery --categories beauty_care,food --pages 4 --out data/trending.json

# Creator engagement report: one CSV row per post plus a per-creator summary.
# Writes data/creators_posts.csv (one row per post, all post types) alongside
# the summary CSV and raw JSON. Follower counts come from the API's
# authorStats.followerCount. The daily pipeline also passes
# --include-trending data/trending.json --max-discovered 20 to add the top 20
# trending-video authors to the manual list. Carousel/image coverage comes
# from those creators' profiles, not from a photo/carousel trending feed.
.venv/bin/python -m tiktok_marketing.profiles --users data/creators.txt --limit 100 --out data/creators.csv

# History snapshot: diff the current sweep against yesterday's stored counts,
# rotate the snapshot, and write data/history/latest_diff.json.
.venv/bin/python -m tiktok_marketing.history --snapshot data/trending.json

# Verification: sample N items (plus the top N by views) from the discovery
# JSON, re-check them live through yt-dlp, and write data/verification.json.
.venv/bin/python -m tiktok_marketing.verify --input data/trending.json --sample 10 --top 5

# Production stack: Postgres 18 + API + one-off pipeline profile.
make up             # docker compose up -d --build
make pipeline       # docker compose --profile tools run --rm pipeline
make backup         # pg_dump + sha256 + retention
make down
```

CI runs ruff and the 66-test pytest suite against a Postgres 18 service on
Python 3.12 and 3.13; see `.github/workflows/ci.yml`.

`latest_diff.json` buckets every tracked video_id:

- **new** - first time seen in a snapshot.
- **gainers** - still present with more views than the previous snapshot.
- **dropped** - absent from the current sample. Absence in a 120-item sample is
  NOT proof of decline: the explore feed is only a sample, and a video can fall
  out of it while still growing.

```bash
# XLSX marketing report from the sweep + creator data + the latest diff.
.venv/bin/python -m tiktok_marketing.report \
  --input data/trending.json \
  --creators data/creators.csv \
  --diff data/history/latest_diff.json \
  --out data/reports/marketing_report.xlsx
```

The report writes 9 sheets, in order: **Read me**, **Overview**, **Content**,
**Categories**, **Creator posts**, **Creators**, **Changes** (new / gainers /
dropped), **Verification**, and **Recommendations**.

## Postgres + API

```bash
# Create tables (idempotent)
make db-init          # scripts/bootstrap_db.sh

# Load pipeline outputs into Postgres (idempotent)
make db-load          # or: tiktok-load
.venv/bin/python -m tiktok_marketing.loader \
  --input data/trending.json \
  --creators data/creators.csv \
  --posts data/creators_posts.csv \
  --diff data/history/latest_diff.json \
  --verification data/verification.json

# Serve the REST API
make api              # or: tiktok-api
.venv/bin/python -m uvicorn tiktok_marketing.api:app --reload
```

Connection settings come from `.env` (`DATABASE_URL`, `TEST_DATABASE_URL`,
`API_KEY`, `CORS_ORIGINS` — copy `.env.example`). Endpoint reference:
`docs/API.md`; schema and metric formulas: `docs/DATA_CONTRACT.md`.

## Daily automation

`scripts/run_daily.sh` runs the full pipeline: sources `.env` if present,
`mkdir -p data/history data/logs data/reports`, the discovery sweep, creator
profiles (the manual `data/creators.txt` list expanded daily with the top 20
trending-video authors via `--include-trending data/trending.json
--max-discovered 20`), verification, the history snapshot, the report, and the
Postgres loader, then echoes every output path. On failure it appends a
timestamped line to `data/logs/errors.log` and POSTs `{"text": "..."}` to
`ALERT_WEBHOOK_URL` when set (best effort).

Profile sampling: `--limit 100` (default) keeps up to 100 posts per creator,
and `MAX_PAGES` enforces a 150-post hard ceiling per creator — full post
history is NOT collected by default.

```bash
./scripts/run_daily.sh

# Crontab: every day at 07:00
0 7 * * * cd /path/to/tiktok-marketing && ./scripts/run_daily.sh >> data/logs/cron.log 2>&1
```

## Validation layers

`tiktok_marketing/verify.py` is the automated data-authenticity layer: it samples discovery
items, re-reads the live TikTok data through yt-dlp, and records per-metric
deltas in `data/verification.json` with a pass/fail verdict per item
(threshold: 5% relative delta, tolerance 10 absolute).

TikTok Creative Center Trends (trends.tiktok.com) is the official free
validation layer - use it to cross-check what discovery surfaces. The TikTok
Research API is not available to commercial users, so it is not an option here.

## Conventions

Raw JSON is the source of truth; CSV is derived from it. A failed transform never
loses the scrape. `tiktok_marketing/discovery.py` writes `data/trending.json` plus a derived
`data/trending.csv` with one row per item; `tiktok_marketing/profiles.py` writes its summary CSV
plus `data/creators_posts.csv` with one row per post.

Discovery CSV fields: `video_id`, `platform`, `video_url`, `category`,
`post_type`, `author_username`, `author_url`, `author_followers`,
`description`, `created_at`, `play_count`, `like_count`, `comment_count`,
`share_count`, `repost_count`, `save_count`, `total_engagement`,
`engagement_rate`, `save_rate`, `share_rate`, `reach_ratio`, `duration`,
`language`, `hashtags`, `music_title`.

Everything is HTTP-only. The feed region comes from the network/IP; there is no
locale setting to steer it. Locale options only change displayed times and
labels, never which feed you get. **Scraping must run on an Indonesian IP** —
see `docs/OPERATIONS.md`.

Engagement rate is interactions over sampled views, never per-follower.

```python
# tiktok_marketing/profiles.py - metrics a media buyer actually quotes
engagement = round((likes + comments + shares + saves) / sampled_views * 100, 2)
views_per_follower = round(statistics.fmean(views) / followers, 2)

# Cadence over the sample window; -1 when the window is under 7 days
# (not extrapolated).
posts_per_week = (N - 1) / span_days * 7
```

**Reposts:** the true repost count is NOT exposed by the creator API. Only
`shareCount` (shares) is available; do not treat it as reposts.

## Boundaries

- **NEVER** commit anything under `data/` - the whole directory is git-ignored; it holds scraped personal data. This includes the deliverables `data/reports/marketing_report.xlsx`, `data/trending.csv`, `data/creators_posts.csv`, and the history snapshots.
- **ALWAYS** keep `--delay` at or above 2.5 seconds.
- **ALWAYS** treat a CAPTCHA as terminal for that URL, not a retry signal.

## Dependencies

| Package | Why |
|---|---|
| `yt-dlp` | secUid bootstrap and live verification sampling; zero dependencies of its own |
| `curl_cffi` | Direct explore/creator API requests and TLS impersonation for yt-dlp |
| `openpyxl` | XLSX export in `tiktok_marketing/report.py` |
| `psycopg[binary,pool]` | Postgres connection pooling for the loader and API |
| `fastapi` + `uvicorn[standard]` | REST API (`tiktok_marketing/api.py`) |

## Config

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | — | Postgres DSN for the loader and API |
| `TEST_DATABASE_URL` | — | Postgres DSN for pytest |
| `API_KEY` | unset | Bearer token for the API; unset = no auth |
| `CORS_ORIGINS` | unset | Comma-separated allowed CORS origins |
| `TT_DELAY` | `2.5` | Seconds between requests; applies to every collector, `--delay` below 2.5 is rejected |
| `TT_LOCALE` | `en-US` | Display locale; labels only |
| `ALERT_WEBHOOK_URL` | unset | Webhook POSTed `{"text": "..."}` on pipeline failure; unset = off |

## Error Handling

Each collector records a per-target status instead of aborting the run:
`ok`, `partial` (post metrics present, follower count missing),
`no_public_videos`, `unreachable`. A failed category in `tiktok_marketing/discovery.py`
prints and continues to the next one.

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `statusCode 10201` from the creator API | `count` too high | Use `count=15`; higher counts are rejected |
| Missing `secUid` | yt-dlp flat extraction failed for that handle | Rerun; if it persists the account may be banned/renamed |
| `No working app info is available` | yt-dlp's TikTok app-info pool exhausted | Update yt-dlp; it ships new app-info values |
| `request failed after 3 attempts` from discovery | Transient TLS or network failure | Raise `--delay`, rerun; a new run uses a new device id |
| `API status 100001` | Feed rejected the request parameters | Rerun; if it persists, the endpoint changed |
| `0 items` from discovery | API returned an error or the network is blocked | Raise `--delay`, change IP, or wait out the block |
| Empty `hashtags` | Extraction omitted tags | Tags are parsed from the caption instead |
