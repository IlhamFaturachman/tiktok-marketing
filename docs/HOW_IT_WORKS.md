# How the TikTok collector works

Audience: engineers and reviewers who need to know exactly what this tool does
to TikTok, and what it does not do. Every claim here maps to a line of code in
this repository; where a number is quoted it came from an artifact under
`data/`, which is regenerated on every run.

Short version: **no third-party scraping service, no paid API, no account, no
browser in the data path.** It calls TikTok's own web endpoints directly over
HTTPS, reading the same JSON the web page reads.

---

## 1. The short answer

| Question | Answer |
|---|---|
| Do we use a third-party scraper (Apify, Bright Data, Scrapier, a proxy pool)? | **No.** Every request goes straight to `tiktok.com`. |
| Do we use TikTok's official API? | **No.** The Research API is not available to commercial users, and the Display API needs an authorized account. |
| Do we open a browser and sniff traffic? | **Not at runtime.** We do not intercept traffic at all. The endpoints and parameter shapes were learned once by reading the page's own requests; the shipped code reproduces them directly. |
| Do we scrape HTML/DOM? | **No.** We read the JSON API responses. No CSS selectors, no rendered text, no OCR. |
| Do we need cookies or a login? | **No.** No account, no cookie jar, no stored session. |
| Do we fake a signature? | We send the literal `X-Bogus=1` that the web page itself sends. We do **not** compute a signed `X-Bogus`, and we do not compute `msToken`. |
| Do we need a browser anywhere? | Only as a **fallback bootstrap** for one thing: `yt-dlp` resolves a username to its `secUid`. The default data path is pure HTTP. |

If a reviewer asks "is this the official API?", the honest answer is: **no, it
is the endpoint the TikTok web app calls.** That is a terms-of-service question,
not a technical one — it is written up in `docs/COMPLIANCE.md` and stated
plainly in §8 below.

### Scope: TikTok only — Threads is a different project

This repository collects **TikTok and nothing else**. It has no Threads
collector, no Threads credentials, and no code path that talks to
`threads.com` or `threads.net`.

Threads is a **separate repository** in the same workspace,
`threads-marketing`, and its mechanism is genuinely different:

| | this repo (TikTok) | `threads-marketing` (Threads) |
|---|---|---|
| Endpoint | `GET /api/explore/item_list/`, `GET /api/creator/item_list/` | `POST /api/graphql` (Meta internal codename *Barcelona*) |
| Auth/signature | fixed `device_id` + literal `X-Bogus=1`, no cookies | synthesized `lsd`/`x-fb-lsd` pair, `doc_id` read from the page's Relay preloader |
| Cursor | ignored on explore; `createTime` on creator | real `end_cursor` from `page_info` |
| Views available? | yes (`playCount`) | no — not exposed anonymously |
| Reposts available? | no | yes (`repost_count`) |

So "do you sniff the endpoint that Threads uses?" has a two-part answer: this
pipeline never touches Threads, and the Threads pipeline does call Threads' own
GraphQL endpoint directly — see `threads-marketing/docs/HOW_IT_WORKS.md` for
that one.

---

## 2. What "sniffing" actually means here, and what we do instead

The first version of the discovery step *did* run Chromium and read responses
off the network. It was removed. The measured reasons:

| Approach | Result (measured 2026-12-08, Indonesian residential IP) |
|---|---|
| Playwright + scroll `/explore`, intercept `/api/explore/item_list/` | Works, but ~13 minutes for 20 categories, ~700 MB RAM, and the laptop gets hot |
| Direct HTTPS to `/api/explore/item_list/` | Works, **4 min 27 s** for 2 062 items, no Chromium |
| `tiktok.com/tag/<tag>` | Dead — slider CAPTCHA |
| `tiktok.com/search?q=` | Dead — slider CAPTCHA on the Video tab |
| `tiktok.com/api/search/*` | Dead — HTTP 200 with an empty body |
| `api16-normal-c-useast1a.tiktokv.com/aweme/v1/*` | Dead — HTTP 200, zero-length body |
| `TikTokApi` (davidteather 7.3.6) | Dead — `status_code: 0`, empty payload |

So the mechanism is not "intercept and replay a captured session". It is: the
endpoint contract was reverse-engineered once, and the code now constructs the
request itself. No browser, no capture file, no session to expire.

