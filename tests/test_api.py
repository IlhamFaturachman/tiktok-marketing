"""API contract tests over the loaded small dataset (real test database)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from tests.conftest import TEST_DATABASE_URL
from tiktok_marketing.api import create_app


@pytest.fixture()
def client(small_dataset, monkeypatch):
    monkeypatch.delenv("API_KEY", raising=False)
    with TestClient(create_app(TEST_DATABASE_URL)) as client:
        yield client


@pytest.fixture()
def auth_client(small_dataset, monkeypatch):
    monkeypatch.delenv("API_KEY", raising=False)
    with TestClient(create_app(TEST_DATABASE_URL, api_key="secret")) as client:
        yield client


HEADERS = {"Authorization": "Bearer secret"}


# --- health (no auth) ---------------------------------------------------------


def test_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["database"] == "connected"
    assert body["latest_snapshot"] == "20261201T000000Z"
    assert body["items"] == 3
    assert body["creators"] == 1


# --- overview -----------------------------------------------------------------


def test_overview(client):
    response = client.get("/overview")
    assert response.status_code == 200
    body = response.json()
    assert body["snapshot"] == "20261201T000000Z"
    assert body["total_items"] == 3
    assert body["category_count"] == 2
    assert body["creator_count"] == 1
    assert body["post_types"] == {"video": 2, "carousel": 1}
    assert {"value": "food", "count": 2} in body["top_hashtags"]
    assert body["verification"]["summary"]["checked"] == 3


def test_overview_requires_auth(auth_client):
    assert auth_client.get("/overview").status_code == 401
    response = auth_client.get("/overview", headers=HEADERS)
    assert response.status_code == 200


# --- categories ---------------------------------------------------------------


def test_categories_returns_list(client):
    response = client.get("/categories")
    assert response.status_code == 200
    body = response.json()
    assert isinstance(body, list)
    assert len(body) == 2
    by_name = {row["category"]: row for row in body}
    assert set(by_name) == {"food", "beauty_care"}
    food = by_name["food"]
    assert food["items"] == 2
    assert food["post_types"] == {"video": 2, "carousel": 0, "image": 0}
    beauty = by_name["beauty_care"]
    assert beauty["items"] == 1
    assert beauty["post_types"] == {"video": 0, "carousel": 1, "image": 0}


# --- trending -----------------------------------------------------------------


def test_trending_all(client):
    response = client.get("/trending")
    assert response.status_code == 200
    body = response.json()
    assert body["snapshot"] == "20261201T000000Z"
    assert body["count"] == 3
    # sorted by views desc: 102 (50k), 103 (20k), 101 (10k)
    assert [i["video_id"] for i in body["items"]] == ["102", "103", "101"]


def test_trending_filter_category(client):
    response = client.get("/trending", params={"category": "food"})
    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 2
    assert all(item["category"] == "food" for item in body["items"])
    assert {item["video_id"] for item in body["items"]} == {"101", "102"}


def test_trending_filter_post_type(client):
    response = client.get("/trending", params={"post_type": "carousel"})
    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 1
    assert body["items"][0]["video_id"] == "103"


def test_trending_detail_found(client):
    response = client.get("/trending/101")
    assert response.status_code == 200
    body = response.json()
    assert body["video_id"] == "101"
    assert body["category"] == "food"
    assert body["play_count"] == 10000
    assert body["hashtags"] == ["food", "streetfood"]


def test_trending_detail_unknown_404(client):
    response = client.get("/trending/999999")
    assert response.status_code == 404


# --- creators -----------------------------------------------------------------


def test_creators_list(client):
    response = client.get("/creators")
    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 1
    creator = body["items"][0]
    assert creator["username"] == "chef_amel"
    assert creator["followers"] == 12000
    assert creator["post_type_counts"] == {"video": 1, "carousel": 1}
    assert float(creator["posts_per_week"]) == 3.5
    assert creator["top_hashtags"] == ["food", "skincare"]


def test_creator_detail_found(client):
    response = client.get("/creators/chef_amel")
    assert response.status_code == 200
    assert response.json()["username"] == "chef_amel"


def test_creator_detail_unknown_404(client):
    assert client.get("/creators/nobody_here").status_code == 404


def test_creator_posts(client):
    response = client.get("/creators/chef_amel/posts")
    assert response.status_code == 200
    body = response.json()
    assert body["username"] == "chef_amel"
    assert body["count"] == 2
    # ordered by created_at desc: the video post is newer
    assert [p["post_id"] for p in body["items"]] == ["post_video_1", "post_carousel_1"]


def test_creator_posts_filter_type(client):
    response = client.get("/creators/chef_amel/posts", params={"post_type": "carousel"})
    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 1
    assert body["items"][0]["post_id"] == "post_carousel_1"
    assert body["items"][0]["image_count"] == 2


def test_creator_posts_unknown_creator_404(client):
    assert client.get("/creators/nobody_here/posts").status_code == 404


# --- posts --------------------------------------------------------------------


def test_posts_all(client):
    response = client.get("/posts")
    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 2
    assert {p["post_id"] for p in body["items"]} == {"post_video_1", "post_carousel_1"}
    # sorted by views desc
    assert body["items"][0]["post_id"] == "post_video_1"


def test_posts_filter_username(client):
    response = client.get("/posts", params={"username": "chef_amel"})
    assert response.status_code == 200
    assert response.json()["count"] == 2


def test_posts_filter_min_views(client):
    response = client.get("/posts", params={"min_views": 30000})
    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 1
    assert body["items"][0]["post_id"] == "post_video_1"


# --- history / snapshots / verification ----------------------------------------


def test_diff_latest(client):
    response = client.get("/diff/latest")
    assert response.status_code == 200
    body = response.json()
    assert body["current_snapshot"] == "20261201T000000Z"
    assert body["previous_snapshot"] == "20261130T000000Z"
    assert body["window_hours"] == 24.0
    assert body["payload"]["counts"] == {"new": 3, "dropped": 0, "gainers": 0}


def test_snapshots(client):
    response = client.get("/snapshots")
    assert response.status_code == 200
    body = response.json()
    assert isinstance(body, list)
    assert len(body) == 1
    assert body[0]["snapshot_id"] == "20261201T000000Z"
    assert body[0]["item_count"] == 3


def test_verification_latest(client):
    response = client.get("/verification/latest")
    assert response.status_code == 200
    body = response.json()
    assert body["input"] == "data/trending.json"
    assert body["sample_size"] == 3
    assert (body["checked"], body["matched"], body["mismatched"],
            body["failed"], body["unsupported"]) == (3, 2, 1, 0, 0)


# --- opportunities / coverage --------------------------------------------------


def test_opportunities_returns_list(client):
    response = client.get("/opportunities")
    assert response.status_code == 200
    body = response.json()
    assert isinstance(body, list)
    assert len(body) == 2
    by_category = {row["category"]: row for row in body}
    food = by_category["food"]
    assert food["median_views"] == 30000
    assert food["best_post_type"] == "video"
    assert "food" in food["top_hashtags"]
    assert "Kitchen Groove" in food["top_sounds"]
    assert "chef_amel" in food["top_creators"]
    # example_video_url falls back to top_videos[0].video_url
    assert food["example_video_url"] == (
        "https://www.tiktok.com/@chef_amel/video/102")
    assert food["action"].startswith("In this category: ")


def test_coverage(client):
    response = client.get("/coverage")
    assert response.status_code == 200
    body = response.json()
    assert body["platforms"] == ["tiktok"]
    assert body["metrics"]["reposts"] is False
    assert "true repost counts are not exposed by TikTok's public API" in body["limitations"][0]


# --- auth is enforced on every protected route ---------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "/overview", "/categories", "/trending", "/trending/101", "/creators",
        "/creators/chef_amel", "/creators/chef_amel/posts", "/posts",
        "/diff/latest", "/snapshots", "/verification/latest", "/opportunities",
        "/coverage",
    ],
)
def test_routes_require_bearer_token(auth_client, path):
    assert auth_client.get(path).status_code == 401
    assert auth_client.get(path, headers=HEADERS).status_code == 200


def test_wrong_token_rejected(auth_client):
    response = auth_client.get(
        "/overview", headers={"Authorization": "Bearer wrong"})
    assert response.status_code == 401
