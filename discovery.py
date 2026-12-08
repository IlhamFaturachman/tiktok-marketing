"""Trending content discovery for TikTok marketing research.

Drives the public /explore feed in a real browser and captures the
`/api/explore/item_list/` responses the page itself issues. Each response holds
the full item payload: play/like/comment/share counts, author stats, hashtags,
music, duration, and cover art.

The feed is region-aware: TikTok decides the region from your network/IP
address, not from the browser timezone. The timezone_id below only affects
how timestamps are displayed, so point it at the market you are studying.

Usage:
    python discovery.py --categories all --scrolls 8 --out data/trending.json
"""

from __future__ import annotations

import argparse
import json
import os
import urllib.parse
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from playwright.sync_api import sync_playwright

EXPLORE_URL = "https://www.tiktok.com/explore"
ITEM_LIST_MARKER = "/api/explore/item_list/"

# Category ids as published by the page itself in webapp.explore.categoryList.
# The chip label is what the page renders; the id is what the API receives.
CATEGORIES: dict[str, tuple[str, int]] = {
    "all": ("All", 120),
    "shows": ("Shows", 101),
    "daily_life": ("Daily Life", 105),
    "singing_dancing": ("Singing & Dancing", 119),
    "education": ("Education", 116),
    "games": ("Games", 103),
    "anime_comics": ("Anime & Comics", 100),
    "comedy": ("Comedy", 104),
    "sports": ("Sports", 112),
    "society": ("Society", 114),
    "relationship": ("Relationship", 107),
    "cars": ("Cars", 115),
    "food": ("Food", 111),
    "beauty_care": ("Beauty Care", 102),
    "family": ("Family", 106),
    "technology": ("Technology", 118),
    "animals": ("Animals", 113),
    "outfit": ("Outfit", 109),
    "lipsync": ("Lipsync", 110),
    "drama": ("Drama", 108),
    "fitness_health": ("Fitness & Health", 117),
}

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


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
    hashtags: list[str] = field(default_factory=list)
    music_id: str = ""
    music_title: str = ""
    cover_url: str = ""
    language: str = ""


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
        created_iso = datetime.fromtimestamp(created, tz=timezone.utc).isoformat()

    hashtags = [
        str(entry.get("hashtagName") or entry.get("title") or "")
        for entry in (item.get("textExtra") or item.get("challenges") or [])
    ]

    return TrendingItem(
        video_id=str(video_id),
        category=category,
        description=(item.get("desc") or "")[:300],
        created_at=created_iso,
        author_username=str(author.get("uniqueId") or ""),
        author_nickname=str(author.get("nickname") or ""),
        author_followers=int(author_stats.get("followerCount") or 0),
        play_count=int(stats.get("playCount") or 0),
        like_count=int(stats.get("diggCount") or 0),
        comment_count=int(stats.get("commentCount") or 0),
        share_count=int(stats.get("shareCount") or 0),
        save_count=int(stats.get("collectCount") or 0),
        duration=int(video.get("duration") or 0),
        hashtags=[t for t in hashtags if t][:15],
        music_id=str(music.get("id") or ""),
        music_title=str(music.get("title") or ""),
        cover_url=str(video.get("cover") or ""),
        language=str(item.get("textLanguage") or ""),
    )


def capture_bodies(page, sink: list[tuple[str, dict]]):
    """Register a response listener that appends (url, payload) for every item_list response.

    Returns the handler so the caller can remove the listener afterwards.
    """

    def on_response(response):
        if ITEM_LIST_MARKER not in response.url:
            return
        try:
            sink.append((response.url, response.json()))
        except Exception:
            pass  # a gated or empty response is simply skipped

    page.on("response", on_response)
    return on_response


def current_category(category_type: int) -> str:
    """Map a category id back to its short name for labelling."""
    for name, (_, category_id) in CATEGORIES.items():
        if category_id == category_type:
            return name
    return f"cat_{category_type}"