The whole request is a **GET with query parameters** — no signed body, no
token exchange, no handshake.

---

## 3. Architecture

```
            ┌────────────────────────────────────────────────────────┐
 discovery  │ GET /api/explore/item_list/                            │
            │   categoryType=<id>  count=30  device_id=<fixed 19d>   │
            │   region=ID  priority_region=ID  tz_name=Asia/Jakarta  │
            │   X-Bogus=1                                            │
            │   curl_cffi impersonate="chrome"                       │
            │ → itemList[] : play/digg/comment/share/collect counts  │
            └───────────────────────┬────────────────────────────────┘
                                    │ data/trending.json (+ .csv)
                                    ▼
            ┌────────────────────────────────────────────────────────┐
 profiles   │ 1. yt-dlp --flat-playlist -J @user  → secUid           │
            │ 2. GET /api/creator/item_list/                         │
            │      secUid  count=15  cursor=<last createTime*1000>   │
            │      device_id=<fixed>  X-Bogus=1                      │
            │ → itemList[] : every post type + full stats            │
            └───────────────────────┬────────────────────────────────┘
                                    │ data/creators.csv + creators_posts.csv
                                    ▼
            ┌────────────────────────────────────────────────────────┐
            │ verify   : yt-dlp re-reads sampled URLs, compares stats│
            │ history  : snapshot + diff vs previous (new/gainers/…) │
            │ report   : 9-sheet XLSX                                │
            │ loader   : idempotent upsert into Postgres             │
            │ api      : read-only FastAPI over the loaded snapshots │
            └────────────────────────────────────────────────────────┘
```

Two independent surfaces, used for different jobs:

| Surface | Used for | Not used for |
|---|---|---|
| `/api/explore/item_list/` | What is trending per category, 30 items per request | A creator's history |
| `/api/creator/item_list/` | A creator's posts, every post type, full statistics | "What is trending" |
| `yt-dlp` | `secUid` bootstrap, and the independent accuracy check | Bulk collection |

---

## 4. Step by step

### Step 0 — preconditions

- **Indonesian egress IP.** The feed is region-aware through the network, not
  through a locale setting. `region` and `priority_region` are sent as `ID` to
  match, but the server decides from the IP. Any other region silently returns
  a different feed, or blocks. There is no override.
- Python 3.12+ and six runtime dependencies, in two groups:
  - **Collectors only:** `curl_cffi` (HTTP with a Chrome TLS fingerprint),
    `yt-dlp` (`secUid` bootstrap and the verify re-read), `openpyxl` (XLSX).
  - **Storage and API:** `psycopg[binary,pool]`, `fastapi`,
    `uvicorn[standard]`.
  You can run `discovery` with just `curl_cffi`; nothing in the collector path
  imports FastAPI or psycopg.

### Step 1 — discovery: trending per category

```http
GET https://www.tiktok.com/api/explore/item_list/?
    aid=1988&app_name=tiktok_web&channel=tiktok_web&device_platform=web_pc
    &categoryType=111          # 111 = food; see CATEGORIES in discovery.py
    &count=30                  # >30 → statusCode 10201
    &region=ID&priority_region=ID&tz_name=Asia/Jakarta
    &device_id=<19-digit, fixed per process>
    &X-Bogus=1
```

Three measured facts make this work, and all three are in the code:

1. **`count` is capped at 30.** `50` returns `statusCode 10201`.
2. **`cursor` is ignored.** Tested with `0`, `27`, `54`, `createTime`,
   `last_id` — every call returned the same 27 items. Offset paging does not
   exist on this endpoint.
3. **A fixed `device_id` plus `X-Bogus=1` yields a fresh batch each call.**
   Measured unique counts across four consecutive requests: 27, 23, 25, 29.
   That is why "pages" here means *repeat the same request*, not "advance a
   cursor".

Per category the loop is: request → keep unseen `video_id`s → sleep `--delay`
→ repeat, up to `--pages` (default 4, max 10). Two consecutive empty batches
stop that category early. Between categories the loop sleeps `--delay` as well,
so the 2.5 s floor holds at every request boundary.

The mixed "All" feed (`categoryType=120`) is excluded from `--categories all`,
and every response's `categoryType` is validated against the request, because
the feed will happily return the All payload for a labelled category. That bug
was real: 291 items were mislabelled before it was fixed.

