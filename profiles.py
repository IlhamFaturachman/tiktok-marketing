"""Creator engagement collector for TikTok marketing research.

Produces one row per creator with the metrics a marketing team uses to decide
whether to work with them: follower count, average and median views, engagement
rate, posting cadence, and the hashtags they actually use.

Two data sources are combined because neither is complete on its own:

1. yt-dlp against the public profile feed gives per-video metrics (views, likes,
   comments, shares, duration, publish timestamp). This is reliable and
   unauthenticated.
2. A rendered profile page gives the follower and total-like counters. These
   render in the header before the video grid is gated, so they survive even
   when the grid itself is CAPTCHA-blocked.

Usage:
    python profiles.py --users data/creators.txt --limit 30 --out data/creators.csv
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import statistics
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from common import hashtags_from_text, iso_from_timestamp, parse_count, profile_metadata
from playwright.sync_api import sync_playwright

DEFAULT_DELAY = 2.5
LOCALE = os.environ.get("TT_LOCALE", "en-US")
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


@dataclass
class VideoRow:
    """One video as returned by the public feed."""

    video_id: str
    description: str
    created_at: str
    view_count: int
    like_count: int
    comment_count: int
    share_count: int
    duration: int
    hashtags: list[str] = field(default_factory=list)
    music_title: str = ""
    save_count: int = 0


@dataclass
class CreatorRow:
    """Aggregated creator metrics for the marketing report."""

    username: str
    status: str
    nickname: str = ""
    followers: int = 0
    total_likes: int = 0
    video_count_sampled: int = 0
    avg_views: int = 0
    median_views: int = 0
    max_views: int = 0
    min_views: int = 0
    avg_likes: int = 0
    avg_comments: int = 0
    engagement_rate: float = 0.0
    views_per_follower: float = 0.0
    posts_per_week: float = 0.0
    days_since_last_post: int = -1
    top_hashtags: str = ""
    videos: list[VideoRow] = field(default_factory=list)


def fetch_profile(username: str, limit: int, delay: float) -> dict | None:
    """Pull the flat playlist for a profile through yt-dlp."""
    cmd = [
        sys.executable,
        "-m",
        "yt_dlp",
        "--flat-playlist",
        "--playlist-end",
        str(limit),
        "--impersonate",
        "chrome",
        "--no-warnings",
        "--ignore-errors",
        "-J",
        f"https://www.tiktok.com/@{username}",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=240)
    except subprocess.TimeoutExpired:
        return None
    finally:
        time.sleep(delay)
    if not proc.stdout.strip():
        return None
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError:
        return None


def fetch_header(page, username: str, delay: float) -> dict:
    """Read the follower and like counters from a rendered profile page.

    Waits for the follower counter element explicitly; returns {} (empty
    counters) when it never appears, e.g. behind a CAPTCHA gate.
    """
    try:
        page.goto(f"https://www.tiktok.com/@{username}", wait_until="domcontentloaded", timeout=60000)
        try:
            page.wait_for_selector('[data-e2e="followers-count"]', timeout=15000)
        except Exception:
            pass
        page.wait_for_timeout(1000)
        return profile_metadata(page)
    except Exception:
        return {}
    finally:
        time.sleep(delay)


def build_creator(username: str, doc: dict, header: dict) -> CreatorRow:
    """Turn a yt-dlp playlist document plus header counters into a creator row.

    Engagement rate is (likes + comments + shares + saves) / views * 100,
    computed over the sampled videos only.
    """
    entries = [e for e in (doc.get("entries") or []) if e and e.get("id")]
    if not entries:
        return CreatorRow(username=username, status="no_public_videos")

    videos: list[VideoRow] = []
    for entry in entries:
        description = entry.get("description") or entry.get("title") or ""
        videos.append(
            VideoRow(
                video_id=str(entry.get("id")),
                description=description[:200],
                created_at=iso_from_timestamp(entry.get("timestamp")),
                view_count=int(entry.get("view_count") or 0),
                like_count=int(entry.get("like_count") or 0),
                comment_count=int(entry.get("comment_count") or 0),
                share_count=int(entry.get("repost_count") or 0),
                save_count=int(entry.get("save_count") or 0),
                duration=int(entry.get("duration") or 0),
                hashtags=hashtags_from_text(description)[:15],
                music_title=str(entry.get("track") or ""),
            )
        )

    views = [v.view_count for v in videos]
    likes = [v.like_count for v in videos]
    comments = [v.comment_count for v in videos]

    followers = parse_count(header.get("followers", ""))
    total_likes = parse_count(header.get("likes", ""))

    total_views = sum(views)
    total_interactions = (
        sum(likes) + sum(comments) + sum(v.share_count for v in videos) + sum(v.save_count for v in videos)
    )
    engagement = round((total_interactions / total_views) * 100, 2) if total_views else 0.0
    per_follower = round(statistics.fmean(views) / followers, 2) if followers and views else 0.0

    tag_counter: dict[str, int] = {}
    for video in videos:
        for tag in video.hashtags:
            tag_counter[tag] = tag_counter.get(tag, 0) + 1
    top_tags = ", ".join(
        tag for tag, _ in sorted(tag_counter.items(), key=lambda kv: kv[1], reverse=True)[:8]
    )

    return CreatorRow(
        username=username,
        status="partial" if followers == 0 else "ok",
        nickname=str(header.get("nickname", "")),
        followers=followers,
        total_likes=total_likes,
        video_count_sampled=len(videos),
        avg_views=int(statistics.fmean(views)),
        median_views=int(statistics.median(views)),
        max_views=max(views),
        min_views=min(views),
        avg_likes=int(statistics.fmean(likes)),
        avg_comments=int(statistics.fmean(comments)),
        engagement_rate=engagement,
        views_per_follower=per_follower,
        top_hashtags=top_tags,
        videos=videos,
    )


def cadence(videos: list[VideoRow]) -> tuple[float, int]:
    """Return posts per week and days since the newest post.

    posts_per_week of -1.0 means the sampled window is insufficient: fewer
    than two timestamps or a span shorter than seven days. days_since_last_post
    is still reported whenever at least one timestamp exists. Otherwise
    posts_per_week is (n - 1) / span_days * 7 over the fractional span between
    the oldest and newest sampled post.
    """
    stamps = sorted(v.created_at for v in videos if v.created_at)
    if not stamps:
        return -1.0, -1
    dates = [datetime.fromisoformat(s) for s in stamps]
    since_last = (datetime.now(timezone.utc) - dates[-1]).days
    if len(dates) < 2:
        return -1.0, since_last
    span_days = (dates[-1] - dates[0]).total_seconds() / 86400
    if span_days < 7.0:
        return -1.0, since_last
    per_week = round((len(dates) - 1) / span_days * 7, 2)
    return per_week, since_last


def write_reports(creators: list[CreatorRow], out_csv: Path) -> None:
    """Write the CSV summary plus the raw JSON beside it."""
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    json_path = out_csv.with_suffix(".json")

    for creator in creators:
        creator.posts_per_week, creator.days_since_last_post = cadence(creator.videos)

    json_path.write_text(
        json.dumps([asdict(c) for c in creators], ensure_ascii=False, indent=2), encoding="utf-8"
    )

    columns = [
        "username",
        "nickname",
        "status",
        "followers",
        "total_likes",
        "video_count_sampled",
        "avg_views",
        "median_views",
        "max_views",
        "min_views",
        "avg_likes",
        "avg_comments",
        "engagement_rate",
        "views_per_follower",
        "posts_per_week",
        "days_since_last_post",
        "top_hashtags",
    ]
    with out_csv.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for creator in creators:
            row = asdict(creator)
            row.pop("videos", None)
            writer.writerow({k: row.get(k, "") for k in columns})

    print(f"wrote {out_csv} and {json_path}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Collect TikTok creator engagement metrics.")
    parser.add_argument("--users", required=True, help="File with one username per line")
    parser.add_argument("--limit", type=int, default=30, help="Videos to sample per creator")
    parser.add_argument("--out", default="data/creators.csv", help="Output CSV path")
    parser.add_argument(
        "--delay",
        type=float,
        default=float(os.environ.get("TT_DELAY", DEFAULT_DELAY)),
        help="Seconds between requests (minimum 2.5)",
    )
    parser.add_argument("--headless", action="store_true", help="Run the browser headless")
    args = parser.parse_args()
    if args.delay < DEFAULT_DELAY:
        parser.error(f"--delay must be at least {DEFAULT_DELAY} seconds")

    usernames = [
        line.strip().lstrip("@")
        for line in Path(args.users).read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]
    if not usernames:
        raise SystemExit("no usernames found in the input file")

    creators: list[CreatorRow] = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=args.headless)
        context = browser.new_context(user_agent=USER_AGENT, locale=LOCALE)
        page = context.new_page()

        for index, username in enumerate(usernames, start=1):
            print(f"[{index}/{len(usernames)}] {username}", flush=True)
            doc = fetch_profile(username, args.limit, args.delay)
            if doc is None:
                creators.append(CreatorRow(username=username, status="unreachable"))
                continue
            header = fetch_header(page, username, args.delay)
            creators.append(build_creator(username, doc, header))

        browser.close()

    write_reports(creators, Path(args.out))


if __name__ == "__main__":
    main()
