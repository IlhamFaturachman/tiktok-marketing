# Data Contract

This document is the single source of truth for the Postgres schema the loader
writes and the API reads. Names are contractual; treat them as stable.

## Conventions

- Every table except `verification_runs` and `trending_items` has a
  `loaded_at timestamptz` column, `DEFAULT now()`, set on insert
  (`verification_runs` identifies its row by `generated_at`, which is
  `UNIQUE`; `trending_items` rows are immutable per `snapshot_id`, and the
  parent `snapshots.loaded_at` records when that batch was written).
- All rate/ratio columns are `numeric` rounded to 2 decimals; percentages are
  stored as percent (e.g. `4.25` = 4.25%).
- `snapshot_id` is the collector's UTC snapshot stamp, e.g.
  `20261208T115654Z` — the same id that names the history snapshot files.
- The loader is **idempotent**: rerunning it against the same inputs overwrites
  rows keyed by their primary keys instead of duplicating them.

## Tables

### `snapshots`

One row per discovery run.

| Column | Type | Notes |
|---|---|---|
| `snapshot_id` | text PK | UTC snapshot stamp, e.g. `20261208T115654Z` |
| `collected_at` | timestamptz | when the sweep ran |
| `item_count` | int | number of items in the sweep |
| `summary` | jsonb | collector summary (per-category counts, etc.) |
| `loaded_at` | timestamptz | insert time, default `now()` |

### `trending_items`

One row per trending video, per snapshot.

| Column | Type | Notes |
|---|---|---|
| `snapshot_id` | text FK → snapshots | part of PK |
| `video_id` | text | TikTok video id, part of PK |
| `platform` | text | always `tiktok` (single-platform toolkit) |
| `category` | text | explore category slug, e.g. `singing_dancing` |
| `post_type` | text | `video`, `carousel`, or `image` |
| `description` | text | caption |
| `created_at` | timestamptz | post publish time |
| `author_username`, `author_nickname` | text | author identity |
| `author_followers` | bigint | author's follower count at collection time |
| `play_count`, `like_count`, `comment_count`, `share_count`, `save_count` | bigint | raw counters |
| `repost_count` | bigint, **nullable** | always NULL — see "Nullable reposts" |
| `total_engagement` | bigint | see formulas |
| `engagement_rate`, `save_rate`, `share_rate` | numeric(8,2) | percent over views |
| `reach_ratio` | numeric(12,2) | views / followers |
| `duration` | int | seconds |
| `language` | text | |
| `hashtags` | text[] | |
| `music_id`, `music_title` | text | |
| `cover_url`, `video_url`, `author_url` | text | |

PK: `(snapshot_id, video_id)`.

### `creators`

One row per creator, per profiles run (latest run wins). The creator set is the
manual `data/creators.txt` seed list merged (deduplicated) with the top 20
trending-video authors from the same snapshot's discovery JSON when the daily
pipeline passes `--include-trending data/trending.json --max-discovered 20`.

| Column | Type | Notes |
|---|---|---|
| `username` | text PK | handle without `@` |
| `nickname` | text | |
| `status` | text | `ok`, `partial`, `no_public_videos`, `unreachable` |
| `followers` | bigint | |
| `total_likes` | bigint | lifetime `heartCount` from the API |
| `post_count_sampled` | int | posts in the sample window |
| `post_type_counts` | text | e.g. `video:24, carousel:6` |
| `avg_views`, `median_views`, `max_views`, `min_views` | bigint | over sampled posts |
| `avg_likes`, `avg_comments`, `avg_shares`, `avg_saves` | bigint | over sampled posts |
| `total_engagement` | bigint | sum over sampled posts |
| `engagement_rate` | numeric(8,2) | percent |
| `views_per_follower` | numeric(12,2) | |
| `posts_per_week` | numeric(8,2) | `-1` when the sample window is under 7 days |
| `days_since_last_post` | int | `-1` when no timestamp exists |
| `top_hashtags` | text | up to 8, comma separated |
| `loaded_at` | timestamptz | |

### `creator_posts`

One row per sampled post. Sampling is bounded: up to 100 posts per creator
(`--limit 100`), with a 150-post hard ceiling enforced by `MAX_PAGES` — full
post history is not collected. Carousel/image rows come from the creators'
own profile timelines (the creator API covers every post type); there is no
native photo/carousel trending feed.

| Column | Type | Notes |
|---|---|---|
| `post_id` | text PK | |
| `platform` | text | always `tiktok` |
| `username` | text | creator handle |
| `post_type` | text | `video`, `carousel`, or `image` |
| `image_count` | int | carousel size |
| `post_url` | text | |
| `author_nickname` | text | |
| `followers` | bigint | at collection time |
| `description` | text | truncated to 200 chars by the collector |
| `created_at` | timestamptz | |
| `views`, `likes`, `comments`, `shares`, `saves` | bigint | raw counters |
| `reposts` | bigint, **nullable** | always NULL — see "Nullable reposts" |
| `total_engagement` | bigint | |
| `engagement_rate`, `save_rate`, `share_rate` | numeric(8,2) | percent |
| `reach_ratio` | numeric(12,2) | |
| `duration` | int | seconds |
| `hashtags` | text[] | |
| `music_title` | text | |
| `loaded_at` | timestamptz | |

### `verification_runs`

