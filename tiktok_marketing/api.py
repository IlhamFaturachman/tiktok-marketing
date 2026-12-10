#!/usr/bin/env python3
"""Read-only FastAPI layer over the snapshots database.

Usage:
    DATABASE_URL=postgresql://... API_KEY=... uvicorn tiktok_marketing.api:app
"""

from __future__ import annotations

import hmac
import os
from collections.abc import Iterable
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from psycopg import OperationalError
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool, PoolTimeout

from .db import create_pool, get_database_url
from .models import (
    CategoryStat,
    CoverageResponse,
    CreatorsResponse,
    CreatorSummary,
    HealthResponse,
    Opportunity,
    OverviewResponse,
    PostsResponse,
    SnapshotInfo,
    TrendingItem,
    TrendingResponse,
)

# Sort keys -> ORDER BY expressions appended to parameterized SQL verbatim.
# Each expression ends in a unique tie-breaker so LIMIT/OFFSET paging cannot
# duplicate or skip rows, and sorts NULLS LAST because _metric/_rate render a
# NULL as 0 — otherwise page one would lead with rows displaying 0.
_TRENDING_SORTS = {
    "views": "play_count DESC NULLS LAST, video_id",
    "engagement": "total_engagement DESC NULLS LAST, video_id",
    "save_rate": "save_rate DESC NULLS LAST, video_id",
    "share_rate": "share_rate DESC NULLS LAST, video_id",
    "reach": "reach_ratio DESC NULLS LAST, video_id",
}
_CREATOR_SORTS = {
    "followers": "followers DESC NULLS LAST, username",
    "engagement_rate": "engagement_rate DESC NULLS LAST, username",
    "avg_views": "avg_views DESC NULLS LAST, username",
}
_POST_SORTS = {
    "views": "views DESC NULLS LAST, post_id",
    "engagement": "total_engagement DESC NULLS LAST, post_id",
    "save_rate": "save_rate DESC NULLS LAST, post_id",
    "share_rate": "share_rate DESC NULLS LAST, post_id",
    "reach": "reach_ratio DESC NULLS LAST, post_id",
}

# Snapshot scoping: every snapshot-dependent route reads the latest one.
_LATEST_SNAPSHOT_SQL = (
    "(SELECT snapshot_id FROM snapshots ORDER BY collected_at DESC, loaded_at DESC LIMIT 1)"
)

COVERAGE = {
    "platforms": ["tiktok"],
    "post_types": ["video", "carousel", "image"],
    "metrics": {
        "views": True,
        "likes": True,
        "comments": True,
        "saves": True,
        "shares": True,
        "reposts": False,
    },
    "features": {
        "trending_categories": True,
        "creator_profiles": True,
        "history_diff": True,
        "verification": True,
        "keyword_search": False,
        "comments": False,
        "top_ads": False,
        "cross_platform": False,
    },
    "limitations": [
        (
            "true repost counts are not exposed by TikTok's public API; the "
            "reposts field is null"
        ),
        (
            "trending feed is video-only; carousel and image posts come from "
            "tracked and trending-derived creator profiles, not a native photo feed"
        ),
        "data is a sample of trending and sampled creator activity, not a census",
    ],
}


def _clamp_limit(limit: int, default: int) -> int:
    value = default if limit is None else limit
    return max(1, min(500, value))


def _clamp_int(value: int | None, low: int, high: int, default: int) -> int:
    if value is None:
        return default
    return max(low, min(high, value))


def _parse_json_list(raw: Any) -> list:
    """Parse a jsonb value expected to be a list; return [] on any mismatch."""
    if isinstance(raw, str):
        import json

        try:
            raw = json.loads(raw)
        except ValueError:
            return []
    return raw if isinstance(raw, list) else []


