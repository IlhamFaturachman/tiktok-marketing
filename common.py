"""Shared helpers: profile metadata extraction and hashtag parsing."""

from __future__ import annotations

import re
from datetime import datetime, timezone

HASHTAG_PATTERN = re.compile(r"#([\w\u00c0-\u024f]{2,50})")


def hashtags_from_text(text: str) -> list[str]:
    """Pull hashtags out of a caption, preserving order and dropping duplicates."""
    seen: list[str] = []
    for match in HASHTAG_PATTERN.finditer(text or ""):
        tag = match.group(1)
        if tag.lower() not in {t.lower() for t in seen}:
            seen.append(tag)
    return seen


def iso_from_timestamp(value) -> str:
    """Convert a unix timestamp to an ISO date string, or return empty."""
    if isinstance(value, (int, float)) and value > 0:
        return datetime.fromtimestamp(value, tz=timezone.utc).isoformat()
    return ""


def profile_metadata(page) -> dict:
    """Read follower count and post count from a rendered profile page.

    The counters render in the profile header before any feed request is made,
    so this survives the CAPTCHA gate that blocks the video grid.
    """
    data = page.evaluate(
        """() => {
            const out = {};
            const strong = [...document.querySelectorAll('[data-e2e]')];
            for (const el of strong) {
                const key = el.getAttribute('data-e2e') || '';
                if (key.startsWith('followers-count')) out.followers = el.innerText;
                if (key.startsWith('likes-count')) out.likes = el.innerText;
                if (key.startsWith('video-count')) out.videos = el.innerText;
                if (key === 'user-title') out.nickname = el.innerText;
                if (key === 'user-bio') out.bio = el.innerText;
            }
            if (!out.followers) {
                const m = document.body.innerText.match(/([\\d.,]+[KMB]?)\\s*Followers/i);
                if (m) out.followers = m[1];
            }
            if (!out.likes) {
                const m = document.body.innerText.match(/([\\d.,]+[KMB]?)\\s*Likes/i);
                if (m) out.likes = m[1];
            }
            return out;
        }"""
    )
    return data


def parse_count(text: str) -> int:
    """Turn '97.6M', '1,234', '75.9K' into an integer, accepting en and id separators.

    Rules when both ',' and '.' appear: the rightmost one is the decimal
    separator and the other is dropped as grouping. With a single separator,
    exactly three digits after it means thousands grouping, otherwise it is a
    decimal point; repeated identical separators always mean grouping.
    """
    if not text:
        return 0
    cleaned = "".join(str(text).split()).upper()
    multiplier = 1
    if cleaned.endswith("K"):
        multiplier, cleaned = 1_000, cleaned[:-1]
    elif cleaned.endswith("M"):
        multiplier, cleaned = 1_000_000, cleaned[:-1]
    elif cleaned.endswith("B"):
        multiplier, cleaned = 1_000_000_000, cleaned[:-1]
    has_comma, has_dot = "," in cleaned, "." in cleaned
    if has_comma and has_dot:
        decimal_sep = "," if cleaned.rfind(",") > cleaned.rfind(".") else "."
        cleaned = cleaned.replace("." if decimal_sep == "," else ",", "")
        cleaned = cleaned.replace(decimal_sep, ".")
    elif has_comma or has_dot:
        sep = "," if has_comma else "."
        parts = cleaned.split(sep)
        if len(parts) > 2 or len(parts[-1]) == 3:
            cleaned = cleaned.replace(sep, "")
        else:
            cleaned = cleaned.replace(sep, ".")
    try:
        return int(round(float(cleaned) * multiplier))
    except ValueError:
        return 0
