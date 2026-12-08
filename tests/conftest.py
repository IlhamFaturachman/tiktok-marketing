"""Shared fixtures: disposable test database and a small deterministic dataset."""

from __future__ import annotations

import csv
import json
import os
from collections import Counter
from pathlib import Path
from statistics import median

import psycopg
import pytest
from psycopg.rows import dict_row

from tiktok_marketing.db import apply_schema
from tiktok_marketing.loader import CREATOR_COLUMNS, POST_COLUMNS, load_all

TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql://postgres@127.0.0.1:5433/tiktok_marketing_test",
)

COLLECTED_AT = "2026-12-01T00:00:00+00:00"
SNAPSHOT_ID = "20261201T000000Z"
PREVIOUS_SNAPSHOT_ID = "20261130T000000Z"
AUTHOR = "chef_amel"
VERIFICATION_GENERATED_AT = "2026-12-01T01:00:00+00:00"


@pytest.fixture(scope="session")
def db_conn():
    """One connection to the test database; skip the suite when unreachable."""
    try:
        conn = psycopg.connect(TEST_DATABASE_URL, row_factory=dict_row, autocommit=True)
    except psycopg.OperationalError as exc:
        pytest.skip(f"test database unreachable at {TEST_DATABASE_URL}: {exc}")
    try:
        apply_schema(conn)
    except psycopg.OperationalError as exc:
        conn.close()
        pytest.skip(f"could not apply schema to test database: {exc}")
    yield conn
    conn.close()


@pytest.fixture(autouse=True)
def clean_tables(db_conn):
    """Give every test empty tables."""
    db_conn.execute(
        "TRUNCATE snapshots, trending_items, creators, creator_posts, "
        "verification_runs, diffs RESTART IDENTITY CASCADE"
    )
    yield


def _trending_item(video_id, category, post_type, views, likes, comments, shares,
                   saves, created_at, duration, hashtags, music_id, music_title):
    return {
        "video_id": video_id,
        "platform": "tiktok",
        "category": category,
        "post_type": post_type,
        "description": f"{video_id} caption",
        "created_at": created_at,
        "author_username": AUTHOR,
        "author_nickname": "Chef Amel",
        "author_followers": 12000,
        "play_count": views,
        "like_count": likes,
        "comment_count": comments,
        "share_count": shares,
        "save_count": saves,
        "repost_count": None,
        "total_engagement": likes + comments + shares + saves,
        "engagement_rate": round((likes + comments + shares + saves) / views * 100, 2),
        "save_rate": round(saves / views * 100, 2),
        "share_rate": round(shares / views * 100, 2),
        "reach_ratio": round(views / 12000, 2),
        "duration": duration,
        "language": "en",
        "hashtags": hashtags,
        "music_id": music_id,
        "music_title": music_title,
        "cover_url": f"https://cdn.example/cover/{video_id}.jpg",
        "video_url": f"https://www.tiktok.com/@{AUTHOR}/video/{video_id}",
        "author_url": f"https://www.tiktok.com/@{AUTHOR}",
    }


def _discovery_payload() -> dict:
    items = [
        _trending_item("101", "food", "video", 10000, 500, 100, 50, 200,
                       "2026-11-29T10:00:00+00:00", 30,
                       ["food", "streetfood"], "7300", "Kitchen Groove"),
        _trending_item("102", "food", "video", 50000, 3000, 200, 300, 900,
                       "2026-11-30T12:00:00+00:00", 45,
                       ["food"], "7300", "Kitchen Groove"),
        _trending_item("103", "beauty_care", "carousel", 20000, 1500, 90, 120, 400,
                       "2026-11-30T18:00:00+00:00", 0,
                       ["skincare"], "7400", "Beauty Beat"),
    ]

    def top(counter: Counter, limit: int) -> list[dict]:
        return [{"value": value, "count": count}
                for value, count in counter.most_common(limit)]

    def detail(items: list[dict]) -> dict:
        creators = Counter(i["author_username"] for i in items)
        return {
            "items": len(items),
            "post_types": dict(Counter(i["post_type"] for i in items)),
            "median_views": median(i["play_count"] for i in items),
            "total_views": sum(i["play_count"] for i in items),
            "top_videos": [
                {"video_id": i["video_id"], "video_url": i["video_url"],
                 "author": i["author_username"], "views": i["play_count"],
                 "engagement_rate": i["engagement_rate"],
                 "description": i["description"][:120]}
                for i in sorted(items, key=lambda x: x["play_count"], reverse=True)
            ],
            "top_hashtags": top(
                Counter(t for i in items for t in i["hashtags"]), 5),
            "top_sounds": top(
                Counter(i["music_title"] for i in items if i["music_title"]), 5),
            "top_creators": [
                {"value": name, "count": count,
                 "total_views": sum(i["play_count"] for i in items
                                    if i["author_username"] == name)}
                for name, count in creators.most_common(5)
            ],
        }

    food = [i for i in items if i["category"] == "food"]
    beauty = [i for i in items if i["category"] == "beauty_care"]
    summary = {
        "total_items": len(items),
        "by_category": dict(Counter(i["category"] for i in items)),
        "by_category_detail": {"food": detail(food), "beauty_care": detail(beauty)},
        "languages": {"en": 3},
        "top_hashtags": top(Counter(t for i in items for t in i["hashtags"]), 20),
        "top_sounds": top(Counter(i["music_title"] for i in items), 20),
        "top_creators": top(Counter(i["author_username"] for i in items), 20),
        "top_by_views": [
            {"video_id": i["video_id"], "author": i["author_username"],
             "views": i["play_count"], "likes": i["like_count"],
             "category": i["category"], "description": i["description"][:120]}
            for i in sorted(items, key=lambda x: x["play_count"], reverse=True)
        ],
    }
    return {"collected_at": COLLECTED_AT, "summary": summary, "items": items}


