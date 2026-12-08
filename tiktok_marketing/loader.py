"""Load collected JSON/CSV artifacts into Postgres (idempotent)."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

from psycopg import Connection
from psycopg.types.json import Jsonb

from .db import apply_schema, get_database_url

TRENDING_COLUMNS = [
    "snapshot_id", "video_id", "platform", "category", "post_type",
    "description", "created_at", "author_username", "author_nickname",
    "author_followers", "play_count", "like_count", "comment_count",
    "share_count", "save_count", "repost_count", "total_engagement",
    "engagement_rate", "save_rate", "share_rate", "reach_ratio", "duration",
    "language", "hashtags", "music_id", "music_title", "cover_url",
    "video_url", "author_url",
]

CREATOR_COLUMNS = [
    "username", "nickname", "status", "followers", "total_likes",
    "post_count_sampled", "post_type_counts", "avg_views", "median_views",
    "max_views", "min_views", "avg_likes", "avg_comments", "avg_shares",
    "avg_saves", "total_engagement", "engagement_rate", "views_per_follower",
    "posts_per_week", "days_since_last_post", "top_hashtags",
]

POST_COLUMNS = [
    "platform", "username", "post_id", "post_type", "image_count", "post_url",
    "author_nickname", "followers", "description", "created_at", "views",
    "likes", "comments", "shares", "saves", "reposts", "total_engagement",
    "engagement_rate", "save_rate", "share_rate", "reach_ratio", "duration",
    "hashtags", "music_title",
]


def parse_timestamp(value) -> datetime | None:
    """Convert an ISO string (or datetime) to an aware datetime, or None."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


def blank_to_none(value):
    """Normalize CSV blanks and whitespace-only strings to None."""
    if value is None:
        return None
    if isinstance(value, str):
        value = value.strip()
        return value if value else None
    return value


def to_int(value):
    value = blank_to_none(value)
    if value is None:
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def to_float(value):
    value = blank_to_none(value)
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def parse_hashtags(value) -> list[str] | None:
    """Split a pipe-separated hashtag string, or pass a list through."""
    if value is None:
        return None
    if isinstance(value, list):
        return [str(h).strip() for h in value if str(h).strip()]
    parts = [p.strip() for p in str(value).split("|")]
    return [p for p in parts if p]


def snapshot_id_from(collected_at, path: Path) -> str:
    """Snapshot id = collected_at as YYYYMMDDTHHMMSSZ (fallback: file mtime)."""
    ts = parse_timestamp(collected_at)
    if ts is None:
        ts = datetime.fromtimestamp(path.stat().st_mtime, tz=UTC)
    return ts.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def _copy_row(row: dict, columns: list[str], **overrides) -> dict:
    out = {col: row.get(col) for col in columns}
    out.update(overrides)
    return out


def _upsert(conn: Connection, table: str, key_cols: list[str],
            columns: list[str], rows: list[dict]) -> int:
    rows = [r for r in rows if r]
    if not rows:
        return 0
    key_set = set(key_cols)
    update_cols = [c for c in columns if c not in key_set]
    placeholders = ", ".join(f"%({c})s" for c in columns)
    conflict = ", ".join(key_cols)
    updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in update_cols)
    sql = (
        f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({placeholders}) "
        f"ON CONFLICT ({conflict}) DO UPDATE SET {updates}"
    )
    conn.cursor().executemany(sql, rows)
    return len(rows)


def load_snapshot(conn: Connection, path: Path) -> str:
    """Upsert one snapshot and replace its trending items. Returns snapshot id."""
    data = json.loads(path.read_text(encoding="utf-8"))
    collected_at = parse_timestamp(data.get("collected_at"))
    snapshot_id = snapshot_id_from(data.get("collected_at"), path)
    items = data.get("items") or []
    summary = data.get("summary") if data.get("summary") is not None else {}

    conn.execute(
        """
        INSERT INTO snapshots (snapshot_id, collected_at, item_count, summary)
        VALUES (%s, %s, %s, %s)
        ON CONFLICT (snapshot_id) DO UPDATE SET
            collected_at = EXCLUDED.collected_at,
            item_count = EXCLUDED.item_count,
            summary = EXCLUDED.summary
        """,
        (snapshot_id, collected_at, len(items), Jsonb(summary)),
    )
    conn.execute("DELETE FROM trending_items WHERE snapshot_id = %s", (snapshot_id,))
    rows = [
        _copy_row(
            item, TRENDING_COLUMNS,
            snapshot_id=snapshot_id,
            created_at=parse_timestamp(item.get("created_at")),
            hashtags=parse_hashtags(item.get("hashtags")),
        )
        for item in items
    ]
    count = _upsert(conn, "trending_items", ["snapshot_id", "video_id"],
                    TRENDING_COLUMNS, rows)
    print(f"trending_items: {count} rows (snapshot {snapshot_id})")
    return snapshot_id


