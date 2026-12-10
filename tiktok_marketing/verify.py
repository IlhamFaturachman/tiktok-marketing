#!/usr/bin/env python3
"""Data-authenticity sampler: cross-check discovery JSON stats against live TikTok data via yt-dlp."""

import argparse
import json
import random
import subprocess
import sys
import time
from datetime import UTC, datetime

from .config import DEFAULT_DELAY

YTDLP_TIMEOUT = 120
ABSOLUTE_TOLERANCE = 10

# Comparison pairs: (api field, yt-dlp field, report label).
# yt-dlp's repost_count corresponds to TikTok shares, so it is compared to share_count.
METRICS = [
    ("play_count", "view_count", "views"),
    ("like_count", "like_count", "likes"),
    ("comment_count", "comment_count", "comments"),
    ("share_count", "repost_count", "shares"),
    ("save_count", "save_count", "saves"),
]

# Metrics recorded in per-item output.
REPORTED_METRICS = ("views", "likes")


def parse_args():
    parser = argparse.ArgumentParser(
        description="Sample discovery JSON and verify stats against live TikTok data via yt-dlp."
    )
    parser.add_argument("--input", default="data/trending.json", help="Discovery JSON to verify")
    parser.add_argument("--out", default="data/verification.json", help="Output report path")
    parser.add_argument("--sample", type=int, default=10, help="Sample size (top N + N random)")
    parser.add_argument("--top", type=int, default=5, help="Extra top-ranked items to include")
    parser.add_argument("--seed", type=int, default=42, help="Random seed for reproducible sampling")
    parser.add_argument("--delay", type=float, default=DEFAULT_DELAY, help="Seconds between yt-dlp checks")
    parser.add_argument("--threshold", type=float, default=5.0, help="Relative delta tolerance (percent)")
    args = parser.parse_args()
    if args.delay < DEFAULT_DELAY:
        parser.error(f"--delay must be at least {DEFAULT_DELAY} seconds")
    return args


def load_items(path):
    """Return the discovery item list, tolerating wrapped or bare-list JSON."""
    with open(path, encoding="utf-8") as fh:
        payload = json.load(fh)
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        items = payload.get("items")
        if isinstance(items, list):
            return [item for item in items if isinstance(item, dict)]
    raise ValueError("no usable item list found (expected an array or an object with 'items')")


def is_supported(item):
    """Only video posts with a usable web URL can be checked."""
    if not isinstance(item, dict):
        return False
    if item.get("post_type") not in (None, "video"):
        return False
    return bool(item.get("video_url"))


def to_number(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).strip().replace(",", ""))
    except ValueError:
        return None


def relative_delta_pct(api_value, checked_value):
    if api_value is None or checked_value is None:
        return None
    if api_value == 0 and checked_value == 0:
        return 0.0
    if api_value == 0:
        return None  # any nonzero checked value is an unbounded relative delta
    return abs(checked_value - api_value) / api_value * 100.0


def metric_status(api_value, checked_value, threshold):
    if api_value is None or checked_value is None:
        return "unknown"
    if abs(checked_value - api_value) <= ABSOLUTE_TOLERANCE:
        return "match"
    delta = relative_delta_pct(api_value, checked_value)
    # delta is None when api_value is 0 and checked_value is not: the relative
    # change is unbounded, so it can never be within a percentage threshold.
    if delta is not None and delta <= threshold:
        return "match"
    return "mismatch"


def check_video(video_url):
    """Run yt-dlp and extract counters. Returns (info_dict, error_message)."""
    command = [
        sys.executable,
        "-m",
        "yt_dlp",
        "--impersonate",
        "chrome",
        "--no-warnings",
        "--skip-download",
        "-J",
        video_url,
    ]
    try:
        result = subprocess.run(
            command, check=False, capture_output=True, text=True, timeout=YTDLP_TIMEOUT
        )
    except subprocess.TimeoutExpired:
        return None, f"yt-dlp timed out after {YTDLP_TIMEOUT}s"
    except OSError as exc:
        return None, f"failed to run yt-dlp: {exc}"
    if result.returncode != 0 or not result.stdout.strip():
        stderr_lines = (result.stderr or "").strip().splitlines()
        detail = stderr_lines[-1] if stderr_lines else f"exit code {result.returncode}"
        return None, f"yt-dlp failed: {detail}"
    try:
        return json.loads(result.stdout), None
    except json.JSONDecodeError:
        return None, "yt-dlp returned non-JSON output"


