#!/usr/bin/env python3
"""Snapshot/diff CLI for discovery JSON.

Copies the current discovery snapshot into the history directory, diffs it
against the previous stored snapshot, and applies retention.

Usage:
    python3 history.py [--snapshot PATH] [--history-dir DIR] [--keep N]
"""

import argparse
import json
import os
import tempfile
from datetime import UTC, datetime

DEFAULT_SNAPSHOT = "data/trending.json"
DEFAULT_HISTORY_DIR = "data/history"
DEFAULT_KEEP = 30
TOP_N = 50

DIFF_NOTE = (
    "dropped means the video was not observed in this run's sample, "
    "not proof of decline"
)


def parse_args():
    parser = argparse.ArgumentParser(description="Snapshot/diff discovery JSON.")
    parser.add_argument("--snapshot", default=DEFAULT_SNAPSHOT,
                        help="Path to the current discovery snapshot JSON")
    parser.add_argument("--history-dir", default=DEFAULT_HISTORY_DIR,
                        help="Directory holding historical snapshots and diffs")
    parser.add_argument("--keep", type=int, default=DEFAULT_KEEP,
                        help="Number of snapshot files to retain")
    return parser.parse_args()


def load_snapshot(path):
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise TypeError(f"snapshot {path} is not a JSON object")
    return data


def snapshot_id(data, path):
    """YYYYMMDDTHHMMSSZ from collected_at, falling back to file mtime (UTC)."""
    raw = data.get("collected_at")
    if isinstance(raw, str) and raw.strip():
        try:
            dt = datetime.fromisoformat(raw.strip())
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=UTC)
            return dt.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
        except ValueError:
            pass
    mtime = os.path.getmtime(path)
    return datetime.fromtimestamp(mtime, tz=UTC).strftime(
        "%Y%m%dT%H%M%SZ")


def parse_collected_at(raw):
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        dt = datetime.fromisoformat(raw.strip())
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt


def index_items(data):
    """Map video_id -> item, skipping malformed entries. Last one wins."""
    items = data.get("items")
    if not isinstance(items, list):
        return {}
    indexed = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        video_id = item.get("video_id")
        if video_id is None or video_id == "":
            continue
        indexed[str(video_id)] = item
    return indexed


def author_of(item):
    username = item.get("author_username")
    if username:
        return str(username)
    nickname = item.get("author_nickname")
    return str(nickname) if nickname else ""


def views_of(item):
    views = item.get("play_count")
    return views if isinstance(views, (int, float)) else 0


def video_url_of(item):
    return f"https://www.tiktok.com/@{author_of(item)}/video/{item.get('video_id', '')}"


def description_of(item):
    description = item.get("description")
    if not isinstance(description, str):
        return ""
    return description[:120]


def engagement_rate_of(item):
    views = views_of(item)
    if not views:
        return 0.0
    engaged = 0
    for key in ("like_count", "comment_count", "share_count", "save_count"):
        value = item.get(key)
        if isinstance(value, (int, float)):
            engaged += value
    # Percent over views, matching discovery/profiles and DATA_CONTRACT.md.
    return round(engaged / views * 100, 2)


def new_entry(item):
    return {
        "video_id": str(item.get("video_id", "")),
        "video_url": video_url_of(item),
        "category": str(item.get("category", "")),
        "author": author_of(item),
        "views": views_of(item),
        "engagement_rate": engagement_rate_of(item),
        "description": description_of(item),
    }


def dropped_entry(item):
    return {
        "video_id": str(item.get("video_id", "")),
        "category": str(item.get("category", "")),
        "author": author_of(item),
        "views": views_of(item),
        "description": description_of(item),
    }