def _parse_post_type_counts(raw: Any) -> dict[str, int]:
    """Parse creators.post_type_counts ('video=12;carousel=3',
    'video:12, carousel:3' or jsonb/dict)."""
    if isinstance(raw, str):
        import json

        try:
            raw = json.loads(raw)
        except ValueError:
            pass
    if isinstance(raw, dict):
        return {str(k): int(v) for k, v in raw.items()}
    if isinstance(raw, str):
        # Colon-comma form from profiles.py: "video:24, carousel:6"
        if ":" in raw:
            counts = {}
            for part in raw.split(","):
                name, sep, num = part.partition(":")
                name = name.strip()
                if name and sep:
                    try:
                        counts[name] = int(num)
                    except ValueError:
                        counts[name] = 0
            return counts
        # Equals-semicolon form: "video=12;carousel=3"
        counts = {}
        for part in raw.split(";"):
            name, sep, num = part.partition("=")
            name = name.strip()
            if name and sep:
                try:
                    counts[name] = int(num)
                except ValueError:
                    counts[name] = 0
        return counts
    return {}


def _parse_text_array(raw: Any) -> list[str]:
    """Parse a Postgres text[] (list from dict_row) or delimited text."""
    if raw is None:
        return []
    if isinstance(raw, (list, tuple)):
        return [str(item) for item in raw]
    if isinstance(raw, str):
        import json

        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                return [str(item) for item in parsed]
        except ValueError:
            pass
        return [part for part in (s.strip() for s in raw.split(",")) if part]
    return [str(raw)]


def _metric(value: Any) -> int:
    """Coerce a count column (bigint/Decimal/None) to int."""
    if value is None:
        return 0
    return int(value)


def _rate(value: Any) -> float:
    """Coerce a numeric rate column to float (None -> 0.0)."""
    if value is None:
        return 0.0
    return float(value)


def _rows(pool: ConnectionPool, sql: str, params: Iterable[Any] = ()) -> list[dict]:
    """Fetch dict rows; connection errors surface as HTTP 503."""
    try:
        with pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, tuple(params))
            return list(cur.fetchall())
    except (OperationalError, PoolTimeout):
        raise HTTPException(status_code=503, detail="database unavailable") from None


def _row(pool: ConnectionPool, sql: str, params: Iterable[Any] = ()) -> dict | None:
    rows = _rows(pool, sql, params)
    return rows[0] if rows else None


def _trending_row(item: dict) -> dict:
    return {
        "video_id": item["video_id"],
        "platform": item["platform"],
        "category": item["category"],
        "post_type": item["post_type"],
        "description": item["description"],
        "created_at": item["created_at"],
        "author_username": item["author_username"],
        "author_nickname": item["author_nickname"],
        "author_followers": _metric(item["author_followers"]),
        "play_count": _metric(item["play_count"]),
        "like_count": _metric(item["like_count"]),
        "comment_count": _metric(item["comment_count"]),
        "share_count": _metric(item["share_count"]),
        "save_count": _metric(item["save_count"]),
        "repost_count": _metric(item["repost_count"]) if item["repost_count"] is not None else None,
        "total_engagement": _metric(item["total_engagement"]),
        "engagement_rate": _rate(item["engagement_rate"]),
        "save_rate": _rate(item["save_rate"]),
        "share_rate": _rate(item["share_rate"]),
        "reach_ratio": _rate(item["reach_ratio"]),
        "duration": item["duration"],
        "language": item["language"],
        "hashtags": _parse_text_array(item["hashtags"]),
        "music_id": item["music_id"],
        "music_title": item["music_title"],
        "cover_url": item["cover_url"],
        "video_url": item["video_url"],
        "author_url": item["author_url"],
    }


def _creator_summary(row: dict) -> dict:
    return {
        "username": row["username"],
        "nickname": row["nickname"],
        "status": row["status"],
        "followers": _metric(row["followers"]),
        "total_likes": _metric(row["total_likes"]),
        "post_count_sampled": _metric(row["post_count_sampled"]),
        "post_type_counts": _parse_post_type_counts(row["post_type_counts"]),
        "avg_views": _metric(row["avg_views"]),
        "median_views": _metric(row["median_views"]),
        "max_views": _metric(row["max_views"]),
        "min_views": _metric(row["min_views"]),
        "avg_likes": _metric(row["avg_likes"]),
        "avg_comments": _metric(row["avg_comments"]),
        "avg_shares": _metric(row["avg_shares"]),
        "avg_saves": _metric(row["avg_saves"]),
        "total_engagement": _metric(row["total_engagement"]),
        "engagement_rate": _rate(row["engagement_rate"]),
        "views_per_follower": _rate(row["views_per_follower"]),
        "posts_per_week": _rate(row["posts_per_week"]),
        "days_since_last_post": row["days_since_last_post"],
        "top_hashtags": _parse_text_array(row["top_hashtags"]),
    }