def sample_items(items, sample_size, top_size, seed):
    """Pick top-N by play_count plus N random others from all items, deduped by video_id.

    Unsupported items (no video_url / non-video post_type) can occupy sample slots;
    the caller marks them unsupported instead of checking them.
    """
    by_id = {}
    for item in items:
        vid = item.get("video_id")
        if vid is not None and vid not in by_id:
            by_id[vid] = item
    ranked = sorted(
        by_id.values(),
        key=lambda item: to_number(item.get("play_count")) or 0.0,
        reverse=True,
    )
    rng = random.Random(seed)
    random_ids = [item.get("video_id") for item in rng.sample(ranked, min(sample_size, len(ranked)))]
    chosen = list(dict.fromkeys([item.get("video_id") for item in ranked[:top_size]] + random_ids))
    return [by_id[vid] for vid in chosen]


def main():
    args = parse_args()
    try:
        items = load_items(args.input)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"ERROR: cannot read input {args.input!r}: {exc}")
        return 1

    sampled = sample_items(items, max(args.sample, 0), max(args.top, 0), args.seed)
    report_items = []
    counts = {"checked": 0, "matched": 0, "mismatched": 0, "failed": 0, "unsupported": 0}

    for index, item in enumerate(sampled):
        if index > 0 and args.delay > 0:
            time.sleep(args.delay)

        video_id = str(item.get("video_id") or "?")
        post_type = item.get("post_type")
        base = {
            "video_id": video_id,
            "author": item.get("author_username") or item.get("author") or "unknown",
            "category": item.get("category") or "unknown",
        }
        prefix = f"[{index + 1}/{len(sampled)}] {video_id}:"

        if not is_supported(item):
            counts["unsupported"] += 1
            reason = "missing video_url" if post_type in (None, "video") else f"post_type={post_type!r}"
            report_items.append({**base, "status": "unsupported", "error": reason})
            print(f"{prefix} unsupported ({reason})")
            continue

        info, error = check_video(item["video_url"])
        if info is None:
            counts["failed"] += 1
            report_items.append({**base, "status": "failed", "error": error})
            print(f"{prefix} failed ({error})")
            continue

        comparisons = {}
        for api_field, ytdlp_field, label in METRICS:
            api_value = to_number(item.get(api_field))
            checked_value = to_number(info.get(ytdlp_field))
            comparisons[label] = (api_value, checked_value, metric_status(api_value, checked_value, args.threshold))

        if all(api is None and checked is None for api, checked, _ in comparisons.values()):
            counts["failed"] += 1
            report_items.append({**base, "status": "failed", "error": "yt-dlp returned no comparable stat fields"})
            print(f"{prefix} failed (no stat fields in yt-dlp output)")
            continue

        counts["checked"] += 1
        entry = dict(base)
        for label in REPORTED_METRICS:
            api_value, checked_value, _ = comparisons[label]
            delta = relative_delta_pct(api_value, checked_value)
            entry[f"{label}_api"] = api_value
            entry[f"{label}_check"] = checked_value
            entry[f"{label}_delta_pct"] = round(delta, 2) if delta is not None else None
        if any(status == "mismatch" for _, _, status in comparisons.values()):
            counts["mismatched"] += 1
            entry["status"] = "mismatch"
            print(f"{prefix} mismatch")
        else:
            counts["matched"] += 1
            entry["status"] = "match"
            print(f"{prefix} match")
        report_items.append(entry)

    report = {
        "generated_at": datetime.now(UTC).isoformat(),
        "input": args.input,
        "sample_size": len(sampled),
        "summary": counts,
        "items": report_items,
    }
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2, ensure_ascii=False)
        fh.write("\n")

    print(
        f"Verification: {len(sampled)} sampled -> {counts['matched']} matched, "
        f"{counts['mismatched']} mismatched, {counts['failed']} failed, "
        f"{counts['unsupported']} unsupported (report: {args.out})"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