def _creators_rows() -> list[dict]:
    return [
        {
            "username": AUTHOR,
            "nickname": "Chef Amel",
            "status": "ok",
            "followers": 12000,
            "total_likes": 250000,
            "post_count_sampled": 2,
            "post_type_counts": "video:1, carousel:1",
            "avg_views": 33500,
            "median_views": 33500,
            "max_views": 45000,
            "min_views": 22000,
            "avg_likes": 2250,
            "avg_comments": 145,
            "avg_shares": 210,
            "avg_saves": 650,
            "total_engagement": 6510,
            "engagement_rate": "9.29",
            "views_per_follower": "2.79",
            "posts_per_week": "3.5",
            "days_since_last_post": 2,
            "top_hashtags": "food, skincare",
        }
    ]


def _posts_rows() -> list[dict]:
    return [
        {
            "platform": "tiktok",
            "username": AUTHOR,
            "post_id": "post_video_1",
            "post_type": "video",
            "image_count": 0,
            "post_url": f"https://www.tiktok.com/@{AUTHOR}/video/post_video_1",
            "author_nickname": "Chef Amel",
            "followers": 12000,
            "description": "Nasi goreng recipe",
            "created_at": "2026-11-30T09:00:00+00:00",
            "views": 45000,
            "likes": 3000,
            "comments": 200,
            "shares": 300,
            "saves": 900,
            "reposts": "",
            "total_engagement": 4400,
            "engagement_rate": "9.78",
            "save_rate": "2.0",
            "share_rate": "0.67",
            "reach_ratio": "3.75",
            "duration": 45,
            "hashtags": "food",
            "music_title": "Kitchen Groove",
        },
        {
            "platform": "tiktok",
            "username": AUTHOR,
            "post_id": "post_carousel_1",
            "post_type": "carousel",
            "image_count": 2,
            "post_url": f"https://www.tiktok.com/@{AUTHOR}/video/post_carousel_1",
            "author_nickname": "Chef Amel",
            "followers": 12000,
            "description": "Skincare routine",
            "created_at": "2026-11-28T09:00:00+00:00",
            "views": 22000,
            "likes": 1500,
            "comments": 90,
            "shares": 120,
            "saves": 400,
            "reposts": "",
            "total_engagement": 2110,
            "engagement_rate": "9.59",
            "save_rate": "1.82",
            "share_rate": "0.55",
            "reach_ratio": "1.83",
            "duration": 0,
            "hashtags": "skincare",
            "music_title": "Beauty Beat",
        },
    ]


def _diff_payload() -> dict:
    return {
        "current_snapshot": SNAPSHOT_ID,
        "previous_snapshot": PREVIOUS_SNAPSHOT_ID,
        "current_collected_at": COLLECTED_AT,
        "previous_collected_at": "2026-11-30T00:00:00+00:00",
        "window_hours": 24.0,
        "counts": {"new": 3, "dropped": 0, "gainers": 0},
        "new": [],
        "dropped": [],
        "gainers": [],
        "note": "test diff",
    }


def _verification_payload() -> dict:
    return {
        "generated_at": VERIFICATION_GENERATED_AT,
        "input": "data/trending.json",
        "sample_size": 3,
        "summary": {"checked": 3, "matched": 2, "mismatched": 1,
                    "failed": 0, "unsupported": 0},
        "items": [],
    }


def _write_csv(path: Path, rows: list[dict], columns: list[str]) -> None:
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=columns)
        writer.writeheader()
        for row in rows:
            writer.writerow({col: row.get(col, "") for col in columns})


@pytest.fixture()
def small_dataset(db_conn, clean_tables, tmp_path):
    """Write the fixture artifacts and load them; return paths and counts."""
    paths = {
        "snapshot": tmp_path / "trending.json",
        "creators": tmp_path / "creators.csv",
        "posts": tmp_path / "creators_posts.csv",
        "diff": tmp_path / "latest_diff.json",
        "verification": tmp_path / "verification.json",
    }

    paths["snapshot"].write_text(
        json.dumps(_discovery_payload(), ensure_ascii=False), encoding="utf-8")
    _write_csv(paths["creators"], _creators_rows(), CREATOR_COLUMNS)
    _write_csv(paths["posts"], _posts_rows(), POST_COLUMNS)
    paths["diff"].write_text(
        json.dumps(_diff_payload(), ensure_ascii=False), encoding="utf-8")
    paths["verification"].write_text(
        json.dumps(_verification_payload(), ensure_ascii=False), encoding="utf-8")

    counts = load_all(
        db_conn,
        snapshot_path=paths["snapshot"],
        creators_path=paths["creators"],
        posts_path=paths["posts"],
        diff_path=paths["diff"],
        verification_path=paths["verification"],
    )
    return {
        "paths": paths,
        "counts": counts,
        "snapshot_id": SNAPSHOT_ID,
    }