def _post_row(row: dict) -> dict:
    return {
        "post_id": row["post_id"],
        "platform": row["platform"],
        "username": row["username"],
        "post_type": row["post_type"],
        "image_count": row["image_count"],
        "post_url": row["post_url"],
        "author_nickname": row["author_nickname"],
        "followers": _metric(row["followers"]),
        "description": row["description"],
        "created_at": row["created_at"],
        "views": _metric(row["views"]),
        "likes": _metric(row["likes"]),
        "comments": _metric(row["comments"]),
        "shares": _metric(row["shares"]),
        "saves": _metric(row["saves"]),
        "reposts": _metric(row["reposts"]) if row["reposts"] is not None else None,
        "total_engagement": _metric(row["total_engagement"]),
        "engagement_rate": _rate(row["engagement_rate"]),
        "save_rate": _rate(row["save_rate"]),
        "share_rate": _rate(row["share_rate"]),
        "reach_ratio": _rate(row["reach_ratio"]),
        "duration": row["duration"],
        "hashtags": _parse_text_array(row["hashtags"]),
        "music_title": row["music_title"],
    }


def _require_api_key(api_key: str | None):
    """Build a dependency enforcing the bearer token when api_key is set."""

    def check_api_key(request: Request) -> None:
        if not api_key:
            return
        auth = request.headers.get("authorization", "")
        supplied = auth[len("Bearer ") :] if auth.startswith("Bearer ") else ""
        # Compare bytes: compare_digest rejects non-ASCII str with a TypeError,
        # which would turn a malformed token into a 500 instead of a 401.
        if not supplied or not hmac.compare_digest(
            supplied.encode("utf-8"), api_key.encode("utf-8")
        ):
            raise HTTPException(
                status_code=401,
                detail="Unauthorized: missing or invalid bearer token",
                headers={"WWW-Authenticate": "Bearer"},
            )

    return check_api_key


