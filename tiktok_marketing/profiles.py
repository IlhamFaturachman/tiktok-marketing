"""Browserless creator-posts collector for TikTok marketing research.

Produces one row per creator with the metrics a marketing team uses to decide
whether to work with them: follower count, average and median views, engagement
rate, posting cadence, and the hashtags they actually use.

Everything runs without a browser:

1. yt-dlp against the public profile feed resolves the creator's secUid (the
   top-level JSON ``id`` of a flat playlist).
2. The public ``api/creator/item_list/`` endpoint returns the creator's recent
   posts with full per-post stats (views, likes, comments, shares, saves,
   duration, publish timestamp, photo-post images). It works unauthenticated
   with ``count=15``, a fixed ``device_id`` and ``X-Bogus=1``.

Usage:
    python profiles.py --users data/creators.txt --limit 100 --out data/creators.csv
    python profiles.py --users data/creators.txt --include-trending data/trending.json \
        --max-discovered 20 --limit 100 --out data/creators.csv
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import random
import statistics
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from curl_cffi.requests import Session

from .config import DEFAULT_DELAY, USER_AGENT
from .timeutils import iso_from_timestamp

ITEM_LIST_URL = "https://www.tiktok.com/api/creator/item_list/"
# Fixed for the lifetime of the process so every request looks like one device.
DEVICE_ID = str(random.getrandbits(63))
VERIFY_FP = "verify_" + os.urandom(4).hex()[:7]
MAX_PAGES = 10
PAGE_SIZE = 15

SUMMARY_COLUMNS = [
    "username",
    "nickname",
    "status",
    "followers",
    "total_likes",
    "post_count_sampled",
    "post_type_counts",
    "avg_views",
    "median_views",
    "max_views",
    "min_views",
    "avg_likes",
    "avg_comments",
    "avg_shares",
    "avg_saves",
    "total_engagement",
    "engagement_rate",
    "views_per_follower",
    "posts_per_week",
    "days_since_last_post",
    "top_hashtags",
]

POST_COLUMNS = [
    "platform",
    "username",
    "post_id",
    "post_type",
    "image_count",
    "post_url",
    "author_nickname",
    "followers",
    "description",
    "created_at",
    "views",
    "likes",
    "comments",
    "shares",
    "saves",
    "reposts",
    "total_engagement",
    "engagement_rate",
    "save_rate",
    "share_rate",
    "reach_ratio",
    "duration",
    "hashtags",
    "music_title",
]

@dataclass
class PostRow:
    """One post as returned by the creator item_list endpoint."""

    platform: str = "tiktok"
    username: str = ""
    post_id: str = ""
    post_type: str = "video"
    image_count: int = 0
    post_url: str = ""
    author_nickname: str = ""
    followers: int = 0
    description: str = ""
    created_at: str = ""
    views: int = 0
    likes: int = 0
    comments: int = 0
    shares: int = 0
    saves: int = 0
    reposts: int | None = None
    total_engagement: int = 0
    engagement_rate: float = 0.0
    save_rate: float = 0.0
    share_rate: float = 0.0
    reach_ratio: float = 0.0
    duration: int = 0
    hashtags: list[str] = field(default_factory=list)
    music_title: str = ""

@dataclass
class CreatorRow:
    """Aggregated creator metrics for the marketing report."""

    username: str
    status: str
    nickname: str = ""
    followers: int = 0
    total_likes: int = 0
    post_count_sampled: int = 0
    post_type_counts: str = ""
    avg_views: int = 0
    median_views: int = 0
    max_views: int = 0
    min_views: int = 0
    avg_likes: int = 0
    avg_comments: int = 0
    avg_shares: int = 0
    avg_saves: int = 0
    total_engagement: int = 0
    engagement_rate: float = 0.0
    views_per_follower: float = 0.0
    posts_per_week: float = -1.0
    days_since_last_post: int = -1
    top_hashtags: str = ""
    posts: list[PostRow] = field(default_factory=list)

def parse_sec_uid(doc: object) -> str | None:
    """Extract the secUid from a yt-dlp playlist document.

    yt-dlp can emit `null` or a non-object on failure; those yield None.
    """
    if not isinstance(doc, dict):
        return None
    sec_uid = doc.get("id")
    return str(sec_uid) if sec_uid else None

def fetch_sec_uid(username: str) -> str | None:
    """Resolve a username to its secUid via a one-entry yt-dlp flat playlist.

    The top-level JSON ``id`` of the playlist document is the secUid.
    Returns None when yt-dlp fails, times out, or yields nothing usable.
    """
    cmd = [
        sys.executable,
        "-m",
        "yt_dlp",
        "--flat-playlist",
        "--playlist-end",
        "1",
        "--impersonate",
        "chrome",
        "--no-warnings",
        "--ignore-errors",
        "-J",
        f"https://www.tiktok.com/@{username}",
    ]
    try:
        proc = subprocess.run(
            cmd, check=False, capture_output=True, text=True, timeout=120
        )
    except (subprocess.TimeoutExpired, OSError):
        return None
    if not proc.stdout.strip():
        return None
    try:
        doc = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return None
    return parse_sec_uid(doc)

def item_list_params(sec_uid: str, cursor_ms: int) -> dict:
    """Build the query parameter set for one item_list page."""
    return {
        "aid": "1988",
        "app_language": "en",
        "app_name": "tiktok_web",
        "browser_language": "en-US",
        "browser_name": "Mozilla",
        "browser_online": "true",
        "browser_platform": "MacIntel",
        "browser_version": USER_AGENT,
        "channel": "tiktok_web",
        "cookie_enabled": "true",
        "count": str(PAGE_SIZE),
        "cursor": str(cursor_ms),
        "device_platform": "web_pc",
        "focus_state": "true",
        "from_page": "user",
        "history_len": "2",
        "is_fullscreen": "false",
        "is_page_visible": "true",
        "language": "en",
        "os": "mac",
        "priority_region": "ID",
        "referer": "",
        "region": "ID",
        "screen_height": "1080",
        "screen_width": "1920",
        "secUid": sec_uid,
        "tz_name": "Asia/Jakarta",
        "type": "1",
        "verifyFp": VERIFY_FP,
        "webcast_language": "en",
        "device_id": DEVICE_ID,
        "X-Bogus": "1",
    }

def request_page(session: Session, params: dict) -> dict:
    """GET one item_list page with 3 attempts and exponential backoff.

    A non-JSON body is a challenge or block page, which is terminal for that
    URL: retrying it would only escalate the block.
    """
    last_error: Exception | None = None
    for attempt in range(3):
        if attempt:
            time.sleep(2 ** (attempt - 1) * 2)
        try:
            response = session.get(ITEM_LIST_URL, params=params, timeout=30)
        except Exception as error:  # noqa: BLE001 - network or HTTP failure
            last_error = error
            continue
        try:
            data = response.json()
        except ValueError as exc:
            raise RuntimeError(
                f"non-JSON response, likely a challenge page: {exc}"
            ) from None
        status = data.get("statusCode", 0)
        if status != 0:
            status_msg = data.get("statusMsg") or ""
            raise RuntimeError(f"API status {status}: {status_msg}")
        return data
    raise RuntimeError(f"item_list request failed after retries: {last_error}")

def fetch_items(session: Session, sec_uid: str, limit: int, delay: float) -> list[dict]:
    """Walk item_list backwards from now until limit or the feed runs out.

    Stops at the sample limit, ``hasMorePrevious: false``, an empty page, a
    repeated cursor, or 10 pages — whichever comes first. Raises only when the
    very first page cannot be fetched after retries.
    """
    cursor_ms = int(time.time() * 1000)
    seen_cursors = {cursor_ms}
    seen_ids: set[str] = set()
    items: list[dict] = []
    for page_index in range(MAX_PAGES):
        try:
            data = request_page(session, item_list_params(sec_uid, cursor_ms))
        except RuntimeError:
            # A failure after the first page is partial: keep what we already
            # have instead of discarding every fetched post.
            if page_index == 0 or not items:
                raise
            break
        page_items = data.get("itemList") or []
        for page_item in page_items:
            item_id = str(page_item.get("id") or page_item.get("aweme_id") or "")
            if not item_id or item_id in seen_ids:
                continue
            seen_ids.add(item_id)
            items.append(page_item)
            if len(items) >= limit:
                break
        if len(items) >= limit or not page_items or not data.get("hasMorePrevious"):
            break
        try:
            next_cursor = int(page_items[-1].get("createTime")) * 1000
        except (TypeError, ValueError):
            break
        if next_cursor in seen_cursors:
            break
        seen_cursors.add(next_cursor)
        cursor_ms = next_cursor
        time.sleep(delay)
    return items[:limit]

def hashtags_from_item(item: dict) -> list[str]:
    """Collect up to 15 hashtags from textExtra, falling back to challenges."""
    names: list[str] = []
    for extra in item.get("textExtra") or []:
        name = (extra or {}).get("hashtagName")
        if name:
            names.append(str(name))
    if not names:
        for challenge in item.get("challenges") or []:
            name = (challenge or {}).get("title") or (challenge or {}).get("hashtagName")
            if name:
                names.append(str(name))
    seen: set[str] = set()
    ordered: list[str] = []
    for name in names:
        key = name.lower()
        if key not in seen:
            seen.add(key)
            ordered.append(name)
    return ordered[:15]

def parse_post(item: dict, fallback_username: str) -> PostRow:
    """Turn one item_list entry into a post row."""
    author = item.get("author") or {}
    stats = item.get("stats") or {}
    author_stats = item.get("authorStats") or {}
    images = (item.get("imagePost") or {}).get("images") or []
    image_count = len(images)
    post_id = str(item.get("id") or item.get("aweme_id") or "")
    username = str(author.get("uniqueId") or fallback_username)
    views = int(stats.get("playCount") or 0)
    likes = int(stats.get("diggCount") or 0)
    comments = int(stats.get("commentCount") or 0)
    shares = int(stats.get("shareCount") or 0)
    saves = int(stats.get("collectCount") or 0)
    engagement = likes + comments + shares + saves
    followers = int(author_stats.get("followerCount") or 0)
    return PostRow(
        username=username,
        post_id=post_id,
        post_type="carousel" if image_count > 1 else "image" if image_count == 1 else "video",
        image_count=image_count,
        post_url=f"https://www.tiktok.com/@{username}/video/{post_id}",
        author_nickname=str(author.get("nickname") or ""),
        followers=followers,
        description=(item.get("desc") or "")[:200],
        created_at=iso_from_timestamp(item.get("createTime")),
        views=views,
        likes=likes,
        comments=comments,
        shares=shares,
        saves=saves,
        reposts=None,
        total_engagement=engagement,
        engagement_rate=round(engagement / views * 100, 2) if views else 0.0,
        save_rate=round(saves / views * 100, 2) if views else 0.0,
        share_rate=round(shares / views * 100, 2) if views else 0.0,
        reach_ratio=round(views / followers, 2) if followers else 0.0,
        duration=int((item.get("video") or {}).get("duration") or 0),
        hashtags=hashtags_from_item(item),
        music_title=str((item.get("music") or {}).get("title") or ""),
    )

def build_creator(username: str, posts: list[PostRow], author_stats: dict) -> CreatorRow:
    """Aggregate parsed posts into a creator summary row.

    Engagement rate is (likes + comments + shares + saves) / views * 100,
    computed over the sampled posts only.
    """
    views = [p.views for p in posts]
    total_views = sum(views)
    engagement_total = sum(p.total_engagement for p in posts)

    type_counts: dict[str, int] = {}
    tag_counter: dict[str, int] = {}
    for post in posts:
        type_counts[post.post_type] = type_counts.get(post.post_type, 0) + 1
        for tag in post.hashtags:
            tag_counter[tag] = tag_counter.get(tag, 0) + 1
    counts_text = ", ".join(
        f"{post_type}:{count}"
        for post_type in ("video", "carousel", "image")
        if (count := type_counts.get(post_type, 0))
    )
    top_tags = ", ".join(
        tag for tag, _ in sorted(tag_counter.items(), key=lambda kv: kv[1], reverse=True)[:8]
    )

    followers = int(author_stats.get("followerCount") or 0)
    return CreatorRow(
        username=username,
        status="ok",
        nickname=posts[0].author_nickname,
        followers=followers,
        total_likes=int(author_stats.get("heartCount") or 0),
        post_count_sampled=len(posts),
        post_type_counts=counts_text,
        avg_views=int(statistics.fmean(views)),
        median_views=int(statistics.median(views)),
        max_views=max(views),
        min_views=min(views),
        avg_likes=int(statistics.fmean(p.likes for p in posts)),
        avg_comments=int(statistics.fmean(p.comments for p in posts)),
        avg_shares=int(statistics.fmean(p.shares for p in posts)),
        avg_saves=int(statistics.fmean(p.saves for p in posts)),
        total_engagement=engagement_total,
        engagement_rate=round(engagement_total / total_views * 100, 2) if total_views else 0.0,
        views_per_follower=round(statistics.fmean(views) / followers, 2) if followers else 0.0,
        top_hashtags=top_tags,
        posts=posts,
    )

def cadence(posts: list[PostRow]) -> tuple[float, int]:
    """Return posts per week and days since the newest post.

    posts_per_week of -1.0 means the sampled window is insufficient: fewer
    than two timestamps or a span shorter than seven days. days_since_last_post
    is still reported whenever at least one timestamp exists. Otherwise
    posts_per_week is (n - 1) / span_days * 7 over the fractional span between
    the oldest and newest sampled post.
    """
    stamps = sorted(post.created_at for post in posts if post.created_at)
    if not stamps:
        return -1.0, -1
    dates = [datetime.fromisoformat(s) for s in stamps]
    since_last = (datetime.now(UTC) - dates[-1]).days
    if len(dates) < 2:
        return -1.0, since_last
    span_days = (dates[-1] - dates[0]).total_seconds() / 86400
    if span_days < 7.0:
        return -1.0, since_last
    per_week = round((len(dates) - 1) / span_days * 7, 2)
    return per_week, since_last

def read_usernames(path: str | Path) -> list[str]:
    """Read one username per line, skipping blanks and # comments.

    Strips whitespace and a leading @ from each username.
    """
    usernames: list[str] = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        stripped = stripped.removeprefix("@")
        usernames.append(stripped)
    return usernames

def trending_authors(data: dict, limit: int = 20) -> list[str]:
    """Rank discovery items' authors by total play_count views.

    Sums the integer/float ``play_count`` per ``author_username`` (missing or
    invalid counts as 0), drops empty authors, orders by total views DESC then
    username ASC, and returns at most ``limit`` usernames.
    """
    if limit <= 0:
        return []
    totals: dict[str, float] = {}
    for item in data.get("items") or []:
        if not isinstance(item, dict):
            continue
        username = str(item.get("author_username") or "").strip()
        if not username:
            continue
        try:
            views = float(item.get("play_count"))
        except (TypeError, ValueError):
            views = 0.0
        totals[username] = totals.get(username, 0.0) + views
    ranked = sorted(totals, key=lambda name: (-totals[name], name))
    return ranked[:limit]

def merge_usernames(manual: list[str], discovered: list[str], max_discovered: int = 20) -> list[str]:
    """Manual usernames first, then up to max_discovered trending ones.

    Preserves first-occurrence order and drops duplicates either direction.
    """
    seen: set[str] = set()
    merged: list[str] = []
    for username in manual:
        if username not in seen:
            seen.add(username)
            merged.append(username)
    for username in discovered[:max_discovered] if max_discovered > 0 else []:
        if username not in seen:
            seen.add(username)
            merged.append(username)
    return merged

def collect_creator(session: Session, username: str, limit: int, delay: float) -> CreatorRow:
    """Resolve, fetch, and aggregate one creator."""
    sec_uid = fetch_sec_uid(username)
    time.sleep(delay)
    if sec_uid is None:
        return CreatorRow(username=username, status="unreachable")
    try:
        items = fetch_items(session, sec_uid, limit, delay)
    except RuntimeError:
        return CreatorRow(username=username, status="unreachable")
    if not items:
        return CreatorRow(username=username, status="no_public_videos")
    posts = [parse_post(item, username) for item in items]
    author_stats = items[0].get("authorStats") or {}
    row = build_creator(username, posts, author_stats)
    if not author_stats.get("followerCount"):
        # Post metrics are present but the follower count is missing.
        row.status = "partial"
    return row

def write_reports(creators: list[CreatorRow], out_csv: Path) -> None:
    """Write the summary CSV, the per-post CSV, and the JSON beside them."""
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    posts_csv = out_csv.with_name(f"{out_csv.stem}_posts.csv")
    json_path = out_csv.with_suffix(".json")

    for creator in creators:
        creator.posts_per_week, creator.days_since_last_post = cadence(creator.posts)

    json_path.write_text(
        json.dumps([asdict(c) for c in creators], ensure_ascii=False, indent=2), encoding="utf-8"
    )

    with out_csv.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=SUMMARY_COLUMNS)
        writer.writeheader()
        for creator in creators:
            row = asdict(creator)
            row.pop("posts", None)
            writer.writerow({k: row.get(k, "") for k in SUMMARY_COLUMNS})

    with posts_csv.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=POST_COLUMNS)
        writer.writeheader()
        for creator in creators:
            for post in creator.posts:
                row = asdict(post)
                row["hashtags"] = "|".join(post.hashtags)
                writer.writerow(
                    {k: "" if row.get(k) is None else row.get(k, "") for k in POST_COLUMNS}
                )

    print(f"wrote {out_csv}, {posts_csv.name}, and {json_path.name}")

def main() -> None:
    parser = argparse.ArgumentParser(description="Collect TikTok creator engagement metrics.")
    parser.add_argument("--users", required=True, help="File with one username per line")
    parser.add_argument("--limit", type=int, default=100, help="Posts to sample per creator")
    parser.add_argument("--out", default="data/creators.csv", help="Output summary CSV path")
    parser.add_argument(
        "--include-trending",
        default="",
        help="Optional discovery JSON path whose top authors are appended to the manual list",
    )
    parser.add_argument(
        "--max-discovered",
        type=int,
        default=20,
        help="Maximum trending authors to add when --include-trending is used",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=float(os.environ.get("TT_DELAY", DEFAULT_DELAY)),
        help="Seconds between requests (minimum 2.5)",
    )
    args = parser.parse_args()
    if args.delay < DEFAULT_DELAY:
        parser.error(f"--delay must be at least {DEFAULT_DELAY} seconds")
    if args.max_discovered < 0:
        parser.error("--max-discovered must not be negative")

    usernames = read_usernames(args.users)
    if args.include_trending:
        trending_data = json.loads(Path(args.include_trending).read_text(encoding="utf-8"))
        discovered = trending_authors(trending_data, limit=args.max_discovered)
        before = len(usernames)
        usernames = merge_usernames(usernames, discovered, max_discovered=args.max_discovered)
        print(
            f"{len(usernames)} creators total "
            f"({len(usernames) - before} added from trending)"
        )
    if not usernames:
        raise SystemExit("no usernames found in the input file")

    creators: list[CreatorRow] = []
    session = Session(impersonate="chrome")
    for index, username in enumerate(usernames, start=1):
        print(f"[{index}/{len(usernames)}] {username}", flush=True)
        creators.append(collect_creator(session, username, args.limit, args.delay))
        time.sleep(args.delay)

    write_reports(creators, Path(args.out))

if __name__ == "__main__":
    main()