One row per verify run.

| Column | Type | Notes |
|---|---|---|
| `run_id` | bigserial PK | |
| `generated_at` | timestamptz UNIQUE | from the verification JSON |
| `input` | text | discovery JSON path verified |
| `sample_size` | int | sampled items |
| `checked`, `matched`, `mismatched`, `failed`, `unsupported` | int | summary counters |
| `payload` | jsonb | full verification report |

### `diffs`

One row per history diff.

| Column | Type | Notes |
|---|---|---|
| `diff_id` | text PK | current snapshot stamp |
| `current_snapshot` | text | current snapshot stamp/id |
| `previous_snapshot` | text | previous snapshot file/id |
| `current_collected_at`, `previous_collected_at` | timestamptz | |
| `window_hours` | numeric(10,2) | hours between the two sweeps |
| `payload` | jsonb | full diff (new / gainers / dropped buckets) |
| `loaded_at` | timestamptz | |

## Snapshot semantics

- A discovery run produces a snapshot JSON (`collected_at`, `summary`,
  `items`) whose `snapshot_id` is derived from `collected_at`.
- `trending_items` rows are immutable per `snapshot_id`: a new sweep inserts
  new rows and a new `snapshots` row; history files under `data/history/`
  keep the raw JSON.
- **Latest snapshot rule:** "current" always means the snapshot with the
  greatest `collected_at` (ties broken by `loaded_at`; equivalently, the
  newest `snapshot_id`, since the UTC stamp sorts lexicographically). The
  API's snapshot-scoped endpoints (`/overview`, `/categories`, `/trending`,
  …) read only the latest snapshot, not a union across snapshots.

## Metric formulas

Let `views = play_count` (sampled), `interactions = likes + comments + shares
+ saves`.

| Metric | Formula | Notes |
|---|---|---|
| `total_engagement` | `likes + comments + shares + saves` | |
| `engagement_rate` | `total_engagement / views * 100` | percent over sampled views, never per-follower |
| `save_rate` | `saves / views * 100` | percent |
| `share_rate` | `shares / views * 100` | percent |
| `reach_ratio` | `views / followers` | `0` when followers are unknown |
| `views_per_follower` | `mean(views) / followers` | creator level |
| `posts_per_week` | `(n - 1) / span_days * 7` | `-1` when the sampled window is under 7 days (not extrapolated) |
| `days_since_last_post` | whole days from now to newest sampled post | `-1` when no timestamp exists |

Division-by-zero is guarded upstream: any metric with `views = 0` or
`followers = 0` stores `0`.

## Indexes

`db/schema.sql` creates these indexes; they exist to serve the API's real query
patterns, so dropping one silently turns a fast endpoint into a table scan.

| Table | Index | Serves |
|---|---|---|
| `trending_items` | `trending_items_snapshot_category_idx` — `(snapshot_id, category)` | `/categories`, category filters |
| `trending_items` | `trending_items_snapshot_play_count_v2_idx` — `(snapshot_id, play_count DESC NULLS LAST, video_id)` | `/trending` default sort |
| `trending_items` | `trending_items_snapshot_author_idx` — `(snapshot_id, author_username)` | `/overview` distinct-author count |
| `trending_items` | `trending_items_author_username_idx` — `(author_username)` | author filters |
| `trending_items` | `trending_items_video_id_idx` — `(video_id)` | lookup by video id |
| `creator_posts` | `creator_posts_username_views_v2_idx` — `(username, views DESC NULLS LAST, post_id)` | `/creators/{username}/posts`, `/posts?username=` |
| `creator_posts` | `creator_posts_views_v2_idx` — `(views DESC NULLS LAST, post_id)` | `/posts` default sort without a username filter |
| `creator_posts` | `creator_posts_post_type_idx` — `(post_type)` | post-type filters |
| `creators` | `creators_followers_v2_idx` — `(followers DESC NULLS LAST, username)` | `/creators` default sort |
| `diffs` | `diffs_current_collected_at_idx` — `(current_collected_at DESC)` | newest diff lookup |

Two rules for anything added here:

1. **Sort indexes must mirror the query exactly.** Every API sort ends in
   `NULLS LAST, <unique id>`: NULLS LAST because the API renders a NULL as `0`
   and PostgreSQL sorts NULLs first in `DESC` by default; the tie-breaker so
   `LIMIT/OFFSET` paging cannot repeat or skip a row. An index declared without
   those terms cannot serve that `ORDER BY` and the planner falls back to a
   sequential scan plus sort.
2. **Version the name when changing a definition.** `loader.load_all()` calls
   `apply_schema()` inside every load, so a `DROP` + `CREATE` under the same
   name would rebuild that index (taking an `ACCESS EXCLUSIVE` lock) on every
   daily run. The pattern is `DROP INDEX IF EXISTS <old>` once plus
   `CREATE INDEX IF NOT EXISTS <new>_v2_idx`, which is a no-op after the first
   migration.

Primary keys (`snapshots`, `trending_items`, `creator_posts`,
`verification_runs.generated_at`) are indexed implicitly.

## Nullable reposts

`repost_count` / `reposts` exist as columns so consumers never see a missing
field, but they are **always NULL**: the TikTok creator API does not expose
true repost counts (only `shareCount`, which is shares, not reposts).
Never back-fill them with share counts.
