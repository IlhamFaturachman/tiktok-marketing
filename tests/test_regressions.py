"""Regression tests for the audit fixes.

Each test pins one previously-broken behaviour so it cannot silently return:
metric_status on a zero baseline, history engagement-rate units, the gainers
filter, the inter-category delay, partial creator recovery, status vocabulary,
the degraded /health payload, /overview's item-count fallback, /opportunities
ranking, and the portable schema path.
"""

from __future__ import annotations

import json
import sys

import pytest
from fastapi.testclient import TestClient
from psycopg import OperationalError

from tests.conftest import TEST_DATABASE_URL
from tiktok_marketing import discovery, history, profiles
from tiktok_marketing.api import create_app
from tiktok_marketing.db import schema_path
from tiktok_marketing.verify import metric_status

# --- verify: zero baseline must not crash ------------------------------------


def test_metric_status_zero_baseline_is_mismatch():
    """api_value 0 with a nonzero live value is an unbounded delta."""
    assert metric_status(0.0, 100.0, 5.0) == "mismatch"


def test_metric_status_zero_baseline_within_absolute_tolerance():
    assert metric_status(0.0, 4.0, 5.0) == "match"


def test_metric_status_both_zero_is_match():
    assert metric_status(0.0, 0.0, 5.0) == "match"


# --- history: engagement rate is a percentage --------------------------------


def _item(video_id, views, likes=0):
    return {
        "video_id": video_id,
        "video_url": f"https://www.tiktok.com/@a/video/{video_id}",
        "category": "food",
        "author_username": "a",
        "author_followers": 1,
        "created_at": "2026-01-01T00:00:00Z",
        "play_count": views,
        "like_count": likes,
        "comment_count": 0,
        "share_count": 0,
        "save_count": 0,
    }


def test_engagement_rate_of_returns_percent():
    """40 interactions over 1000 views is 4.0 percent, not 0.04."""
    assert history.engagement_rate_of(_item("v1", 1000, 40)) == 4.0


def test_new_entry_engagement_rate_is_percent():
    entry = history.new_entry(_item("v1", 500, 10))
    assert entry["engagement_rate"] == 2.0


def test_gainers_exclude_flat_and_declining_videos():
    previous = {
        "collected_at": "2026-01-01T00:00:00Z",
        "summary": {},
        "items": [_item("up", 100), _item("flat", 500), _item("down", 900)],
    }
    current = {
        "collected_at": "2026-01-01T01:00:00Z",
        "summary": {},
        "items": [_item("up", 200), _item("flat", 500), _item("down", 400)],
    }
    diff = history.build_diff(current, previous, "cur", None)
    assert [g["video_id"] for g in diff["gainers"]] == ["up"]
    assert diff["gainers"][0]["delta_views"] == 100
    assert diff["by_category"]["food"]["gainers"] == 1


# --- discovery: delay between categories -------------------------------------


def test_main_sleeps_between_categories(tmp_path, monkeypatch):
    sleeps = []

    def fake_item(name):
        return discovery.TrendingItem(
            video_id=f"{name}-1",
            category=name,
            description="caption",
            created_at="2026-01-01T00:00:00Z",
            author_username="a",
            author_nickname="A",
            author_followers=1,
            play_count=1000,
            like_count=0,
            comment_count=0,
            share_count=0,
            save_count=0,
            duration=10,
        )

    monkeypatch.setattr(discovery, "selected_categories", lambda _arg: [("a", 1), ("b", 2), ("c", 3)])
    monkeypatch.setattr(discovery, "collect_category", lambda name, cid, pages, delay: [fake_item(name)])
    monkeypatch.setattr(discovery.time, "sleep", lambda s: sleeps.append(s))
    monkeypatch.setattr(discovery, "write_csv", lambda items, path: None)

    out = tmp_path / "trending.json"
    monkeypatch.setattr(sys, "argv", ["discovery", "--categories", "all", "--pages", "1",
                                      "--delay", "2.5", "--out", str(out)])
    discovery.main()

    # One pause between each pair of categories: 3 categories -> 2 sleeps.
    assert sleeps == [2.5, 2.5]
    payload = json.loads(out.read_text())
    assert payload["summary"]["total_items"] == 3