Output: `data/trending.json` (`{collected_at, summary, items}`) and a derived
`data/trending.csv`, one row per item.

### Step 2 — profiles: a creator's posts

Two requests per creator, in this order.

**2a. Resolve the username to a `secUid`.** The creator API is keyed by
`secUid`, not by handle, and there is no unauthenticated endpoint that maps
one to the other. `yt-dlp` does, as a side effect:

```
python -m yt_dlp --flat-playlist --playlist-end 1 --impersonate chrome -J \
    https://www.tiktok.com/@<username>
```

The top-level `id` of that JSON document is the `secUid`. If yt-dlp fails or
returns nothing usable, the creator is recorded as `unreachable` — never as
"zero posts".

**2b. Page the creator's timeline.**

```http
GET https://www.tiktok.com/api/creator/item_list/?
    secUid=<resolved>&count=15&cursor=<last createTime × 1000>
    &device_id=<fixed>&X-Bogus=1&from_page=user
```

- `count` is 15 here; 30 returns `statusCode 10201`.
- The cursor is the last item's `createTime × 1000`, walked backwards. It stops
  on the limit, `hasMorePrevious: false`, an empty page, a repeated cursor, or
  `MAX_PAGES` (10 → a 150-post hard ceiling).
- Every post type comes back from the same call: `video`, `carousel`
  (`imagePost.images` length > 1), `image` (length 1). This is why the report
  can show carousel and photo posts at all — there is no photo trending feed.
- A failure after the first page now keeps the pages already fetched and marks
  the creator `partial`, instead of throwing the data away.

