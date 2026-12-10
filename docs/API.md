# API Reference

`create_app(dsn=None, api_key=None)` builds the FastAPI app over the Postgres
snapshots database. Every endpoint returns JSON.

The DSN resolves in this order: the `dsn` argument → `DATABASE_URL` env var →
built-in default `postgresql://postgres@127.0.0.1:5432/tiktok_marketing`.

## Running

```bash
# From the installed package (reads DATABASE_URL, API_KEY, CORS_ORIGINS from the environment)
uvicorn tiktok_marketing.api:app --reload

# Or via the console script / Makefile
tiktok-api        # honors HOST / PORT / RELOAD env vars
make api
```

Interactive OpenAPI docs: `http://127.0.0.1:8000/docs` (schema at
`/openapi.json`, ReDoc at `/redoc`). These three routes are **disabled when
`API_KEY` is set** — FastAPI adds them without a dependency, so leaving them on
would expose the schema while every data route returns 401. With auth off (local
development) they are served normally.

## Auth

- If `API_KEY` is set (or the `api_key` argument is passed), every endpoint
  except `/health` requires `Authorization: Bearer <API_KEY>` and answers 401
  otherwise. Without it, auth is off (fine for local development only).
- CORS: origins listed in `CORS_ORIGINS` (comma-separated) are allowed. A
  single `*` enables all origins (credentials disabled in that case); a list
  of explicit origins allows credentials. Unset means no CORS headers.

```bash
curl -H "Authorization: Bearer $API_KEY" http://127.0.0.1:8000/overview
```

## Shared rules

- **Latest snapshot rule:** every snapshot-scoped endpoint reads only the
  snapshot with the greatest `collected_at` (then `loaded_at`), never a union
  across snapshots.
- Pagination varies by endpoint: `/trending`, `/creators`,
  `/creators/{username}/posts`, and `/posts` take both `limit` (default 50 or
  100, clamped to 1–500) and `offset`; `/snapshots` (default 20) and
  `/opportunities` (default 5) take `limit` only; `/categories` takes neither.

## Endpoints

### `GET /health`

Liveness + database connectivity probe. No auth.

Response fields: `status` (`ok`), `database` (`connected`/`unavailable`),
`latest_snapshot`, `collected_at`, `items` (latest snapshot item count),
`creators` (total rows in the `creators` table — note this differs from
`/overview`'s `creator_count`, which counts distinct authors in the latest
snapshot). When Postgres is unreachable, `/health` degrades gracefully: it
answers **503** with `status: "degraded"` and `database: "unavailable"` (probes
use a bounded 2-second connection wait), and it still reports the last snapshot
it could read. Other routes surface database errors as **503** through the
shared `_rows` helper; unexpected application errors are 500.

```bash
curl http://127.0.0.1:8000/health
```

### `GET /overview`

Snapshot summary plus the latest verification payload. 404 when no snapshots
are loaded.

| Field | Notes |
|---|---|
| `snapshot` | latest `snapshot_id` |
| `collected_at` | when the sweep ran |
| `total_items` | items in the snapshot |
| `category_count` | distinct categories (from the summary, or `len(by_category)`) |
| `creator_count` | distinct authors in the latest snapshot's trending items (the `creators` table is a separate profiles sample) |
| `post_types` | `{post_type: count}` from the summary, else aggregated across per-category detail |
| `top_hashtags` | list from the collector summary |
| `top_sounds` | list from the collector summary |
| `verification` | latest verification payload, or `null` |

```bash
curl http://127.0.0.1:8000/overview
```

### `GET /categories`

Per-category rollup over the latest snapshot, ordered by item count. Array of:

| Field | Notes |
|---|---|
| `category` | category slug |
| `items` | item count |
| `median_views` | median `play_count` |
| `total_views` | sum of `play_count` |
| `post_types` | `{video, carousel, image}` counts |

```bash
curl http://127.0.0.1:8000/categories
```

### `GET /trending`

Trending items from the latest snapshot.

| Param | Default | Notes |
|---|---|---|
| `category` | — | exact category slug |
| `post_type` | — | `video`, `carousel`, or `image` |
| `min_views` | — | minimum `play_count` |
| `sort` | `views` | `views`, `engagement`, `save_rate`, `share_rate`, `reach` |
| `limit` | `50` | 1–500 |
| `offset` | `0` | |

