"""Shared timestamp conversion."""

from __future__ import annotations

from datetime import datetime, timezone


def iso_from_timestamp(value) -> str:
    """Convert a unix timestamp to an ISO date string, or return empty."""
    if isinstance(value, (int, float)) and value > 0:
        return datetime.fromtimestamp(value, tz=timezone.utc).isoformat()
    return ""