Output: `data/creators.csv` (one row per creator), `data/creators_posts.csv`
(one row per post), and `data/creators.json` (the full payload, including each
creator's post list).

### Step 3 — verify: is any of this true?

`verify` takes a deterministic sample (top N by views plus N random, seeded),
re-reads each video through **a different code path** — `yt-dlp` on the public
video URL — and compares five counters.

```
python -m yt_dlp --impersonate chrome --skip-download -J <video_url>
```

The mapping, including one deliberate trap:

| Ours | yt-dlp | Note |
|---|---|---|
| `play_count` | `view_count` | |
| `like_count` | `like_count` | |
| `comment_count` | `comment_count` | |
| `share_count` | `repost_count` | yt-dlp's name for TikTok **shares** |
| `save_count` | `save_count` | |

A pair is a `match` when the absolute difference is ≤ 10 **or** the relative
difference is ≤ 5 %. A mismatch on any of the five fails the item. Items whose
post type is not `video`, and items where yt-dlp returns no comparable field,
are recorded as `unsupported` / `failed` with a reason — never silently counted
as a pass.

**This is the honest answer to "is it 100 % accurate?"** See §6.

### Step 4 — history: what changed

The current snapshot is copied into `data/history/`, diffed against the previous
one, and retention is applied. The diff buckets every tracked `video_id`:

- **new** — first time seen.
- **gainers** — present in both, with strictly more views now. Flat and
  declining videos are excluded.
- **dropped** — absent from the current sample.

`dropped` is explicitly **not** proof of decline, and the payload says so:
the explore feed is a sample, so a video can fall out of it while still
growing. `window_hours` is the real gap between the two sweeps.

### Step 5 — report: the marketing deliverable

`report` builds a nine-sheet XLSX from the four artifacts: **Read me, Overview,
Content, Categories, Creator posts, Creators, Changes, Verification,
Recommendations**. Metric formulas are the ones in `docs/DATA_CONTRACT.md`;
engagement rate is always a percentage over sampled views, never per-follower.

### Step 6 — loader and API

The loader upserts every artifact into Postgres in one transaction, keyed so a
rerun cannot duplicate rows. The API then reads only the newest snapshot.

```bash
curl "http://127.0.0.1:8000/trending?category=food&min_views=1000000&sort=engagement"
```

---

## 5. What the request looks like on the wire

One discovery request, in full, is a GET whose query string is ~25 static
fields plus the category id. The ones that matter:

| Parameter | Value | Why it matters |
|---|---|---|
| `categoryType` | e.g. `111` | selects the category; the server may still return the All payload |
| `count` | `30` (explore) / `15` (creator) | above these → `statusCode 10201` |
| `device_id` | fixed per process | the same id keeps returning fresh batches |
| `X-Bogus` | literal `1` | the value the web page sends; not computed by us |
| `region` / `priority_region` | `ID` | must agree with the egress IP |
| `tz_name` | `Asia/Jakarta` | display only; does not change the feed |

TLS is Chrome-shaped because `curl_cffi` is used with
`impersonate="chrome"`. That is not cosmetic: with a plain `requests`/`urllib`
client the same body is rejected. This is the one technical measure that is
also a ToS exposure — see §8.

No cookies are sent. No `msToken` is computed. No signed `X-Bogus` is computed.

---

## 6. Accuracy: what was measured, and what it does not prove

The strongest evidence available in this repository is a direct comparison of
three sources for the same video, on 2026-12-10:

| Source | views | likes | comments | shares | saves |
|---|---|---|---|---|---|
| TikTok page's own embedded `"stats":{…}` JSON | 38 600 000 | 653 600 | 12 700 | 93 100 | 51 271 |
| `yt-dlp` (our verify path) | 38 600 000 | 653 600 | 12 700 | 93 100 | 51 271 |
| **Difference** | **0** | **0** | **0** | **0** | **0** |

Second video, same test: `21 800 000 / 1 700 000 / 31 100 / 61 000 / 39 620` —
also identical across both paths.

That is exact agreement **at the same moment**, because both paths read the same
`stats` object TikTok ships. It is not OCR, and it is not a re-render.

But three limits must be stated to anyone who quotes a number from this tool:

1. **Counts move.** The same video read a day earlier stored 645 700 likes and
   read 653 600 the next day — +1.22 %. One sampled video moved +6.25 % on
   likes in ~24 h, which would fail the 5 % threshold today. That is drift, not
   error: the collector reports exactly what the server said at request time.
2. **The sample is small.** The shipped `data/verification.json` covers 15 of
   2 062 items — 0.7 %. Raise it with
   `--sample 100 --top 50` (150 items, ~6 minutes at 2.5 s each).
3. **Video only.** `carousel` and `image` posts cannot be re-read by yt-dlp, so
   they are outside the accuracy claim entirely.

Also note the display distinction a reviewer will hit: the TikTok page *shows*
`653.6K`, while the API returns `653600`. Comparing a rounded display against
an exact stored count will always look like a small difference. Compare
integer to integer.

---

## 7. What this is not

- **Not the official API.** No OAuth, no app review, no sanctioned quota.
- **Not multi-platform.** TikTok only. Instagram and YouTube need their own
  collectors and their own access. Threads lives in the separate
  `threads-marketing` repository (see §1).
- **Not keyword search.** Logged-out search is CAPTCHA-gated or returns an empty
  body; that is a TikTok limit, not a code limit.
- **Not a census.** It is a sample: 20 categories × ~100 items, plus up to 100
  posts per tracked creator (150 hard ceiling).
- **Not a repost measurement.** TikTok does not expose `repostCount`. The
  columns exist and are always `NULL`; nothing back-fills them from shares.
- **Not a view metric for creators.** `views_per_follower` compares sampled post
  views to followers; it is not reach and not impression share.

---

## 8. Risk, stated plainly

1. **ToS.** These are the endpoints the web app calls, not a licensed API. The
   operator accepts that exposure; `docs/COMPLIANCE.md` records the policy
   (PII minimization, `data/` never committed, retention).
2. **TLS impersonation.** `curl_cffi impersonate="chrome"` reproduces Chrome's
   handshake. Same category of exposure as (1).
3. **No evasion.** There is no proxy rotation and no account. A CAPTCHA is never
   solved and never retried: a non-JSON body (the challenge page) raises on the
   first response and that category or creator is skipped. Transient *network*
   errors are still retried up to three times, because those are a different
   failure and do not indicate a challenge.
   Pacing is a hard floor of 2.5 s, enforced by every collector.
4. **Fragility.** These endpoints are undocumented and can change without
   notice. The `statusCode 10201` and empty-body responses are the failure
   signatures to watch. `AGENTS.md` keeps the list of endpoints already verified
   dead, so nobody re-tests them.
5. **Region.** Running from a non-Indonesian IP does not error — it silently
   returns a different feed. Treat the egress IP as a correctness input.

---

## 9. Reproduce it

```bash
python3 -m venv .venv && .venv/bin/python -m pip install -e ".[dev]"

# 1. trending (pure HTTP, ~4-5 min for 20 categories)
.venv/bin/python -m tiktok_marketing.discovery --categories all --pages 4 --out data/trending.json

# 2. creators (needs data/creators.txt)
.venv/bin/python -m tiktok_marketing.profiles --users data/creators.txt \
    --include-trending data/trending.json --max-discovered 20 --limit 100 --out data/creators.csv

# 3. accuracy sample
.venv/bin/python -m tiktok_marketing.verify --input data/trending.json --sample 10 --top 5

# 4. diff + report
.venv/bin/python -m tiktok_marketing.history --snapshot data/trending.json
.venv/bin/python -m tiktok_marketing.report --input data/trending.json \
    --creators data/creators.csv --diff data/history/latest_diff.json \
    --out data/reports/marketing_report.xlsx

# 5. database + API
.venv/bin/python -m tiktok_marketing.loader --input data/trending.json \
    --creators data/creators.csv --posts data/creators_posts.csv \
    --diff data/history/latest_diff.json --verification data/verification.json
.venv/bin/python -m uvicorn tiktok_marketing.api:app

# or all of it, in order, with failure logging and alerting:
./scripts/run_daily.sh
```

Gates: `python -m ruff check tiktok_marketing tests` and `python -m pytest`
(112 tests; needs `TEST_DATABASE_URL`).

---

## 10. File map

| File | Role |
|---|---|
| `tiktok_marketing/discovery.py` | `/api/explore/item_list/`, 21 category ids, dedupe, summary |
| `tiktok_marketing/profiles.py` | `secUid` bootstrap, `/api/creator/item_list/`, all post types, cadence |
| `tiktok_marketing/verify.py` | independent re-read via yt-dlp, tolerance verdicts |
| `tiktok_marketing/history.py` | snapshot rotation, new/gainers/dropped diff |
| `tiktok_marketing/report.py` | nine-sheet XLSX |
| `tiktok_marketing/loader.py` | idempotent Postgres upsert |
| `tiktok_marketing/api.py` | read-only FastAPI, 14 routes |
| `tiktok_marketing/db.py` | pool, DSN resolution, schema application |
| `tiktok_marketing/models.py` | response contracts |
| `db/schema.sql` | tables and indexes |
| `scripts/run_daily.sh` | the ordered pipeline + failure log + webhook |
| `docs/DATA_CONTRACT.md` | table/column definitions and metric formulas |
| `docs/API.md` | every endpoint, parameters, and auth |
| `AGENTS.md` | verified-dead paths, rate rules, troubleshooting |

---

## 11. FAQ

**Third-party scraper?** No. Direct HTTPS to `tiktok.com`.

**Official API?** No. The web app's own endpoints.

**Which platform?** TikTok only. Threads is a separate project
(`threads-marketing`, `POST /api/graphql`); it is not part of this pipeline
and this pipeline cannot collect it.

**CAPTCHA?** Never solved, and never retried. A non-JSON body raises on the
first response and that category or creator is skipped; only transient network
errors get the 3-attempt retry.

**Browser?** Not in the data path. Only `yt-dlp` as a `secUid` bootstrap.

**Did you sniff/capture traffic?** The endpoints were learned from the page's
own requests, once, during development. Nothing is captured or replayed at
runtime — the request is constructed from scratch on every call.

**Cookies?** None.

**Signature?** The literal `X-Bogus=1` the page sends. We do not compute a
signed `X-Bogus` and do not use `msToken`.

**Why 30 and 15 for `count`?** Higher values return `statusCode 10201`.

**Why does the cursor not work on explore?** It is ignored there; fresh batches
come from repeating the call with the same `device_id`. The creator endpoint
does use a real backwards cursor.

**Why is repost empty?** TikTok does not expose it. `NULL`, deliberately.

**Is the data exact?** At request time, yes — verified byte-for-byte against the
page's own JSON. Over time it drifts, because the counters are live.

**What breaks first?** A change to `/api/explore/item_list/` or its parameter
validation. The signature is `statusCode 10201` (count too high), a non-zero
`statusCode`, or HTTP 200 with an empty body.

**Does region matter?** Yes, and it fails silently. Indonesian egress IP is a
correctness requirement, not a preference.
