# TikTok Marketing Intelligence Toolkit

Two collectors for TikTok marketing work, both running locally with no paid
API, no account, and no third-party service in the path.

| Collector | Answers | Method | Verified |
|---|---|---|---|
| `profiles.py` | Who is this creator, and what is their engagement? | yt-dlp for per-video metrics + rendered profile page for follower counters | 2026-12-08 |
| `discovery.py` | What content is trending right now in category X? | Playwright against `/explore`, capturing `item_list` payloads | 2026-12-08 |

## Verified dead - do not waste time on it

Tested live on 2026-12-08 from an Indonesian residential IP:

- `tiktok.com/tag/<tag>` - slider CAPTCHA, no feed in the DOM
- `tiktok.com/search?q=<term>` - slider CAPTCHA on the Video tab
- `tiktok.com/api/search/*` - HTTP 200 with an empty body
- `api16-normal-c-useast1a.tiktokv.com/aweme/v1/*` - HTTP 200, zero-length body
- `TikTokApi` (davidteather 7.3.6) - `status_code: 0`, empty payload
- Profile video grid over HTTP - `/api/post/item_list/` returns an empty body
- Profile video grid in a browser - CAPTCHA gate on every profile load
- Hashtag feed through yt-dlp - `No working app info is available`

## Verified working

- `tiktok.com/api/explore/item_list/` - full item payload, 21 categories, region-aware
- `tiktok.com/@<user>` through yt-dlp - per-video views, likes, comments, shares, duration, timestamp, caption
- Rendered profile header - follower count, total likes, nickname, bio (survives the grid CAPTCHA)

## Install

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m playwright install chromium
```

## Commands

```bash
# Creator engagement report (CSV + raw JSON)
.venv/bin/python profiles.py --users data/creators.txt --limit 30 --out data/creators.csv

# Discovery sweep: 'all' runs the 20 specific categories (the mixed All
# feed is excluded); results are deduplicated by video_id
.venv/bin/python discovery.py --categories all --scrolls 8 --out data/trending.json

# Single category, faster
.venv/bin/python discovery.py --categories beauty_care,food --scrolls 6 --out data/trending.json
```

## Conventions

Raw JSON is the source of truth; CSV is derived from it. A failed transform never
loses the scrape.

Feed region is decided by the network/IP, not by any setting: `timezone_id`
and `TT_LOCALE` only change displayed times and labels, never which feed
you get.

Engagement rate is interactions over sampled views, never per-follower.

```python
# profiles.py - metrics a media buyer actually quotes
engagement = round((likes + comments + shares + saves) / sampled_views * 100, 2)
views_per_follower = round(statistics.fmean(views) / followers, 2)

# Cadence over the sample window; -1 when the window is under 7 days
# (not extrapolated).
posts_per_week = (N - 1) / span_days * 7
```

## Boundaries

- **NEVER** commit anything under `data/` - the whole directory is git-ignored; it holds scraped personal data.
- **NEVER** run more than one browser context per collector.
- **ALWAYS** keep `--delay` at or above 2.5 seconds.
- **ALWAYS** treat a CAPTCHA as terminal for that URL, not a retry signal.

## Dependencies

| Package | Why |
|---|---|
| `yt-dlp` | Profile feed extraction; zero dependencies of its own |
| `playwright` | Real browser for the `/explore` feed |
| `curl_cffi` | TLS impersonation for yt-dlp's TikTok extractor |

## Config

No secrets required.

| Variable | Default | Purpose |
|---|---|---|
| `TT_DELAY` | `2.5` | Seconds between requests; applies to both collectors, `--delay` below 2.5 is rejected |
| `TT_LOCALE` | `en-US` | Browser locale; applies to both collectors, display only |

## Error Handling

Each collector records a per-target status instead of aborting the run:
`ok`, `partial` (video metrics present, header counters missing),
`no_public_videos`, `unreachable`. A failed category in `discovery.py`
prints and continues to the next one.

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `followers=0` in the CSV | Profile header did not render in time | Raise `--delay`; the header needs ~5s after DOM ready |
| `No working app info is available` | yt-dlp's TikTok app-info pool exhausted | Update yt-dlp; it ships new app-info values |
| `0 items` from discovery | `/explore` gated for this network | Change IP, or wait out the block |
| `chip not found` | Category label changed | Read labels from `webapp.explore.categoryList` in the page blob |
| Empty `hashtags` | yt-dlp flat extraction omits tags | Tags are parsed from the caption instead |
