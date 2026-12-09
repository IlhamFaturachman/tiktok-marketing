"""Deterministic unit tests for the profiles module helpers (no network)."""

from __future__ import annotations

import pytest

from tiktok_marketing.profiles import (
    merge_usernames,
    parse_sec_uid,
    read_usernames,
    trending_authors,
)


@pytest.fixture()
def users_file(tmp_path):
    """Write a users file with comments, blanks, @ prefixes, and padding."""
    path = tmp_path / "creators.txt"
    path.write_text(
        "\n"
        "# manual list\n"
        "  @chef_amel  \n"
        "muhammad_farel\n"
        "\t\n"
        "@@doubled\n"
        "   # indented comment\n"
        "@chef_amel\n",
        encoding="utf-8",
    )
    return path


class TestReadUsernames:
    def test_skips_comments_and_blanks_and_strips(self, users_file):
        assert read_usernames(users_file) == [
            "chef_amel",
            "muhammad_farel",
            "@doubled",
            "chef_amel",
        ]

    def test_empty_file(self, tmp_path):
        path = tmp_path / "empty.txt"
        path.write_text("\n# only a comment\n", encoding="utf-8")
        assert read_usernames(path) == []


def _data(*items: dict) -> dict:
    return {"items": list(items)}


class TestTrendingAuthors:
    def test_aggregates_views_by_author(self):
        data = _data(
            {"author_username": "a", "play_count": 100},
            {"author_username": "b", "play_count": 500},
            {"author_username": "a", "play_count": 250},
        )
        assert trending_authors(data) == ["b", "a"]

    def test_tie_orders_by_username_asc(self):
        data = _data(
            {"author_username": "zeta", "play_count": 10},
            {"author_username": "alpha", "play_count": 5},
            {"author_username": "zeta", "play_count": 5},
            {"author_username": "beta", "play_count": 15},
        )
        # beta 15 and zeta 15 tie -> username ASC; alpha 5 last.
        assert trending_authors(data) == ["beta", "zeta", "alpha"]

    def test_excludes_empty_author(self):
        data = _data(
            {"author_username": "", "play_count": 999},
            {"play_count": 500},
            {"author_username": None, "play_count": 500},
            {"author_username": "real", "play_count": 1},
        )
        assert trending_authors(data) == ["real"]

    def test_invalid_or_missing_views_count_zero(self):
        data = _data(
            {"author_username": "bad", "play_count": "n/a"},
            {"author_username": "missing"},
            {"author_username": "good", "play_count": 7},
            {"author_username": "bad", "play_count": None},
        )
        assert trending_authors(data) == ["good", "bad", "missing"]

    def test_float_views_summed(self):
        data = _data(
            {"author_username": "a", "play_count": 1.5},
            {"author_username": "a", "play_count": 2},
        )
        assert trending_authors(data) == ["a"]

    def test_limit_zero_returns_empty(self):
        data = _data({"author_username": "a", "play_count": 1})
        assert trending_authors(data, limit=0) == []

    def test_limit_truncates(self):
        data = _data(
            {"author_username": "c", "play_count": 3},
            {"author_username": "a", "play_count": 1},
            {"author_username": "b", "play_count": 2},
        )
        assert trending_authors(data, limit=2) == ["c", "b"]

    def test_missing_items_key(self):
        assert trending_authors({}) == []


class TestMergeUsernames:
    def test_manual_first_then_discovered(self):
        assert merge_usernames(["m1", "m2"], ["d1", "d2"]) == ["m1", "m2", "d1", "d2"]

    def test_dedupes_case_sensitive_first_occurrence_wins(self):
        assert merge_usernames(["a", "b"], ["b", "a", "c"]) == ["a", "b", "c"]

    def test_max_discovered_caps_append(self):
        assert merge_usernames([], ["d1", "d2", "d3"], max_discovered=2) == ["d1", "d2"]

    def test_max_discovered_zero(self):
        assert merge_usernames(["m"], ["d1"], max_discovered=0) == ["m"]

    def test_empty_both(self):
        assert merge_usernames([], []) == []

class TestParseSecUid:
    def test_extracts_id(self):
        assert parse_sec_uid({"id": "MS4wLjABAAAA"}) == "MS4wLjABAAAA"

    def test_none_and_non_dict(self):
        assert parse_sec_uid(None) is None
        assert parse_sec_uid([]) is None
        assert parse_sec_uid("nope") is None

    def test_missing_or_falsy_id(self):
        assert parse_sec_uid({}) is None
        assert parse_sec_uid({"id": None}) is None
        assert parse_sec_uid({"id": 0}) is None
        assert parse_sec_uid({"id": ""}) is None