# --- profiles: partial recovery and status vocabulary ------------------------

def test_fetch_items_keeps_pages_fetched_before_a_failure(monkeypatch):
    calls = {"n": 0}

    def flaky(session, params):
        calls["n"] += 1
        if calls["n"] < 3:
            return {
                "itemList": [{"id": f"p{calls['n']}", "createTime": 1000 + calls["n"]}],
                "hasMorePrevious": True,
            }
        raise RuntimeError("API status 10201: boom")

    monkeypatch.setattr(profiles, "request_page", flaky)
    items = profiles.fetch_items(None, "sec", 100, 0)

    assert [item["id"] for item in items] == ["p1", "p2"]


def test_fetch_items_still_raises_when_first_page_fails(monkeypatch):
    def always_fails(session, params):
        raise RuntimeError("down")

    monkeypatch.setattr(profiles, "request_page", always_fails)
    with pytest.raises(RuntimeError):
        profiles.fetch_items(None, "sec", 100, 0)


def test_empty_timeline_uses_documented_status(monkeypatch):
    monkeypatch.setattr(profiles, "fetch_sec_uid", lambda username: "sec")
    monkeypatch.setattr(profiles, "fetch_items", lambda *a, **k: [])
    monkeypatch.setattr(profiles.time, "sleep", lambda _s: None)

    row = profiles.collect_creator(None, "nobody", 100, 0)
    assert row.status == "no_public_videos"


def test_missing_follower_count_marks_partial(monkeypatch):
    post = {"id": "1", "desc": "x", "createTime": 1767225600, "stats": {"playCount": 10}}
    monkeypatch.setattr(profiles, "fetch_sec_uid", lambda username: "sec")
    monkeypatch.setattr(profiles, "fetch_items", lambda *a, **k: [post])
    monkeypatch.setattr(profiles.time, "sleep", lambda _s: None)

    row = profiles.collect_creator(None, "someone", 100, 0)
    assert row.status == "partial"


# --- db: schema path is portable ---------------------------------------------


def test_schema_path_exists():
    assert schema_path().is_file()


def test_schema_path_honours_env_override(tmp_path, monkeypatch):
    custom = tmp_path / "schema.sql"
    custom.write_text("-- empty", encoding="utf-8")
    monkeypatch.setenv("TIKTOK_SCHEMA_PATH", str(custom))
    assert schema_path() == custom


def test_schema_path_falls_back_to_working_directory(tmp_path, monkeypatch):
    """A wheel install has no db/ next to the package; cwd is the last resort."""
    import tiktok_marketing.db as db_module

    fake_pkg = tmp_path / "site-packages" / "tiktok_marketing"
    fake_pkg.mkdir(parents=True)
    (fake_pkg / "db.py").write_text("", encoding="utf-8")

    workdir = tmp_path / "app"
    (workdir / "db").mkdir(parents=True)
    expected = workdir / "db" / "schema.sql"
    expected.write_text("-- cwd copy", encoding="utf-8")

    monkeypatch.delenv("TIKTOK_SCHEMA_PATH", raising=False)
    monkeypatch.setattr(db_module, "__file__", str(fake_pkg / "db.py"))
    monkeypatch.chdir(workdir)

    assert db_module.schema_path() == expected


# --- api: non-ASCII bearer must be 401, never 500 ----------------------------


class _FakeRequest:
    """Minimal stand-in: the auth dependency only reads .headers."""

    def __init__(self, authorization: str):
        self.headers = {"authorization": authorization}


def test_non_ascii_bearer_token_is_rejected_with_401():
    """compare_digest raises TypeError on non-ASCII str; the token is bytes now.

    httpx refuses to send non-ASCII header values, but a raw socket can: the
    server decodes header bytes as latin-1, so 'café' can reach the dependency.
    """
    from fastapi import HTTPException

    from tiktok_marketing.api import _require_api_key

    check = _require_api_key("secret")
    with pytest.raises(HTTPException) as excinfo:
        check(_FakeRequest("Bearer café"))

    assert excinfo.value.status_code == 401


