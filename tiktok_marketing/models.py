"""Pydantic models for the TikTok marketing API."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

# --- Query parameter bundles -------------------------------------------------


class TrendingQuery(BaseModel):
    """Filters for /trending."""

    category: str | None = None
    post_type: str | None = None
    min_views: int | None = Field(default=None, ge=0)
    sort: str = "views"
    limit: int = Field(default=50, ge=1, le=500)
    offset: int = Field(default=0, ge=0)


class CreatorsQuery(BaseModel):
    """Filters for /creators."""

    status: str | None = None
    sort: str = "followers"
    limit: int = Field(default=50, ge=1, le=500)
    offset: int = Field(default=0, ge=0)


class PostsQuery(BaseModel):
    """Filters for /posts and /creators/{username}/posts."""

    username: str | None = None
    post_type: str | None = None
    min_views: int | None = Field(default=None, ge=0)
    sort: str = "views"
    limit: int = Field(default=100, ge=1, le=500)
    offset: int = Field(default=0, ge=0)


# --- Health / overview -------------------------------------------------------


class HealthResponse(BaseModel):
    status: str
    database: str
    latest_snapshot: str | None
    collected_at: datetime | None
    items: int
    creators: int


class OverviewResponse(BaseModel):
    snapshot: str
    collected_at: datetime
    total_items: int
    category_count: int
    creator_count: int
    post_types: dict[str, int]
    # The collector emits [{value, count}] but a hand-built snapshot may carry
    # bare strings, so validate the container only.
    top_hashtags: list[Any]
    top_sounds: list[Any]
    verification: dict[str, Any] | None


# --- Categories / trending ---------------------------------------------------


class CategoryStat(BaseModel):
    category: str
    items: int
    median_views: int
    total_views: int
    post_types: dict[str, int]


class TrendingItem(BaseModel):
    video_id: str
    platform: str
    category: str | None
    post_type: str | None
    description: str | None
    created_at: datetime | None
    author_username: str | None
    author_nickname: str | None
    author_followers: int | None
    play_count: int
    like_count: int
    comment_count: int
    share_count: int
    save_count: int
    repost_count: int | None
    total_engagement: int
    engagement_rate: float
    save_rate: float
    share_rate: float
    reach_ratio: float
    duration: int | None
    language: str | None
    hashtags: list[str]
    music_id: str | None
    music_title: str | None
    cover_url: str | None
    video_url: str | None
    author_url: str | None


class TrendingResponse(BaseModel):
    snapshot: str | None
    count: int
    items: list[TrendingItem]


# --- Creators / posts --------------------------------------------------------


class CreatorSummary(BaseModel):
    username: str
    nickname: str | None
    status: str | None
    followers: int
    total_likes: int
    post_count_sampled: int
    post_type_counts: dict[str, int]
    avg_views: int
    median_views: int
    max_views: int
    min_views: int
    avg_likes: int
    avg_comments: int
    avg_shares: int
    avg_saves: int
    total_engagement: int
    engagement_rate: float
    views_per_follower: float
    posts_per_week: float
    days_since_last_post: int | None
    top_hashtags: list[str]


class CreatorsResponse(BaseModel):
    count: int
    items: list[CreatorSummary]


class CreatorPost(BaseModel):
    post_id: str
    platform: str
    username: str
    post_type: str | None
    image_count: int | None
    post_url: str | None
    author_nickname: str | None
    followers: int
    description: str | None
    created_at: datetime | None
    views: int
    likes: int
    comments: int
    shares: int
    saves: int
    reposts: int | None
    total_engagement: int
    engagement_rate: float
    save_rate: float
    share_rate: float
    reach_ratio: float
    duration: int | None
    hashtags: list[str]
    music_title: str | None


class CreatorPostsResponse(BaseModel):
    username: str
    count: int
    items: list[CreatorPost]


class PostsResponse(BaseModel):
    count: int
    items: list[CreatorPost]


# --- History / verification / snapshots --------------------------------------


class SnapshotInfo(BaseModel):
    snapshot_id: str
    collected_at: datetime
    item_count: int
    loaded_at: datetime | None


# --- Opportunities / coverage ------------------------------------------------


class Opportunity(BaseModel):
    category: str
    median_views: int
    best_post_type: str | None
    top_hashtags: list[str]
    top_sounds: list[str]
    top_creators: list[str]
    example_video_url: str | None
    action: str


class CoverageResponse(BaseModel):
    platforms: list[str]
    post_types: list[str]
    metrics: dict[str, bool]
    features: dict[str, bool]
    limitations: list[str]