def collect_category(page, label: str, chip: str, category_id: int, scrolls: int, delay: float) -> list[TrendingItem]:
    """Load one explore category and paginate it by scrolling."""
    captured: list[tuple[str, dict]] = []
    handler = capture_bodies(page, captured)

    try:
        page.goto(EXPLORE_URL, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(9000)

        if category_id != CATEGORIES["all"][1]:
            clicked = page.evaluate(
                """(target) => {
                    const chips = [...document.querySelectorAll('div[class*=chip]')];
                    const chip = chips.find(el => el.innerText.trim() === target);
                    if (!chip) return false;
                    chip.click();
                    return true;
                }""",
                chip,
            )
            if not clicked:
                print(f"  chip not found: {chip}", flush=True)
                return []
            page.wait_for_timeout(7000)

        for _ in range(scrolls):
            try:
                page.locator('a[href*="/video/"]').last.scroll_into_view_if_needed(timeout=8000)
            except Exception:
                break
            page.wait_for_timeout(int(delay * 1000))

        items: list[TrendingItem] = []
        seen: set[str] = set()
        for url, payload in captured:
            query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
            category_type = int(query.get("categoryType", ["0"])[0])
            if current_category(category_type) != label:
                continue
            for raw in payload.get("itemList") or []:
                parsed = parse_item(raw, label)
                if parsed and parsed.video_id not in seen:
                    seen.add(parsed.video_id)
                    items.append(parsed)
        return items
    finally:
        page.remove_listener("response", handler)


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

def selected_categories(spec: str) -> list[tuple[str, tuple[str, int]]]:
    """Resolve the --categories spec to validated (key, (chip, id)) pairs.

    'all' means every real category, excluding the pseudo-category 'all'
    itself (id 120) so the whole feed is not collected once per category.
    """
    if spec == "all":
        return [(key, value) for key, value in CATEGORIES.items() if key != "all"]
    selected: list[tuple[str, tuple[str, int]]] = []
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

    return {
        "total_items": len(items),
        "by_category": dict(Counter(item.category for item in items)),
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


def main() -> None:
    parser = argparse.ArgumentParser(description="Collect TikTok trending content by category.")
    parser.add_argument(
        "--categories",
        default="all",
        help="Comma separated category names, or 'all' for every category",
    )
    parser.add_argument("--scrolls", type=int, default=8, help="Pagination scrolls per category")
    parser.add_argument("--out", default="data/trending.json", help="Output JSON path")
    parser.add_argument(
        "--delay",
        type=float,
        default=float(os.environ.get("TT_DELAY", "2.5")),
        help="Seconds between scroll steps",
    )
    parser.add_argument("--headless", action="store_true", help="Run the browser headless")
    args = parser.parse_args()

    if args.delay < 2.5:
        parser.error("--delay must be at least 2.5 seconds")

    selected = selected_categories(args.categories)

    all_items: list[TrendingItem] = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=args.headless)
        context = browser.new_context(
            user_agent=USER_AGENT,
            locale=os.environ.get("TT_LOCALE", "en-US"),
            timezone_id="Asia/Jakarta",
        )
        page = context.new_page()

        for name, (chip, category_id) in selected:
            print(f"collecting {name} ({category_id})", flush=True)
            try:
                items = collect_category(page, name, chip, category_id, args.scrolls, args.delay)
            except Exception as exc:
                print(f"  failed: {type(exc).__name__}: {exc}", flush=True)
                continue
            print(f"  {len(items)} items", flush=True)
            all_items.extend(items)

        browser.close()

    all_items = dedupe_items(all_items)

    if not all_items:
        raise SystemExit("no items collected - the feed may be gated for this network")

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "collected_at": datetime.now(timezone.utc).isoformat(),
        "summary": summarize(all_items),
        "items": [asdict(item) for item in all_items],
    }
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    summary = payload["summary"]
    print(f"\nwrote {out_path} with {len(all_items)} items")
    print("by category:", summary["by_category"])
    print("top hashtags:", ", ".join(h["value"] for h in summary["top_hashtags"][:10]))
    print("top sounds:", ", ".join(s["value"][:30] for s in summary["top_sounds"][:5]))


if __name__ == "__main__":
    main()
