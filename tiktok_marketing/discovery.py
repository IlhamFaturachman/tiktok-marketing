"""Trending content discovery for TikTok marketing research.

Calls the public `/api/explore/item_list/` endpoint directly over HTTPS. No
browser, no feed scrolling, no video decoding. Each request returns up to 30
items; repeating it with the same device id yields fresh batches, so pagination
is a short loop instead of a rendered page.

Verified live against the Indonesian feed: `count` above 30 is rejected with
`statusCode 10201`, `cursor` is ignored unless the request is signed, and a
fixed `device_id` plus the literal `X-Bogus=1` the web page sends is enough to
keep receiving new batches. Four requests produced 104 unique items for one
category.

The feed is region-aware through the network/IP. There is no account, cookie,
or browser session in this path.

Usage:
    python discovery.py --categories all --pages 5 --out data/trending.json
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import random
import time
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from statistics import median

from curl_cffi import requests as http
from curl_cffi.requests.exceptions import RequestException

EXPLORE_API = "https://www.tiktok.com/api/explore/item_list/"
PAGE_SIZE = 30
MAX_PAGES = 10
DEVICE_ID = str(random.randint(10**18, 10**19 - 1))

# Category ids published by the page in webapp.explore.categoryList.
# 120 is the mixed "All" feed; the sweep excludes it so items are not
# collected twice under two labels.
CATEGORIES: dict[str, int] = {
    "all": 120,
    "shows": 101,
    "daily_life": 105,
    "singing_dancing": 119,
    "education": 116,
    "games": 103,
    "anime_comics": 100,
    "comedy": 104,
    "sports": 112,
    "society": 114,
    "relationship": 107,
    "cars": 115,
    "food": 111,
    "beauty_care": 102,
    "family": 106,
    "technology": 118,
    "animals": 113,
    "outfit": 109,
    "lipsync": 110,
    "drama": 108,
    "fitness_health": 117,
}

from .config import USER_AGENT

HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.tiktok.com/explore",
}
SESSION = http.Session(impersonate="chrome")


@dataclass
class TrendingItem:
    """One trending video, flattened for analysis."""

    video_id: str
    category: str
    description: str
    created_at: str
    author_username: str
    author_nickname: str
    author_followers: int
    play_count: int
    like_count: int
    comment_count: int
    share_count: int
    save_count: int
    duration: int
    platform: str = "tiktok"
    post_type: str = "video"
    repost_count: int | None = None
    total_engagement: int = 0
    hashtags: list[str] = field(default_factory=list)
    music_id: str = ""
    music_title: str = ""
    cover_url: str = ""
    language: str = ""
    video_url: str = ""
    author_url: str = ""
    engagement_rate: float = 0.0
    save_rate: float = 0.0
    share_rate: float = 0.0
    reach_ratio: float = 0.0


def parse_item(item: dict, category: str) -> TrendingItem | None:
    """Flatten one item_list entry, returning None when it lacks an id."""
    video_id = item.get("id")
    if not video_id:
        return None

    stats = item.get("stats") or {}
    author = item.get("author") or {}
    author_stats = item.get("authorStats") or {}
    video = item.get("video") or {}
    music = item.get("music") or {}

    created = item.get("createTime")
    created_iso = ""
    if isinstance(created, (int, float)) and created > 0:
        created_iso = datetime.fromtimestamp(created, tz=UTC).isoformat()

    hashtags = [
        str(entry.get("hashtagName") or entry.get("title") or "")
        for entry in (item.get("textExtra") or item.get("challenges") or [])
    ]

    author_username = str(author.get("uniqueId") or "")
    followers = int(author_stats.get("followerCount") or 0)
    plays = int(stats.get("playCount") or 0)
    likes = int(stats.get("diggCount") or 0)
    comments = int(stats.get("commentCount") or 0)
    shares = int(stats.get("shareCount") or 0)
    saves = int(stats.get("collectCount") or 0)

    def rate(numerator: int, denominator: int) -> float:
        return round(numerator / denominator * 100, 2) if denominator else 0.0

    video_url = f"https://www.tiktok.com/@{author_username}/video/{video_id}" if author_username else ""

    return TrendingItem(
        video_id=str(video_id),
        platform="tiktok",
        category=category,
        post_type="video",
        description=(item.get("desc") or "")[:300],
        created_at=created_iso,
        author_username=author_username,
        author_nickname=str(author.get("nickname") or ""),
        author_followers=followers,
        play_count=plays,
        like_count=likes,
        comment_count=comments,
        share_count=shares,
        repost_count=None,
        save_count=saves,
        total_engagement=likes + comments + shares + saves,
        duration=int(video.get("duration") or 0),
        hashtags=[t for t in hashtags if t][:15],
        music_id=str(music.get("id") or ""),
        music_title=str(music.get("title") or ""),
        cover_url=str(video.get("cover") or ""),
        language=str(item.get("textLanguage") or ""),
        video_url=video_url,
        author_url=f"https://www.tiktok.com/@{author_username}" if author_username else "",
        engagement_rate=rate(likes + comments + shares + saves, plays),
        save_rate=rate(saves, plays),
        share_rate=rate(shares, plays),
        reach_ratio=round(plays / followers, 2) if followers else 0.0,
    )


def response_params(category_id: int) -> dict[str, str]:
    """Build the query string the explore page itself sends."""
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
        "device_platform": "web_pc",
        "focus_state": "true",
        "from_page": "explore",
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
        "tz_name": "Asia/Jakarta",
        "webcast_language": "en",
        "categoryType": str(category_id),
        "device_id": DEVICE_ID,
        "X-Bogus": "1",
    }


def fetch_page(category_id: int, delay: float, attempts: int = 3) -> list[dict]:
    """Fetch one batch of up to PAGE_SIZE items, retrying transient failures.

    A non-JSON body is a challenge or block page. AGENTS.md treats a CAPTCHA as
    terminal for that URL, so it raises immediately instead of retrying: three
    requests against an already-challenged endpoint only escalate the block.
    """
    last_error: Exception | None = None
    payload: dict = {}
    for attempt in range(attempts):
        try:
            response = SESSION.get(
                EXPLORE_API,
                params=response_params(category_id),
                headers=HEADERS,
                timeout=30,
            )
            response.raise_for_status()
        except RequestException as exc:
            last_error = exc
            if attempt < attempts - 1:
                time.sleep(delay * (attempt + 1))
            continue
        try:
            payload = response.json()
        except ValueError as exc:
            raise RuntimeError(
                f"non-JSON response, likely a challenge page: {exc}"
            ) from None
        break
    else:
        raise RuntimeError(f"request failed after {attempts} attempts: {last_error}")

    status = payload.get("statusCode", 0)
    if status != 0:
        message = payload.get("status_msg") or "unknown error"
        raise RuntimeError(f"API status {status}: {message}")
    return payload.get("itemList") or []


def collect_category(label: str, category_id: int, pages: int, delay: float) -> list[TrendingItem]:
    """Request several batches for one category and keep unique items."""
    items: list[TrendingItem] = []
    seen: set[str] = set()
    dry_pages = 0

    for page in range(1, pages + 1):
        raw = fetch_page(category_id, delay)
        fresh = 0
        for entry in raw:
            parsed = parse_item(entry, label)
            if parsed and parsed.video_id not in seen:
                seen.add(parsed.video_id)
                items.append(parsed)
                fresh += 1
        print(f"  page {page}: {len(raw)} items, {fresh} new", flush=True)
        if fresh == 0:
            dry_pages += 1
            if dry_pages >= 2:
                break
        else:
            dry_pages = 0
        if page < pages:
            time.sleep(delay)

    return items


def dedupe_items(items: list[TrendingItem]) -> list[TrendingItem]:
    """Keep the first occurrence of each video_id, preserving order."""
    seen: set[str] = set()
    unique: list[TrendingItem] = []
    for item in items:
        if item.video_id in seen:
            continue
        seen.add(item.video_id)
        unique.append(item)
    return unique


def selected_categories(spec: str) -> list[tuple[str, int]]:
    """Resolve the --categories spec to validated (key, category id) pairs.

    'all' means every real category, excluding the mixed 'all' feed (id 120)
    so the whole feed is not collected once per category.
    """
    if spec == "all":
        return [(key, value) for key, value in CATEGORIES.items() if key != "all"]
    selected: list[tuple[str, int]] = []
    for name in spec.split(","):
        key = name.strip().lower().replace(" ", "_")
        if key not in CATEGORIES:
            raise SystemExit(f"unknown category: {name}")
        selected.append((key, CATEGORIES[key]))
    return selected


def summarize(items: list[TrendingItem], top_n: int = 20) -> dict:
    """Build the marketing-facing summary: hashtags, sounds, creators, leaders."""
    hashtags = Counter(tag for item in items for tag in item.hashtags)
    sounds = Counter(item.music_title for item in items if item.music_title)
    creators = Counter(item.author_username for item in items if item.author_username)
    languages = Counter(item.language for item in items if item.language)

    def top(counter: Counter, limit: int) -> list[dict]:
        return [{"value": value, "count": count} for value, count in counter.most_common(limit)]

    category_detail: dict[str, dict] = {}
    for key in sorted({item.category for item in items}):
        group = [item for item in items if item.category == key]
        creator_counts = Counter(item.author_username for item in group if item.author_username)
        creator_views: dict[str, int] = {}
        for item in group:
            if item.author_username:
                creator_views[item.author_username] = (
                    creator_views.get(item.author_username, 0) + item.play_count
                )
        category_detail[key] = {
            "items": len(group),
            "post_types": dict(Counter(item.post_type for item in group)),
            "median_views": median(item.play_count for item in group) if group else 0,
            "total_views": sum(item.play_count for item in group),
            "top_videos": [
                {
                    "video_id": item.video_id,
                    "video_url": item.video_url,
                    "author": item.author_username,
                    "views": item.play_count,
                    "engagement_rate": item.engagement_rate,
                    "description": item.description[:120],
                }
                for item in sorted(group, key=lambda i: i.play_count, reverse=True)[:10]
            ],
            "top_hashtags": top(
                Counter(tag for item in group for tag in item.hashtags), 5
            ),
            "top_sounds": top(
                Counter(item.music_title for item in group if item.music_title), 5
            ),
            "top_creators": [
                {
                    "value": name,
                    "count": count,
                    "total_views": creator_views.get(name, 0),
                }
                for name, count in creator_counts.most_common(5)
            ],
        }

    return {
        "total_items": len(items),
        "by_category": dict(Counter(item.category for item in items)),
        "by_category_detail": category_detail,
        "languages": dict(languages.most_common(10)),
        "top_hashtags": top(hashtags, top_n),
        "top_sounds": top(sounds, top_n),
        "top_creators": top(creators, top_n),
        "top_by_views": [
            {
                "video_id": item.video_id,
                "author": item.author_username,
                "views": item.play_count,
                "likes": item.like_count,
                "category": item.category,
                "description": item.description[:120],
            }
            for item in sorted(items, key=lambda i: i.play_count, reverse=True)[:top_n]
        ],
    }


CSV_COLUMNS = [
    "video_id",
    "platform",
    "video_url",
    "category",
    "post_type",
    "author_username",
    "author_url",
    "author_followers",
    "description",
    "created_at",
    "play_count",
    "like_count",
    "comment_count",
    "share_count",
    "repost_count",
    "save_count",
    "total_engagement",
    "engagement_rate",
    "save_rate",
    "share_rate",
    "reach_ratio",
    "duration",
    "language",
    "hashtags",
    "music_title",
]

def write_csv(items: list[TrendingItem], out_path: Path) -> None:
    """Write the flat CSV sibling of the JSON output."""
    csv_path = out_path.with_suffix(".csv")
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        for item in items:
            row = asdict(item)
            row["hashtags"] = "|".join(item.hashtags)
            writer.writerow({column: row[column] for column in CSV_COLUMNS})

def main() -> None:
    parser = argparse.ArgumentParser(description="Collect TikTok trending content by category.")
    parser.add_argument(
        "--categories",
        default="all",
        help="Comma separated category names, or 'all' for every category",
    )
    parser.add_argument(
        "--pages",
        type=int,
        default=4,
        help=f"API batches per category (up to {PAGE_SIZE} items each, max {MAX_PAGES})",
    )
    parser.add_argument("--out", default="data/trending.json", help="Output JSON path")
    parser.add_argument(
        "--delay",
        type=float,
        default=float(os.environ.get("TT_DELAY", "2.5")),
        help="Seconds between API requests",
    )
    args = parser.parse_args()

    if args.delay < 2.5:
        parser.error("--delay must be at least 2.5 seconds")
    if not 1 <= args.pages <= MAX_PAGES:
        parser.error(f"--pages must be between 1 and {MAX_PAGES}")

    selected = selected_categories(args.categories)
    all_items: list[TrendingItem] = []

    for index, (name, category_id) in enumerate(selected):
        if index:
            # Keep the documented inter-request floor across category
            # boundaries too, not only between pages of one category.
            time.sleep(args.delay)
        print(f"collecting {name} ({category_id})", flush=True)
        try:
            items = collect_category(name, category_id, args.pages, args.delay)
        except Exception as exc:  # noqa: BLE001 - one category must not abort the sweep
            print(f"  failed: {type(exc).__name__}: {exc}", flush=True)
            continue
        print(f"  {len(items)} unique items", flush=True)
        all_items.extend(items)

    all_items = dedupe_items(all_items)

    if not all_items:
        raise SystemExit("no items collected - the feed may be gated for this network")

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "collected_at": datetime.now(UTC).isoformat(),
        "summary": summarize(all_items),
        "items": [asdict(item) for item in all_items],
    }
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    write_csv(all_items, out_path)

    summary = payload["summary"]
    print(f"\nwrote {out_path} with {len(all_items)} items")
    print("by category:", summary["by_category"])
    print("top hashtags:", ", ".join(h["value"] for h in summary["top_hashtags"][:10]))
    print("top sounds:", ", ".join(s["value"][:30] for s in summary["top_sounds"][:5]))


if __name__ == "__main__":
    main()