def create_app(dsn: str | None = None, api_key: str | None = None) -> FastAPI:
    """Build the FastAPI application with its own connection pool."""
    if api_key is None:
        api_key = os.environ.get("API_KEY") or None
    database_url = get_database_url(dsn)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        pool = create_pool(database_url)
        app.state.pool = pool
        try:
            yield
        finally:
            pool.close()

    # FastAPI's /docs, /redoc and /openapi.json are added without a dependency,
    # so leaving them on would contradict the "every route except /health needs
    # a bearer token" contract. They are dev conveniences, so disable them
    # exactly when auth is enabled.
    docs_kwargs: dict[str, Any] = (
        {"docs_url": None, "redoc_url": None, "openapi_url": None} if api_key else {}
    )
    app = FastAPI(
        title="TikTok Marketing Intelligence",
        version="0.2.0",
        lifespan=lifespan,
        **docs_kwargs,
    )

    origins_env = os.environ.get("CORS_ORIGINS", "").strip()
    if origins_env:
        origins = [o.strip() for o in origins_env.split(",") if o.strip()]
        if "*" in origins:
            allow_origins = ["*"]
            allow_credentials = False
        else:
            allow_origins = origins
            allow_credentials = True
        app.add_middleware(
            CORSMiddleware,
            allow_origins=allow_origins,
            allow_credentials=allow_credentials,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    require_api_key = _require_api_key(api_key)

    # --- /health: no auth ----------------------------------------------------


    @app.get("/health", response_model=HealthResponse)
    def health(request: Request):
        pool = request.app.state.pool

        def probe(sql: str) -> dict | None:
            """Health-only probe: tolerate an unreachable database."""
            try:
                with pool.connection(timeout=2) as conn, conn.cursor(
                    row_factory=dict_row
                ) as cur:
                    cur.execute(sql)
                    return cur.fetchone()
            except (OperationalError, PoolTimeout):
                return None

        snap = probe(
            """
            SELECT snapshot_id, collected_at, item_count
            FROM snapshots
            ORDER BY collected_at DESC, loaded_at DESC
            LIMIT 1
            """,
        )
        creator_count = probe("SELECT COUNT(*) AS n FROM creators")
        body = {
            "status": "ok" if creator_count is not None else "degraded",
            "database": "connected" if creator_count is not None else "unavailable",
            "latest_snapshot": snap["snapshot_id"] if snap else None,
            "collected_at": snap["collected_at"] if snap else None,
            "items": _metric(snap["item_count"]) if snap else 0,
            "creators": _metric(creator_count["n"]) if creator_count else 0,
        }
        if creator_count is None:
            # jsonable_encoder converts the datetime so JSONResponse can render it.
            return JSONResponse(status_code=503, content=jsonable_encoder(body))
        return body


    @app.get("/overview", response_model=OverviewResponse,
             dependencies=[Depends(require_api_key)])
    def overview(request: Request):
        pool = request.app.state.pool
        snap = _row(
            pool,
            """
            SELECT snapshot_id, collected_at, item_count, summary
            FROM snapshots
            ORDER BY collected_at DESC, loaded_at DESC
            LIMIT 1
            """,
        )
        if snap is None:
            raise HTTPException(status_code=404, detail="No snapshots loaded yet")
        summary = snap["summary"]
        if isinstance(summary, str):
            import json

            try:
                summary = json.loads(summary)
            except ValueError:
                summary = {}
        if not isinstance(summary, dict):
            summary = {}
        # discovery.py summary has total_items, by_category, by_category_detail,
        # languages, top_hashtags, top_sounds, top_creators, top_by_views.
        # Derive the contract fields from those when direct keys are absent.
        by_category = summary.get("by_category")
        if not isinstance(by_category, dict):
            by_category = {}
        detail = summary.get("by_category_detail")
        if not isinstance(detail, dict):
            detail = {}
        category_count = summary.get("category_count")
        if category_count is None:
            category_count = len(by_category) or len(detail)
        creator_count = summary.get("creator_count")
        if creator_count is None:
            # Distinct authors in the latest snapshot's items (the summary itself
            # carries no creator_count; the creators table is a separate sample).
            creators_row = _row(
                pool,
                f"""
                SELECT COUNT(DISTINCT author_username) AS n
                FROM trending_items
                WHERE snapshot_id = {_LATEST_SNAPSHOT_SQL}
                  AND author_username IS NOT NULL
                """,
            )
            creator_count = _metric(creators_row["n"]) if creators_row else 0
        post_types = summary.get("post_types")
        if not isinstance(post_types, dict) or not post_types:
            # Aggregate post_types across by_category_detail entries.
            agg: dict[str, int] = {}
            for entry in detail.values():
                if isinstance(entry, dict) and isinstance(entry.get("post_types"), dict):
                    for name, count in entry["post_types"].items():
                        try:
                            agg[str(name)] = agg.get(str(name), 0) + int(count)
                        except (TypeError, ValueError):
                            continue
            post_types = agg
        verification_row = _row(
            pool,
            "SELECT payload FROM verification_runs ORDER BY generated_at DESC LIMIT 1",
        )
        verification = verification_row["payload"] if verification_row else None
        return {
            "snapshot": snap["snapshot_id"],
            "collected_at": snap["collected_at"],
            "total_items": summary.get("total_items") or snap.get("item_count") or 0,
            "category_count": category_count,
            "creator_count": creator_count,
            "post_types": post_types,
            "top_hashtags": _parse_json_list(summary.get("top_hashtags")),
            "top_sounds": _parse_json_list(summary.get("top_sounds")),
            "verification": verification,
        }


    @app.get("/categories", response_model=list[CategoryStat],
             dependencies=[Depends(require_api_key)])
    def categories(request: Request):
        pool = request.app.state.pool
        rows = _rows(
            pool,
            f"""
            SELECT category,
                   COUNT(*) AS items,
                   PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY play_count) AS median_views,
                   COALESCE(SUM(play_count), 0) AS total_views,
                   COUNT(*) FILTER (WHERE post_type = 'video') AS video,
                   COUNT(*) FILTER (WHERE post_type = 'carousel') AS carousel,
                   COUNT(*) FILTER (WHERE post_type = 'image') AS image
            FROM trending_items
            WHERE snapshot_id = {_LATEST_SNAPSHOT_SQL}
              AND category IS NOT NULL
            GROUP BY category
            ORDER BY items DESC
            """,
        )
        return [
            {
                "category": row["category"],
                "items": _metric(row["items"]),
                "median_views": _metric(row["median_views"]),
                "total_views": _metric(row["total_views"]),
                "post_types": {
                    "video": _metric(row["video"]),
                    "carousel": _metric(row["carousel"]),
                    "image": _metric(row["image"]),
                },
            }
            for row in rows
        ]


    @app.get("/trending", response_model=TrendingResponse,
             dependencies=[Depends(require_api_key)])
    def trending(
        request: Request,
        category: str | None = None,
        post_type: str | None = None,
        min_views: int | None = Query(default=None, ge=0),
        sort: str = Query(default="views"),
        limit: int = Query(default=50),
        offset: int = Query(default=0),
    ):
        pool = request.app.state.pool
        order_by = _TRENDING_SORTS.get(sort, _TRENDING_SORTS["views"])
        # Resolve the snapshot once: a second query could observe a different
        # snapshot and label these rows with the wrong id.
        latest = _row(
            pool,
            "SELECT snapshot_id AS sid FROM snapshots "
            "ORDER BY collected_at DESC, loaded_at DESC LIMIT 1",
        )
        if latest is None:
            return {"snapshot": None, "count": 0, "items": []}
        where = "WHERE snapshot_id = %s"
        params: list[Any] = [latest["sid"]]
        if category:
            params.append(category)
            where += " AND category = %s"
        if post_type:
            params.append(post_type)
            where += " AND post_type = %s"
        if min_views is not None:
            params.append(min_views)
            where += " AND play_count >= %s"
        sql = f"SELECT * FROM trending_items {where} ORDER BY {order_by}"
        params.append(_clamp_limit(limit, 50))
        sql += " LIMIT %s"
        params.append(_clamp_int(offset, 0, 10**9, 0))
        sql += " OFFSET %s"
        rows = _rows(pool, sql, params)
        items = [_trending_row(row) for row in rows]
        return {
            "snapshot": latest["sid"],
            "count": len(items),
            "items": items,
        }


    @app.get("/trending/{video_id}", response_model=TrendingItem,
             dependencies=[Depends(require_api_key)])
    def trending_detail(request: Request, video_id: str):
        pool = request.app.state.pool
        row = _row(
            pool,
            f"""
            SELECT *
            FROM trending_items
            WHERE snapshot_id = {_LATEST_SNAPSHOT_SQL}
              AND video_id = %s
            """,
            (video_id,),
        )
        if row is None:
            raise HTTPException(status_code=404, detail="Video not found in latest snapshot")
        return _trending_row(row)


    @app.get("/creators", response_model=CreatorsResponse,
             dependencies=[Depends(require_api_key)])
    def creators(
        request: Request,
        status: str | None = None,
        sort: str = Query(default="followers"),
        limit: int = Query(default=50),
        offset: int = Query(default=0),
    ):
        pool = request.app.state.pool
        order_by = _CREATOR_SORTS.get(sort, _CREATOR_SORTS["followers"])
        where = "WHERE TRUE"
        params: list[Any] = []
        if status:
            params.append(status)
            where += " AND status = %s"
        sql = f"SELECT * FROM creators {where} ORDER BY {order_by}"
        params.append(_clamp_limit(limit, 50))
        sql += " LIMIT %s"
        params.append(_clamp_int(offset, 0, 10**9, 0))
        sql += " OFFSET %s"
        rows = _rows(pool, sql, params)
        return {"count": len(rows), "items": [_creator_summary(row) for row in rows]}


    @app.get("/creators/{username}", response_model=CreatorSummary,
             dependencies=[Depends(require_api_key)])
    def creator_detail(request: Request, username: str):
        pool = request.app.state.pool
        row = _row(pool, "SELECT * FROM creators WHERE username = %s", (username,))
        if row is None:
            raise HTTPException(status_code=404, detail="Creator not found")
        return _creator_summary(row)


    @app.get("/creators/{username}/posts", dependencies=[Depends(require_api_key)])
    def creator_posts(
        request: Request,
        username: str,
        post_type: str | None = None,
        limit: int = Query(default=100),
        offset: int = Query(default=0),
    ):
        pool = request.app.state.pool
        exists = _row(
            pool, "SELECT 1 AS one FROM creators WHERE username = %s", (username,)
        )
        if exists is None:
            raise HTTPException(status_code=404, detail="Creator not found")
        where = "WHERE username = %s"
        params: list[Any] = [username]
        if post_type:
            params.append(post_type)
            where += " AND post_type = %s"
        sql = f"SELECT * FROM creator_posts {where} ORDER BY created_at DESC NULLS LAST"
        params.append(_clamp_limit(limit, 100))
        sql += " LIMIT %s"
        params.append(_clamp_int(offset, 0, 10**9, 0))
        sql += " OFFSET %s"
        rows = _rows(pool, sql, params)
        return {"username": username, "count": len(rows), "items": [_post_row(r) for r in rows]}


    @app.get("/posts", response_model=PostsResponse,
             dependencies=[Depends(require_api_key)])
    def posts(
        request: Request,
        username: str | None = None,
        post_type: str | None = None,
        min_views: int | None = Query(default=None, ge=0),
        sort: str = Query(default="views"),
        limit: int = Query(default=100),
        offset: int = Query(default=0),
    ):
        pool = request.app.state.pool
        order_by = _POST_SORTS.get(sort, _POST_SORTS["views"])
        where = "WHERE TRUE"
        params: list[Any] = []
        if username:
            params.append(username)
            where += " AND username = %s"
        if post_type:
            params.append(post_type)
            where += " AND post_type = %s"
        if min_views is not None:
            params.append(min_views)
            where += " AND views >= %s"
        sql = f"SELECT * FROM creator_posts {where} ORDER BY {order_by}"
        params.append(_clamp_limit(limit, 100))
        sql += " LIMIT %s"
        params.append(_clamp_int(offset, 0, 10**9, 0))
        sql += " OFFSET %s"
        rows = _rows(pool, sql, params)
        return {"count": len(rows), "items": [_post_row(row) for row in rows]}


    @app.get("/diff/latest", dependencies=[Depends(require_api_key)])
    def diff_latest(request: Request):
        pool = request.app.state.pool
        row = _row(
            pool,
            """
            SELECT current_snapshot, previous_snapshot, current_collected_at,
                   previous_collected_at, window_hours, payload
            FROM diffs
            ORDER BY loaded_at DESC
            LIMIT 1
            """,
        )
        if row is None:
            raise HTTPException(status_code=404, detail="No diff available")
        return {
            "current_snapshot": row["current_snapshot"],
            "previous_snapshot": row["previous_snapshot"],
            "current_collected_at": row["current_collected_at"],
            "previous_collected_at": row["previous_collected_at"],
            "window_hours": _rate(row["window_hours"]),
            "payload": row["payload"],
        }


    @app.get("/snapshots", response_model=list[SnapshotInfo],
             dependencies=[Depends(require_api_key)])
    def snapshots(request: Request, limit: int = Query(default=20)):
        pool = request.app.state.pool
        rows = _rows(
            pool,
            """
            SELECT snapshot_id, collected_at, item_count, loaded_at
            FROM snapshots
            ORDER BY collected_at DESC, loaded_at DESC
            LIMIT %s
            """,
            (_clamp_limit(limit, 20),),
        )
        return [
            {
                "snapshot_id": row["snapshot_id"],
                "collected_at": row["collected_at"],
                "item_count": _metric(row["item_count"]),
                "loaded_at": row["loaded_at"],
            }
            for row in rows
        ]


    @app.get("/verification/latest", dependencies=[Depends(require_api_key)])
    def verification_latest(request: Request):
        pool = request.app.state.pool
        row = _row(
            pool,
            """
            SELECT run_id, generated_at, input, sample_size, checked, matched,
                   mismatched, failed, unsupported, payload
            FROM verification_runs
            ORDER BY generated_at DESC
            LIMIT 1
            """,
        )
        if row is None:
            raise HTTPException(status_code=404, detail="No verification run available")
        return {
            "run_id": row["run_id"],
            "generated_at": row["generated_at"],
            "input": row["input"],
            "sample_size": _metric(row["sample_size"]),
            "checked": _metric(row["checked"]),
            "matched": _metric(row["matched"]),
            "mismatched": _metric(row["mismatched"]),
            "failed": _metric(row["failed"]),
            "unsupported": _metric(row["unsupported"]),
            "payload": row["payload"],
        }


    @app.get("/opportunities", response_model=list[Opportunity],
             dependencies=[Depends(require_api_key)])
    def opportunities(request: Request, limit: int = Query(default=5)):
        pool = request.app.state.pool
        snap = _row(
            pool,
            """
            SELECT summary
            FROM snapshots
            ORDER BY collected_at DESC, loaded_at DESC
            LIMIT 1
            """,
        )
        if snap is None:
            raise HTTPException(status_code=404, detail="No snapshots loaded yet")
        summary = snap["summary"]
        if isinstance(summary, str):
            import json

            try:
                summary = json.loads(summary)
            except ValueError:
                summary = {}
        if not isinstance(summary, dict):
            summary = {}
        details = summary.get("by_category_detail")
        if not isinstance(details, dict):
            details = {}
        def _median(detail: Any) -> float:
            """Sort key: median views for one category detail entry."""
            if not isinstance(detail, dict):
                return 0.0
            try:
                return float(detail.get("median_views") or 0)
            except (TypeError, ValueError):
                return 0.0

        ranked = sorted(details.items(), key=lambda kv: _median(kv[1]), reverse=True)
        opportunities: list[dict] = []
        for category, detail in ranked[:_clamp_limit(limit, 5)]:
            if not isinstance(detail, dict):
                continue
            post_types: dict[str, int] = {}
            raw_post_types = detail.get("post_types")
            if isinstance(raw_post_types, dict):
                for k, v in raw_post_types.items():
                    try:
                        post_types[str(k)] = int(v)
                    except (TypeError, ValueError):
                        continue
            best_post_type = (
                max(post_types, key=post_types.get) if post_types else None
            )
            def _name(entry: Any) -> str:
                """Extract display name from a scalar or {value,...} dict entry."""
                if isinstance(entry, dict):
                    for key in ("value", "username", "title", "sound", "hashtag", "tag", "name"):
                        if entry.get(key) is not None:
                            return str(entry[key])
                    return ""
                return str(entry)

            hashtags = [_name(h) for h in _parse_json_list(detail.get("top_hashtags"))]
            sounds = [_name(s) for s in _parse_json_list(detail.get("top_sounds"))]
            creators = [_name(c) for c in _parse_json_list(detail.get("top_creators"))]
            example_url = detail.get("example_video_url")
            if not isinstance(example_url, str) or not example_url:
                # discovery.py stores example videos under top_videos[0].video_url.
                top_videos = detail.get("top_videos")
                if isinstance(top_videos, list) and top_videos:
                    first = top_videos[0]
                    if isinstance(first, dict):
                        url = first.get("video_url")
                        if isinstance(url, str):
                            example_url = url
            if example_url is not None and not isinstance(example_url, str):
                example_url = None
            median_views = detail.get("median_views")
            try:
                median_views = int(median_views)
            except (TypeError, ValueError):
                median_views = 0
            action_parts = []
            if sounds:
                action_parts.append(f"ride the sound '{sounds[0]}'")
            if hashtags:
                action_parts.append(f"use the hashtag #{hashtags[0].lstrip('#')}")
            if creators:
                action_parts.append(f"collate with @{creators[0].lstrip('@')}")
            action = (
                "In this category: " + "; ".join(action_parts) + "."
                if action_parts
                else "No specific signal; monitor this category."
            )
            opportunities.append(
                {
                    "category": str(category),
                    "median_views": median_views,
                    "best_post_type": best_post_type,
                    "top_hashtags": hashtags,
                    "top_sounds": sounds,
                    "top_creators": creators,
                    "example_video_url": example_url,
                    "action": action,
                }
            )
        return opportunities


    @app.get("/coverage", response_model=CoverageResponse,
             dependencies=[Depends(require_api_key)])
    def coverage():
        return COVERAGE

    return app


# Module-level app for `uvicorn tiktok_marketing.api:app`.
app = create_app()


def main() -> None:
    """Run a local dev server."""
    import uvicorn

    uvicorn.run(
        "tiktok_marketing.api:app",
        host=os.environ.get("HOST", "127.0.0.1"),
        port=int(os.environ.get("PORT", "8000")),
        reload=bool(os.environ.get("RELOAD")),
    )


if __name__ == "__main__":
    main()
