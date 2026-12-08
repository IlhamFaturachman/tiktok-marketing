"""Unit tests for discovery.parse_item, discovery.summarize, profiles.parse_post,
profiles.cadence, and timeutils.iso_from_timestamp."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from tiktok_marketing.discovery import parse_item, summarize
from tiktok_marketing.profiles import PostRow, cadence, parse_post
from tiktok_marketing.timeutils import iso_from_timestamp

# --- discovery.parse_item -----------------------------------------------------


def _explore_item(**overrides) -> dict:
    entry = {
        "id": "7301234567890",
        "desc": "Nasi goreng recipe #food #streetfood",
        "createTime": 1700000000,
        "textLanguage": "en",
        "stats": {
            "playCount": 100000,
            "diggCount": 10000,
            "commentCount": 500,
            "shareCount": 200,
            "collectCount": 1000,
        },
        "author": {"uniqueId": "chef_amel", "nickname": "Chef Amel"},
        "authorStats": {"followerCount": 50000},
        "video": {"duration": 42, "cover": "https://cdn.example/cover.jpg"},
        "music": {"id": "7300", "title": "Kitchen Groove"},
        "textExtra": [
            {"hashtagName": "food"},
            {"hashtagName": "streetfood"},
            {"hashtagName": ""},
        ],
    }
    entry.update(overrides)
    return entry


def test_parse_item_urls():
    item = parse_item(_explore_item(), "food")
    assert item is not None
    assert item.video_url == "https://www.tiktok.com/@chef_amel/video/7301234567890"
    assert item.author_url == "https://www.tiktok.com/@chef_amel"
    assert item.cover_url == "https://cdn.example/cover.jpg"


def test_parse_item_urls_without_author():
    item = parse_item(_explore_item(author={}), "food")
    assert item is not None
    assert item.video_url == ""
    assert item.author_url == ""


def test_parse_item_rates():
    item = parse_item(_explore_item(), "food")
    assert item is not None
    # engagement = 10000 + 500 + 200 + 1000 = 11700 on 100000 views -> 11.7
    assert item.engagement_rate == 11.7
    assert item.save_rate == 1.0
    assert item.share_rate == 0.2
    # reach_ratio = 100000 / 50000 followers = 2.0
    assert item.reach_ratio == 2.0


def test_parse_item_rates_zero_views():
    entry = _explore_item()
    entry["stats"]["playCount"] = 0
    item = parse_item(entry, "food")
    assert item is not None
    assert item.engagement_rate == 0.0
    assert item.save_rate == 0.0
    assert item.share_rate == 0.0
    assert item.reach_ratio == 0.0


def test_parse_item_no_id_returns_none():
    assert parse_item({"desc": "no id"}, "food") is None


# --- discovery.summarize ------------------------------------------------------


def _summary_item(video_id, category, author, views, hashtags, music_title,
                  language="en"):
    from tiktok_marketing.discovery import TrendingItem

    return TrendingItem(
        video_id=video_id,
        category=category,
        description=f"{video_id} caption",
        created_at="2026-11-30T00:00:00+00:00",
        author_username=author,
        author_nickname=author,
        author_followers=1000,
        play_count=views,
        like_count=0,
        comment_count=0,
        share_count=0,
        save_count=0,
        duration=30,
        hashtags=hashtags,
        music_id="1",
        music_title=music_title,
        language=language,
    )


def test_summarize_totals_and_categories():
    items = [
        _summary_item("1", "food", "a", 100, ["food"], "S1"),
        _summary_item("2", "food", "a", 200, ["food", "yum"], "S1"),
        _summary_item("3", "beauty_care", "b", 300, ["skincare"], "S2"),
    ]
    summary = summarize(items)
    assert summary["total_items"] == 3
    assert summary["by_category"] == {"food": 2, "beauty_care": 1}
    assert summary["languages"] == {"en": 3}


def test_summarize_by_category_detail():
    items = [
        _summary_item("1", "food", "a", 100, ["food"], "S1"),
        _summary_item("2", "food", "b", 300, ["yum"], "S1"),
    ]
    detail = summarize(items)["by_category_detail"]
    assert set(detail) == {"food"}
    food = detail["food"]
    assert food["items"] == 2
    assert food["post_types"] == {"video": 2}
    assert food["median_views"] == 200
    assert food["total_views"] == 400
    assert [v["video_id"] for v in food["top_videos"]] == ["2", "1"]
    assert [t["value"] for t in food["top_hashtags"]] == ["food", "yum"]
    assert [s["value"] for s in food["top_sounds"]] == ["S1"]
    # creators ranked by post count, then insertion order (a before b at tie)
    assert food["top_creators"][0]["value"] in {"a", "b"}
    assert len(food["top_creators"]) == 2


def test_summarize_top_lists():
    items = [
        _summary_item("1", "food", "a", 100, ["food"], "S1"),
        _summary_item("2", "food", "a", 300, ["food"], "S1"),
        _summary_item("3", "food", "b", 200, ["yum"], "S2"),
    ]
    summary = summarize(items, top_n=2)
    # global top hashtag: "food" (2 uses) first
    assert summary["top_hashtags"][0]["value"] == "food"
    # top sounds: S1 (2 posts) first
    assert summary["top_sounds"][0]["value"] == "S1"
    # top creators: a has 2 posts
    assert summary["top_creators"][0]["value"] == "a"
    # top_by_views sorted by views descending
    assert [v["video_id"] for v in summary["top_by_views"]] == ["2", "3"]
    assert len(summary["top_hashtags"]) <= 2


# --- profiles.parse_post ------------------------------------------------------


def _profile_item(**overrides) -> dict:
    entry = {
        "id": "post_video_1",
        "desc": "Nasi goreng #food",
        "createTime": 1700000000,
        "stats": {"playCount": 40000, "diggCount": 3000, "commentCount": 200,
                  "shareCount": 300, "collectCount": 900},
        "author": {"uniqueId": "chef_amel", "nickname": "Chef Amel"},
        "authorStats": {"followerCount": 12000},
        "video": {"duration": 45},
        "music": {"title": "Kitchen Groove"},
        "textExtra": [{"hashtagName": "food"}],
    }
    entry.update(overrides)
    return entry


def test_parse_post_video_type():
    post = parse_post(_profile_item(), "chef_amel")
    assert post.post_type == "video"
    assert post.image_count == 0
    assert post.reach_ratio == round(40000 / 12000, 2)
    assert post.engagement_rate == round((3000 + 200 + 300 + 900) / 40000 * 100, 2)


def test_parse_post_carousel_and_image_types():
    carousel = parse_post(
        _profile_item(imagePost={"images": [{"url": "a"}, {"url": "b"}]}),
        "chef_amel")
    assert carousel.post_type == "carousel"
    assert carousel.image_count == 2

    single = parse_post(
        _profile_item(imagePost={"images": [{"url": "a"}]}), "chef_amel")
    assert single.post_type == "image"
    assert single.image_count == 1


def test_parse_post_rates():
    post = parse_post(_profile_item(), "chef_amel")
    assert post.save_rate == round(900 / 40000 * 100, 2)
    assert post.share_rate == round(300 / 40000 * 100, 2)
    assert post.total_engagement == 3000 + 200 + 300 + 900
    assert post.post_url == "https://www.tiktok.com/@chef_amel/video/post_video_1"


def test_parse_post_zero_views_rates():
    entry = _profile_item()
    entry["stats"]["playCount"] = 0
    post = parse_post(entry, "chef_amel")
    assert post.engagement_rate == 0.0
    assert post.save_rate == 0.0
    assert post.share_rate == 0.0


def test_parse_post_fallback_username():
    entry = _profile_item(author={})
    post = parse_post(entry, "fallback_user")
    assert post.username == "fallback_user"


# --- profiles.cadence ---------------------------------------------------------


def _post(created_at: str) -> PostRow:
    return PostRow(username="chef_amel", post_id=created_at, created_at=created_at)


def test_cadence_eight_posts_over_fourteen_days():
    # 8 posts spanning exactly 14 days: (8 - 1) / 14 * 7 = 3.5
    base = datetime(2026, 12, 1, 0, 0, 0, tzinfo=UTC)
    stamps = [
        (base - timedelta(days=14 - i * 2)).isoformat() for i in range(8)
    ]
    per_week, since_last = cadence([_post(s) for s in stamps])
    assert per_week == 3.5
    # since_last is relative to now; only check it is a non-negative day count
    assert since_last >= 0


def test_cadence_twelve_posts_under_seven_day_span():
    # 12 posts spanning 1.84 days (< 7): window insufficient -> -1.0
    base = datetime(2026, 12, 1, 0, 0, 0, tzinfo=UTC)
    stamps = [
        (base - timedelta(days=1.84 - i * (1.84 / 11))).isoformat()
        for i in range(12)
    ]
    per_week, since_last = cadence([_post(s) for s in stamps])
    assert per_week == -1.0
    assert since_last >= 0


def test_cadence_single_post():
    per_week, since_last = cadence([_post("2026-11-30T00:00:00+00:00")])
    assert per_week == -1.0
    assert since_last >= 0


def test_cadence_no_posts():
    assert cadence([]) == (-1.0, -1)


# --- timeutils.iso_from_timestamp ---------------------------------------------


def test_iso_from_timestamp():
    # 1700000000 = 2023-11-14T22:13:20 UTC
    assert iso_from_timestamp(1700000000) == "2023-11-14T22:13:20+00:00"
    assert iso_from_timestamp(1700000000.5) == "2023-11-14T22:13:20.500000+00:00"


def test_iso_from_timestamp_invalid_values():
    assert iso_from_timestamp(None) == ""
    assert iso_from_timestamp(0) == ""
    assert iso_from_timestamp(-5) == ""
    assert iso_from_timestamp("1700000000") == ""