Response: `{snapshot, count, items}` where each item is a trending item (see
[Item schemas](#item-schemas)).

```bash
curl "http://127.0.0.1:8000/trending?category=food&min_views=1000000&sort=engagement&limit=10"
```

### `GET /trending/{video_id}`

One trending item from the latest snapshot. 404 when the video is not in it.

```bash
curl http://127.0.0.1:8000/trending/7705233491574951186
```

### `GET /creators`

Creator summaries.

| Param | Default | Notes |
|---|---|---|
| `status` | — | filter by collector status (`ok`, `partial`, `no_public_videos`, `unreachable`) |
| `sort` | `followers` | `followers`, `engagement_rate`, `avg_views` |
| `limit` | `50` | 1–500 |
| `offset` | `0` | |

Response: `{count, items}` where each item is a creator summary (see
[Item schemas](#item-schemas)).

```bash
curl "http://127.0.0.1:8000/creators?sort=engagement_rate&limit=20"
```

### `GET /creators/{username}`

One creator summary. 404 for unknown handles (no `@` prefix).

```bash
curl http://127.0.0.1:8000/creators/somecreator
```

### `GET /creators/{username}/posts`

That creator's sampled posts, newest first. 404 when the creator is unknown.

| Param | Default | Notes |
|---|---|---|
| `post_type` | — | filter by post type |
| `limit` | `100` | 1–500 |
| `offset` | `0` | |

Response: `{username, count, items}` where each item is a creator post (see
[Item schemas](#item-schemas)).

```bash
curl "http://127.0.0.1:8000/creators/somecreator/posts?post_type=video&limit=30"
```

### `GET /posts`

All sampled creator posts.

| Param | Default | Notes |
|---|---|---|
| `username` | — | filter by creator handle |
| `post_type` | — | filter by post type |
| `min_views` | — | minimum views |
| `sort` | `views` | `views`, `engagement`, `save_rate`, `share_rate`, `reach` |
| `limit` | `100` | 1–500 |
| `offset` | `0` | |

Response: `{count, items}` of creator posts.

```bash
curl "http://127.0.0.1:8000/posts?username=somecreator&min_views=50000&limit=10"
```

### `GET /diff/latest`

Most recent snapshot diff. Ordered by `loaded_at` (insert time), not
collection time.

Response fields: `current_snapshot`, `previous_snapshot`,
`current_collected_at`, `previous_collected_at`, `window_hours`, `payload`
(the full new / gainers / dropped buckets). 404 when no diff is loaded.

```bash
curl http://127.0.0.1:8000/diff/latest
```

### `GET /snapshots`

Snapshot index, newest first.

| Param | Default | Notes |
|---|---|---|
| `limit` | `20` | clamped to 1–500 |

Array of: `snapshot_id`, `collected_at`, `item_count`, `loaded_at`.

```bash
curl "http://127.0.0.1:8000/snapshots?limit=5"
```

### `GET /verification/latest`

Most recent verification run by `generated_at`. 404 when none exists.

Response fields: `run_id`, `generated_at`, `input`, `sample_size`, `checked`,
`matched`, `mismatched`, `failed`, `unsupported`, `payload` (per-item
verification detail).

```bash
curl http://127.0.0.1:8000/verification/latest
```

### `GET /opportunities`

Ranked content opportunities derived from the latest snapshot's per-category
detail. 404 when no snapshots are loaded.

| Param | Default | Notes |
|---|---|---|
| `limit` | `5` | max categories, clamped to 1–500 |

Array of: `category`, `median_views`, `best_post_type`, `top_hashtags`,
`top_sounds`, `top_creators`, `example_video_url` (the summary's example, or
the top video's URL for that category), `action` (a suggested move
built from the top signals).

```bash
curl "http://127.0.0.1:8000/opportunities?limit=10"
```

### `GET /coverage`

Static capability/limits matrix (not pipeline freshness): `platforms`,
`post_types`, `metrics` (which counters are real — `reposts: false`),
`features` (which capabilities exist — `keyword_search: false`, etc.), and
`limitations`.

```bash
curl http://127.0.0.1:8000/coverage
```

## Item schemas

### Trending item

`video_id`, `platform`, `category`, `post_type`, `description`, `created_at`,
`author_username`, `author_nickname`, `author_followers`, `play_count`,
`like_count`, `comment_count`, `share_count`, `save_count`, `repost_count`
(always `null`), `total_engagement`, `engagement_rate`, `save_rate`,
`share_rate`, `reach_ratio`, `duration`, `language`, `hashtags`,
`music_id`, `music_title`, `cover_url`, `video_url`, `author_url`.

### Creator summary

`username`, `nickname`, `status`, `followers`, `total_likes`,
`post_count_sampled`, `post_type_counts` (parsed to `{post_type: count}`,
e.g. `{"video": 27, "carousel": 2}`), `avg_views`,
`median_views`, `max_views`, `min_views`, `avg_likes`,
`avg_comments`, `avg_shares`, `avg_saves`, `total_engagement`,
`engagement_rate`, `views_per_follower`, `posts_per_week`,
`days_since_last_post`, `top_hashtags`.

### Creator post

`post_id`, `platform`, `username`, `post_type`, `image_count`, `post_url`,
`author_nickname`, `followers`, `description`, `created_at`, `views`,
`likes`, `comments`, `shares`, `saves`, `reposts` (always `null`),
`total_engagement`, `engagement_rate`, `save_rate`, `share_rate`,
`reach_ratio`, `duration`, `hashtags`, `music_title`.

Metric definitions live in `docs/DATA_CONTRACT.md`.