def load_creators(conn: Connection, path: Path) -> int:
    """Upsert creator profiles from CSV. Returns row count."""
    if not path.exists():
        return 0
    with path.open(newline="", encoding="utf-8-sig") as fh:
        rows = []
        for raw in csv.DictReader(fh):
            rows.append(_copy_row(
                {k: blank_to_none(v) for k, v in raw.items()}, CREATOR_COLUMNS,
                followers=to_int(raw.get("followers")),
                total_likes=to_int(raw.get("total_likes")),
                post_count_sampled=to_int(raw.get("post_count_sampled")),
                avg_views=to_int(raw.get("avg_views")),
                median_views=to_int(raw.get("median_views")),
                max_views=to_int(raw.get("max_views")),
                min_views=to_int(raw.get("min_views")),
                avg_likes=to_int(raw.get("avg_likes")),
                avg_comments=to_int(raw.get("avg_comments")),
                avg_shares=to_int(raw.get("avg_shares")),
                avg_saves=to_int(raw.get("avg_saves")),
                total_engagement=to_int(raw.get("total_engagement")),
                engagement_rate=to_float(raw.get("engagement_rate")),
                views_per_follower=to_float(raw.get("views_per_follower")),
                posts_per_week=to_float(raw.get("posts_per_week")),
                days_since_last_post=to_int(raw.get("days_since_last_post")),
            ))
    rows = [r for r in rows if r.get("username")]
    count = _upsert(conn, "creators", ["username"], CREATOR_COLUMNS, rows)
    print(f"creators: {count} rows")
    return count


def load_posts(conn: Connection, path: Path) -> int:
    """Replace posts for every username present, then insert. Returns count."""
    if not path.exists():
        return 0
    with path.open(newline="", encoding="utf-8-sig") as fh:
        rows = []
        for raw in csv.DictReader(fh):
            rows.append(_copy_row(
                {k: blank_to_none(v) for k, v in raw.items()}, POST_COLUMNS,
                image_count=to_int(raw.get("image_count")),
                followers=to_int(raw.get("followers")),
                created_at=parse_timestamp(raw.get("created_at")),
                views=to_int(raw.get("views")),
                likes=to_int(raw.get("likes")),
                comments=to_int(raw.get("comments")),
                shares=to_int(raw.get("shares")),
                saves=to_int(raw.get("saves")),
                reposts=to_int(raw.get("reposts")),
                total_engagement=to_int(raw.get("total_engagement")),
                engagement_rate=to_float(raw.get("engagement_rate")),
                save_rate=to_float(raw.get("save_rate")),
                share_rate=to_float(raw.get("share_rate")),
                reach_ratio=to_float(raw.get("reach_ratio")),
                duration=to_int(raw.get("duration")),
                hashtags=parse_hashtags(raw.get("hashtags")),
            ))
    rows = [r for r in rows if r.get("post_id")]
    usernames = sorted({r["username"] for r in rows if r.get("username")})
    if usernames:
        conn.execute(
            "DELETE FROM creator_posts WHERE username = ANY(%s)", (usernames,)
        )
    if not rows:
        return 0
    placeholders = ", ".join(f"%({c})s" for c in POST_COLUMNS)
    conn.cursor().executemany(
        f"INSERT INTO creator_posts ({', '.join(POST_COLUMNS)}) "
        f"VALUES ({placeholders})",
        rows,
    )
    print(f"creator_posts: {len(rows)} rows ({len(usernames)} creators)")
    return len(rows)


def load_verification(conn: Connection, path: Path) -> int:
    """Upsert one verification run by generated_at. Returns 0 or 1."""
    if not path.exists():
        return 0
    data = json.loads(path.read_text(encoding="utf-8"))
    generated_at = parse_timestamp(data.get("generated_at"))
    if generated_at is None:
        print("verification_runs: skipped (missing generated_at)")
        return 0
    summary = data.get("summary") if isinstance(data.get("summary"), dict) else {}
    counts = {
        "checked": to_int(summary.get("checked")) or 0,
        "matched": to_int(summary.get("matched")) or 0,
        "mismatched": to_int(summary.get("mismatched")) or 0,
        "failed": to_int(summary.get("failed")) or 0,
        "unsupported": to_int(summary.get("unsupported")) or 0,
    }
    conn.execute(
        """
        INSERT INTO verification_runs
            (generated_at, input, sample_size, checked, matched, mismatched,
             failed, unsupported, payload)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (generated_at) DO UPDATE SET
            input = EXCLUDED.input,
            sample_size = EXCLUDED.sample_size,
            checked = EXCLUDED.checked,
            matched = EXCLUDED.matched,
            mismatched = EXCLUDED.mismatched,
            failed = EXCLUDED.failed,
            unsupported = EXCLUDED.unsupported,
            payload = EXCLUDED.payload
        """,
        (
            generated_at, data.get("input"), to_int(data.get("sample_size")),
            counts["checked"], counts["matched"], counts["mismatched"],
            counts["failed"], counts["unsupported"], Jsonb(data),
        ),
    )
    print("verification_runs: 1 row")
    return 1