def atomic_write_bytes(path, payload):
    directory = os.path.dirname(path) or "."
    fd, tmp_path = tempfile.mkstemp(dir=directory, suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
        os.replace(tmp_path, path)
    except BaseException:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def copy_into_history(src, dst):
    with open(src, "rb") as fh:
        payload = fh.read()
    atomic_write_bytes(dst, payload)


def list_snapshots(history_dir):
    """snapshot_*.json paths sorted newest-first by filename."""
    try:
        names = os.listdir(history_dir)
    except FileNotFoundError:
        return []
    names = sorted(
        (n for n in names
         if n.startswith("snapshot_") and n.endswith(".json")),
        reverse=True,
    )
    return [os.path.join(history_dir, n) for n in names]


def apply_retention(history_dir, keep):
    paths = list_snapshots(history_dir)
    for path in paths[keep:]:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass


def build_diff(current_data, previous_data, current_id, previous_path):
    current_collected = current_data.get("collected_at")
    previous_collected = previous_data.get("collected_at") \
        if previous_data is not None else None

    window_hours = None
    if previous_data is not None:
        current_dt = parse_collected_at(current_collected)
        previous_dt = parse_collected_at(previous_collected)
        if current_dt is not None and previous_dt is not None:
            window_hours = round(
                (current_dt - previous_dt).total_seconds() / 3600.0, 2)

    current_items = index_items(current_data)
    previous_items = index_items(previous_data) if previous_data else {}

    new_ids = set(current_items) - set(previous_items)
    dropped_ids = set(previous_items) - set(current_items)
    common_ids = set(current_items) & set(previous_items)

    new_items = sorted(
        (current_items[i] for i in new_ids),
        key=views_of, reverse=True,
    )[:TOP_N]
    dropped_items = sorted(
        (previous_items[i] for i in dropped_ids),
        key=views_of, reverse=True,
    )[:TOP_N]

    gainers = []
    for video_id in common_ids:
        current_item = current_items[video_id]
        previous_item = previous_items[video_id]
        delta = views_of(current_item) - views_of(previous_item)
        entry = {
            "video_id": video_id,
            "video_url": video_url_of(current_item),
            "category": str(current_item.get("category", "")),
            "author": author_of(current_item),
            "delta_views": delta,
            "delta_per_hour": round(delta / window_hours, 2)
            if window_hours else 0.0,
            "views": views_of(current_item),
        }
        if delta <= 0:
            continue
        gainers.append(entry)
    gainers.sort(key=lambda e: e["delta_views"], reverse=True)
    gainers = gainers[:TOP_N]

    by_category = {}

    def bucket(category):
        return by_category.setdefault(
            str(category), {"new": 0, "dropped": 0, "gainers": 0})

    for video_id in new_ids:
        bucket(current_items[video_id].get("category", ""))["new"] += 1
    for video_id in dropped_ids:
        bucket(previous_items[video_id].get("category", ""))["dropped"] += 1
    for entry in gainers:
        bucket(entry["category"])["gainers"] += 1

    return {
        "current_snapshot": current_id,
        "previous_snapshot": os.path.basename(previous_path)
        if previous_path else None,
        "current_collected_at": current_collected
        if isinstance(current_collected, str) else None,
        "previous_collected_at": previous_collected
        if isinstance(previous_collected, str) else None,
        "window_hours": window_hours,
        "counts": {
            "current": len(current_items),
            "previous": len(previous_items),
            "new": len(new_ids),
            "dropped": len(dropped_ids),
            "common": len(common_ids),
        },
        "new": [new_entry(item) for item in new_items],
        "dropped": [dropped_entry(item) for item in dropped_items],
        "gainers": gainers,
        "by_category": dict(sorted(by_category.items())),
        "note": DIFF_NOTE,
    }


def main():
    args = parse_args()
    os.makedirs(args.history_dir, exist_ok=True)

    data = load_snapshot(args.snapshot)
    snapshot_id_value = snapshot_id(data, args.snapshot)

    previous_path = next(
        (path for path in list_snapshots(args.history_dir)
         if os.path.basename(path) != f"snapshot_{snapshot_id_value}.json"),
        None,
    )
    previous_data = load_snapshot(previous_path) if previous_path else None

    copy_into_history(
        args.snapshot,
        os.path.join(args.history_dir, f"snapshot_{snapshot_id_value}.json"))

    diff = build_diff(data, previous_data, snapshot_id_value, previous_path)

    payload = json.dumps(diff, indent=2, ensure_ascii=False).encode("utf-8")
    diff_path = os.path.join(args.history_dir, f"diff_{snapshot_id_value}.json")
    atomic_write_bytes(diff_path, payload)
    atomic_write_bytes(
        os.path.join(args.history_dir, "latest_diff.json"), payload)

    apply_retention(args.history_dir, args.keep)

    counts = diff["counts"]
    print(
        f"snapshot {snapshot_id_value}: "
        f"{counts['current']} current, {counts['previous']} previous, "
        f"{counts['new']} new, {counts['dropped']} dropped, "
        f"{counts['common']} common; "
        f"window={diff['window_hours']}h; diff -> {diff_path}"
    )


if __name__ == "__main__":
    main()
