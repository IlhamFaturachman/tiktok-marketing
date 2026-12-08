"""Loader tests against the real (truncated) test database via small_dataset."""

from __future__ import annotations

from tiktok_marketing.loader import load_all

# --- single load --------------------------------------------------------------


def test_load_all_counts(small_dataset):
    counts = small_dataset["counts"]
    assert counts["snapshot_id"] == small_dataset["snapshot_id"]
    assert counts["creators"] == 1
    assert counts["creator_posts"] == 2
    assert counts["diffs"] == 1
    assert counts["verification_runs"] == 1


def test_snapshot_and_trending_rows(db_conn, small_dataset):
    snapshot_id = small_dataset["snapshot_id"]
    snap = db_conn.execute(
        "SELECT snapshot_id, item_count, summary FROM snapshots WHERE snapshot_id = %s",
        (snapshot_id,),
    ).fetchone()
    assert snap is not None
    assert snap["item_count"] == 3
    assert snap["summary"]["total_items"] == 3
    assert snap["summary"]["by_category"] == {"food": 2, "beauty_care": 1}

    items = db_conn.execute(
        "SELECT video_id, category, post_type, play_count, hashtags "
        "FROM trending_items WHERE snapshot_id = %s ORDER BY video_id",
        (snapshot_id,),
    ).fetchall()
    assert len(items) == 3
    assert [i["video_id"] for i in items] == ["101", "102", "103"]
    assert [i["category"] for i in items] == ["food", "food", "beauty_care"]
    assert [i["post_type"] for i in items] == ["video", "video", "carousel"]
    assert items[0]["hashtags"] == ["food", "streetfood"]
    assert items[2]["hashtags"] == ["skincare"]


def test_creators_rows(db_conn, small_dataset):
    rows = db_conn.execute(
        "SELECT username, nickname, followers, post_type_counts, posts_per_week "
        "FROM creators"
    ).fetchall()
    assert len(rows) == 1
    row = rows[0]
    assert row["username"] == "chef_amel"
    assert row["nickname"] == "Chef Amel"
    assert row["followers"] == 12000
    assert row["post_type_counts"] == "video:1, carousel:1"
    assert float(row["posts_per_week"]) == 3.5


def test_creator_posts_rows(db_conn, small_dataset):
    rows = db_conn.execute(
        "SELECT post_id, post_type, image_count, views FROM creator_posts "
        "ORDER BY post_id"
    ).fetchall()
    assert len(rows) == 2
    assert rows[0]["post_id"] == "post_carousel_1"
    assert rows[0]["post_type"] == "carousel"
    assert rows[0]["image_count"] == 2
    assert rows[1]["post_id"] == "post_video_1"
    assert rows[1]["post_type"] == "video"


def test_verification_row(db_conn, small_dataset):
    row = db_conn.execute(
        "SELECT input, sample_size, checked, matched, mismatched, failed, "
        "unsupported FROM verification_runs"
    ).fetchone()
    assert row is not None
    assert row["input"] == "data/trending.json"
    assert row["sample_size"] == 3
    assert (row["checked"], row["matched"], row["mismatched"],
            row["failed"], row["unsupported"]) == (3, 2, 1, 0, 0)


def test_diff_row(db_conn, small_dataset):
    snapshot_id = small_dataset["snapshot_id"]
    row = db_conn.execute(
        "SELECT diff_id, current_snapshot, previous_snapshot, window_hours "
        "FROM diffs"
    ).fetchone()
    assert row is not None
    assert row["diff_id"] == snapshot_id
    assert row["current_snapshot"] == snapshot_id
    assert row["previous_snapshot"] == "20261130T000000Z"
    assert float(row["window_hours"]) == 24.0


# --- idempotency --------------------------------------------------------------


def test_load_all_twice_no_duplicates(db_conn, small_dataset):
    paths = small_dataset["paths"]
    counts = load_all(
        db_conn,
        snapshot_path=paths["snapshot"],
        creators_path=paths["creators"],
        posts_path=paths["posts"],
        diff_path=paths["diff"],
        verification_path=paths["verification"],
    )
    assert counts == small_dataset["counts"]

    assert db_conn.execute("SELECT COUNT(*) AS n FROM snapshots").fetchone()["n"] == 1
    assert db_conn.execute("SELECT COUNT(*) AS n FROM trending_items").fetchone()["n"] == 3
    assert db_conn.execute("SELECT COUNT(*) AS n FROM creators").fetchone()["n"] == 1
    assert db_conn.execute("SELECT COUNT(*) AS n FROM creator_posts").fetchone()["n"] == 2
    assert db_conn.execute("SELECT COUNT(*) AS n FROM verification_runs").fetchone()["n"] == 1
    assert db_conn.execute("SELECT COUNT(*) AS n FROM diffs").fetchone()["n"] == 1


# --- edge cases ---------------------------------------------------------------


def test_load_all_missing_snapshot_raises(db_conn, tmp_path):
    try:
        load_all(db_conn, snapshot_path=tmp_path / "does_not_exist.json")
    except FileNotFoundError:
        pass
    else:
        raise AssertionError("expected FileNotFoundError for missing snapshot input")


def test_load_all_snapshot_only(db_conn, tmp_path):
    """Without optional artifacts only the snapshot+trending rows land."""
    import json

    snapshot_path = tmp_path / "only.json"
    snapshot_path.write_text(json.dumps({
        "collected_at": "2026-12-02T00:00:00+00:00",
        "summary": {"total_items": 1},
        "items": [{
            "video_id": "900",
            "platform": "tiktok",
            "category": "food",
            "post_type": "video",
            "description": "solo",
            "created_at": "2026-12-01T00:00:00+00:00",
            "author_username": "solo_creator",
            "play_count": 10,
            "hashtags": "a|b",
        }],
    }), encoding="utf-8")
    counts = load_all(db_conn, snapshot_path=snapshot_path)
    assert counts == {"snapshot_id": "20261202T000000Z"}
    assert db_conn.execute("SELECT COUNT(*) AS n FROM trending_items").fetchone()["n"] == 1
    assert db_conn.execute("SELECT COUNT(*) AS n FROM creators").fetchone()["n"] == 0
