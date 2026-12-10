-- TikTok marketing intelligence schema (idempotent).

CREATE TABLE IF NOT EXISTS snapshots (
    snapshot_id  text PRIMARY KEY,
    collected_at timestamptz NOT NULL,
    item_count   integer NOT NULL DEFAULT 0,
    summary      jsonb NOT NULL DEFAULT '{}'::jsonb,
    loaded_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS trending_items (
    snapshot_id      text NOT NULL REFERENCES snapshots(snapshot_id) ON DELETE CASCADE,
    video_id         text NOT NULL,
    platform         text,
    category         text,
    post_type        text,
    description      text,
    created_at       timestamptz,
    author_username  text,
    author_nickname  text,
    author_followers bigint,
    play_count       bigint,
    like_count       bigint,
    comment_count    bigint,
    share_count      bigint,
    save_count       bigint,
    repost_count     bigint,
    total_engagement bigint,
    engagement_rate  numeric(8,2),
    save_rate        numeric(8,2),
    share_rate       numeric(8,2),
    reach_ratio      numeric(12,2),
    duration         integer,
    language         text,
    hashtags         text[],
    music_id         text,
    music_title      text,
    cover_url        text,
    video_url        text,
    author_url       text,
    PRIMARY KEY (snapshot_id, video_id)
);

CREATE INDEX IF NOT EXISTS trending_items_snapshot_category_idx
    ON trending_items (snapshot_id, category);
-- Sort indexes must spell out NULLS LAST and the tie-breaker, or the API's
-- ORDER BY ... NULLS LAST, <id> cannot use them for an index scan. Recreate
-- them so an older definition is upgraded in place.
-- Versioned names: the old definition is dropped once and the new index is
-- created once. loader.load_all() calls apply_schema on every daily load, so
-- DROP+CREATE under the same name would rebuild the index (ACCESS EXCLUSIVE)
-- on every run; IF NOT EXISTS keeps it a no-op after the first migration.
DROP INDEX IF EXISTS trending_items_snapshot_play_count_idx;
CREATE INDEX IF NOT EXISTS trending_items_snapshot_play_count_v2_idx
    ON trending_items (snapshot_id, play_count DESC NULLS LAST, video_id);
CREATE INDEX IF NOT EXISTS trending_items_author_username_idx
    ON trending_items (author_username);
-- /overview counts DISTINCT authors per snapshot; this column order matches.
CREATE INDEX IF NOT EXISTS trending_items_snapshot_author_idx
    ON trending_items (snapshot_id, author_username);
CREATE INDEX IF NOT EXISTS trending_items_video_id_idx
    ON trending_items (video_id);

CREATE TABLE IF NOT EXISTS creators (
    username           text PRIMARY KEY,
    nickname           text,
    status             text,
    followers          bigint,
    total_likes        bigint,
    post_count_sampled integer,
    post_type_counts   text,
    avg_views          bigint,
    median_views       bigint,
    max_views          bigint,
    min_views          bigint,
    avg_likes          bigint,
    avg_comments       bigint,
    avg_shares         bigint,
    avg_saves          bigint,
    total_engagement   bigint,
    engagement_rate    numeric(8,2),
    views_per_follower numeric(12,2),
    posts_per_week     numeric(8,2),
    days_since_last_post integer,
    top_hashtags       text,
    loaded_at          timestamptz NOT NULL DEFAULT now()
);

DROP INDEX IF EXISTS creators_followers_idx;
CREATE INDEX IF NOT EXISTS creators_followers_v2_idx
    ON creators (followers DESC NULLS LAST, username);

CREATE TABLE IF NOT EXISTS creator_posts (
    platform         text,
    username         text,
    post_id          text PRIMARY KEY,
    post_type        text,
    image_count      integer,
    post_url         text,
    author_nickname  text,
    followers        bigint,
    description      text,
    created_at       timestamptz,
    views            bigint,
    likes            bigint,
    comments         bigint,
    shares           bigint,
    saves            bigint,
    reposts          bigint,
    total_engagement bigint,
    engagement_rate  numeric(8,2),
    save_rate        numeric(8,2),
    share_rate       numeric(8,2),
    reach_ratio      numeric(12,2),
    duration         integer,
    hashtags         text[],
    music_title      text,
    loaded_at        timestamptz NOT NULL DEFAULT now()
);

DROP INDEX IF EXISTS creator_posts_username_views_idx;
CREATE INDEX IF NOT EXISTS creator_posts_username_views_v2_idx
    ON creator_posts (username, views DESC NULLS LAST, post_id);
DROP INDEX IF EXISTS creator_posts_views_idx;
CREATE INDEX IF NOT EXISTS creator_posts_views_v2_idx
    ON creator_posts (views DESC NULLS LAST, post_id);
CREATE INDEX IF NOT EXISTS creator_posts_post_type_idx
    ON creator_posts (post_type);

CREATE TABLE IF NOT EXISTS verification_runs (
    run_id       bigserial PRIMARY KEY,
    generated_at timestamptz NOT NULL UNIQUE,
    input        text,
    sample_size  integer,
    checked      integer,
    matched      integer,
    mismatched   integer,
    failed       integer,
    unsupported  integer,
    payload      jsonb NOT NULL DEFAULT '{}'::jsonb
);

CREATE TABLE IF NOT EXISTS diffs (
    diff_id             text PRIMARY KEY,
    current_snapshot    text,
    previous_snapshot   text,
    current_collected_at  timestamptz,
    previous_collected_at timestamptz,
    window_hours        numeric(10,2),
    payload             jsonb NOT NULL DEFAULT '{}'::jsonb,
    loaded_at           timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS diffs_current_collected_at_idx
    ON diffs (current_collected_at DESC);