def test_non_ascii_api_key_still_authenticates():
    """A non-ASCII configured token must compare correctly, not crash."""
    from tiktok_marketing.api import _require_api_key

    check = _require_api_key("clé")  # must not raise
    check(_FakeRequest("Bearer clé"))


# --- api: degraded health, overview fallback, opportunities ranking ----------


class _FailingCreatorsPool:
    """Pool whose snapshots probe succeeds while the creators probe fails."""

    class _Cursor:
        def __init__(self):
            self._row = None

        def execute(self, sql, params=()):
            if "creators" in sql:
                raise OperationalError("simulated pool exhaustion")
            self._row = {"snapshot_id": "20261201T000000Z",
                         "collected_at": "2026-12-01T00:00:00+00:00",
                         "item_count": 3}
            return self

        def fetchone(self):
            return self._row

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    class _Conn:
        def cursor(self, row_factory=None):
            return _FailingCreatorsPool._Cursor()

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def connection(self, timeout=None):
        return _FailingCreatorsPool._Conn()


def test_health_degrades_to_503_with_serialisable_body(monkeypatch):
    app = create_app(TEST_DATABASE_URL)
    with TestClient(app) as client:
        app.state.pool = _FailingCreatorsPool()
        response = client.get("/health")

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "degraded"
    assert body["database"] == "unavailable"
    # The datetime must have been encoded, not raised on.
    assert body["collected_at"] == "2026-12-01T00:00:00+00:00"


def test_overview_falls_back_to_snapshot_item_count(db_conn, monkeypatch):
    monkeypatch.delenv("API_KEY", raising=False)
    db_conn.execute(
        """
        INSERT INTO snapshots (snapshot_id, collected_at, item_count, summary)
        VALUES ('20261231T000000Z', '2026-12-31T00:00:00+00:00', 7, '{}'::jsonb)
        """
    )
    app = create_app(TEST_DATABASE_URL)
    with TestClient(app) as client:
        body = client.get("/overview").json()

    assert body["total_items"] == 7


def test_opportunities_are_ranked_by_median_views(db_conn, monkeypatch):
    monkeypatch.delenv("API_KEY", raising=False)
    summary = {
        "total_items": 3,
        "by_category_detail": {
            "aaa": {"median_views": 10},
            "zzz": {"median_views": 999999},
            "mmm": {"median_views": 50},
        },
    }
    db_conn.execute(
        """
        INSERT INTO snapshots (snapshot_id, collected_at, item_count, summary)
        VALUES ('20261230T000000Z', '2026-12-30T00:00:00+00:00', 3, %s)
        """,
        (json.dumps(summary),),
    )
    app = create_app(TEST_DATABASE_URL)
    with TestClient(app) as client:
        body = client.get("/opportunities?limit=2").json()

    assert [entry["category"] for entry in body] == ["zzz", "mmm"]


def test_coverage_reports_shares():
    app = create_app(TEST_DATABASE_URL)
    with TestClient(app) as client:
        body = client.get("/coverage").json()

    assert body["metrics"]["shares"] is True
    assert body["metrics"]["reposts"] is False


def test_verify_rejects_delay_below_floor(monkeypatch, capsys):
    """AGENTS.md requires >= 2.5s for every collector, verify included."""
    from tiktok_marketing import verify

    monkeypatch.setattr(sys, "argv", ["verify", "--delay", "0"])
    with pytest.raises(SystemExit) as excinfo:
        verify.parse_args()

    assert excinfo.value.code != 0
    assert "2.5" in capsys.readouterr().err


def test_verify_accepts_the_floor(monkeypatch):
    from tiktok_marketing import verify

    monkeypatch.setattr(sys, "argv", ["verify", "--delay", "2.5"])
    assert verify.parse_args().delay == 2.5


# --- api: paging stability, NULL ordering, docs auth -------------------------


def test_sort_expressions_are_stable_and_null_sorted():
    from tiktok_marketing.api import _CREATOR_SORTS, _POST_SORTS, _TRENDING_SORTS

    for sorts, tie_breaker in (
        (_TRENDING_SORTS, "video_id"),
        (_CREATOR_SORTS, "username"),
        (_POST_SORTS, "post_id"),
    ):
        for key, expression in sorts.items():
            assert "NULLS LAST" in expression, key
            assert expression.endswith(tie_breaker), key