def load_diff(conn: Connection, path: Path) -> int:
    """Upsert one diff by current_snapshot. Returns 0 or 1."""
    if not path.exists():
        return 0
    data = json.loads(path.read_text(encoding="utf-8"))
    current_snapshot = blank_to_none(data.get("current_snapshot"))
    if current_snapshot:
        diff_id = current_snapshot
    else:
        ts = parse_timestamp(data.get("current_collected_at"))
        diff_id = (
            ts.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
            if ts else f"diff-{path.stem}"
        )
    conn.execute(
        """
        INSERT INTO diffs
            (diff_id, current_snapshot, previous_snapshot,
             current_collected_at, previous_collected_at, window_hours, payload)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (diff_id) DO UPDATE SET
            current_snapshot = EXCLUDED.current_snapshot,
            previous_snapshot = EXCLUDED.previous_snapshot,
            current_collected_at = EXCLUDED.current_collected_at,
            previous_collected_at = EXCLUDED.previous_collected_at,
            window_hours = EXCLUDED.window_hours,
            payload = EXCLUDED.payload
        """,
        (
            diff_id, current_snapshot, blank_to_none(data.get("previous_snapshot")),
            parse_timestamp(data.get("current_collected_at")),
            parse_timestamp(data.get("previous_collected_at")),
            to_float(data.get("window_hours")), Jsonb(data),
        ),
    )
    print(f"diffs: 1 row (diff_id {diff_id})")
    return 1


def load_all(
    conn: Connection,
    snapshot_path: Path | str,
    creators_path: Path | str | None = None,
    posts_path: Path | str | None = None,
    diff_path: Path | str | None = None,
    verification_path: Path | str | None = None,
) -> dict:
    """Load every provided artifact in one transaction. Returns counts."""
    snapshot_path = Path(snapshot_path)
    if not snapshot_path.is_file():
        raise FileNotFoundError(f"snapshot input not found: {snapshot_path}")

    counts = {}
    with conn.transaction():
        apply_schema(conn)
        counts["snapshot_id"] = load_snapshot(conn, snapshot_path)
        if creators_path:
            counts["creators"] = load_creators(conn, Path(creators_path))
        if posts_path:
            counts["creator_posts"] = load_posts(conn, Path(posts_path))
        if verification_path:
            counts["verification_runs"] = load_verification(
                conn, Path(verification_path)
            )
        if diff_path:
            counts["diffs"] = load_diff(conn, Path(diff_path))
    print(f"snapshot_id: {counts['snapshot_id']}")
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Load collected TikTok marketing artifacts into Postgres."
    )
    parser.add_argument("--database-url", default=None, help="Postgres DSN")
    parser.add_argument("--input", default="data/trending.json",
                        help="Snapshot JSON (required)")
    parser.add_argument("--creators", default="data/creators.csv",
                        help="Creators CSV (optional)")
    parser.add_argument("--posts", default="data/creators_posts.csv",
                        help="Creator posts CSV (optional)")
    parser.add_argument("--diff", default="data/history/latest_diff.json",
                        help="Latest diff JSON (optional)")
    parser.add_argument("--verification", default="data/verification.json",
                        help="Verification JSON (optional)")
    args = parser.parse_args(argv)

    import psycopg
    from psycopg.rows import dict_row

    snapshot_path = Path(args.input)
    if not snapshot_path.is_file():
        print(f"ERROR: snapshot input not found: {snapshot_path}", file=sys.stderr)
        return 1

    optional = [
        ("creators", args.creators), ("posts", args.posts),
        ("diff", args.diff), ("verification", args.verification),
    ]
    for name, path in optional:
        if path and not Path(path).is_file():
            print(f"note: {name} file missing, skipping: {path}")

    dsn = get_database_url(args.database_url)
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        load_all(
            conn,
            snapshot_path=snapshot_path,
            creators_path=args.creators,
            posts_path=args.posts,
            diff_path=args.diff,
            verification_path=args.verification,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