def test_trending_paging_does_not_repeat_rows(small_dataset, monkeypatch):
    monkeypatch.delenv("API_KEY", raising=False)
    with TestClient(create_app(TEST_DATABASE_URL)) as client:
        first = client.get("/trending?limit=2&offset=0").json()["items"]
        second = client.get("/trending?limit=2&offset=2").json()["items"]

    first_ids = [item["video_id"] for item in first]
    second_ids = [item["video_id"] for item in second]
    assert set(first_ids).isdisjoint(second_ids)


def test_docs_routes_disabled_when_auth_enabled(small_dataset, monkeypatch):
    monkeypatch.delenv("API_KEY", raising=False)
    with TestClient(create_app(TEST_DATABASE_URL, api_key="secret")) as client:
        assert client.get("/docs").status_code == 404
        assert client.get("/openapi.json").status_code == 404
        assert client.get("/redoc").status_code == 404
        assert client.get("/health").status_code == 200


def test_docs_routes_available_without_auth(small_dataset, monkeypatch):
    monkeypatch.delenv("API_KEY", raising=False)
    with TestClient(create_app(TEST_DATABASE_URL)) as client:
        assert client.get("/openapi.json").status_code == 200


def test_overview_author_index_exists(db_conn):
    rows = db_conn.execute(
        "SELECT indexname FROM pg_indexes "
        "WHERE tablename = 'trending_items' AND indexname = 'trending_items_snapshot_author_idx'"
    ).fetchall()
    assert rows


def test_sort_index_uses_nulls_last(db_conn):
    row = db_conn.execute(
        "SELECT indexdef FROM pg_indexes "
        "WHERE indexname = 'creator_posts_views_v2_idx'"
    ).fetchone()
    assert "NULLS LAST" in row["indexdef"]


def test_schema_apply_is_a_noop_after_the_first_run(db_conn):
    """loader.load_all applies the schema on every run; it must not rebuild."""
    import time

    from tiktok_marketing.db import apply_schema

    apply_schema(db_conn)
    started = time.perf_counter()
    apply_schema(db_conn)
    elapsed = time.perf_counter() - started

    # A rebuild of four indexes takes tens of ms; a catalog no-op is sub-ms.
    assert elapsed < 0.05


# --- collectors: a challenge page is terminal, never retried -----------------


class _HtmlResponse:
    """A 200 response whose body is HTML, i.e. a challenge/CAPTCHA page."""

    status_code = 200

    def raise_for_status(self):
        return None

    def json(self):
        raise ValueError("Expecting value: line 1 column 1 (char 0)")


def test_discovery_does_not_retry_a_challenge_page(monkeypatch):
    calls = []

    class _Session:
        def get(self, *args, **kwargs):
            calls.append(1)
            return _HtmlResponse()

    monkeypatch.setattr(discovery, "SESSION", _Session())
    monkeypatch.setattr(discovery.time, "sleep", lambda _s: None)

    with pytest.raises(RuntimeError, match="challenge"):
        discovery.fetch_page(111, 2.5)

    assert len(calls) == 1, "a challenge page must not be requested again"


def test_profiles_does_not_retry_a_challenge_page(monkeypatch):
    calls = []

    class _Session:
        def get(self, *args, **kwargs):
            calls.append(1)
            return _HtmlResponse()

    monkeypatch.setattr(profiles.time, "sleep", lambda _s: None)

    with pytest.raises(RuntimeError, match="challenge"):
        profiles.request_page(_Session(), {})

    assert len(calls) == 1


def test_discovery_still_retries_a_network_error(monkeypatch):
    """Transient network failures keep the 3-attempt retry; only HTML is terminal."""
    from curl_cffi.requests.exceptions import RequestException

    calls = []

    class _Session:
        def get(self, *args, **kwargs):
            calls.append(1)
            raise RequestException("connection reset")

    monkeypatch.setattr(discovery, "SESSION", _Session())
    monkeypatch.setattr(discovery.time, "sleep", lambda _s: None)

    with pytest.raises(RuntimeError, match="after 3 attempts"):
        discovery.fetch_page(111, 2.5)

    assert len(calls) == 3
