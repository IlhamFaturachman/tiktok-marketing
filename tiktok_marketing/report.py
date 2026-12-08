"""Build the marketing XLSX report from discovery output.

Usage:
    python report.py [--input data/trending.json] [--creators data/creators.csv]
                     [--diff data/history/latest_diff.json] [--posts data/creators_posts.csv]
                     [--verification data/verification.json] [--out data/marketing_report.xlsx]
"""

from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

HEADER_FILL = PatternFill("solid", fgColor="1F3864")
HEADER_FONT = Font(bold=True, color="FFFFFF")
HYPERLINK_FONT = Font(color="0563C1", underline="single")
NOTE_FONT = Font(italic=True, color="808080")
SECTION_FONT = Font(bold=True, size=12)

COUNT_FMT = "#,##0"
RATE_FMT = "0.00"

CONTENT_COLUMNS = [
    ("Rank", 6, COUNT_FMT),
    ("Category", 16, None),
    ("Post type", 10, None),
    ("Images", 8, COUNT_FMT),
    ("Author", 20, None),
    ("Followers", 12, COUNT_FMT),
    ("Views", 12, COUNT_FMT),
    ("Likes", 12, COUNT_FMT),
    ("Comments", 11, COUNT_FMT),
    ("Shares", 10, COUNT_FMT),
    ("Saves", 10, COUNT_FMT),
    ("Reposts", 10, COUNT_FMT),
    ("Total engagement", 15, COUNT_FMT),
    ("ER %", 8, RATE_FMT),
    ("Save %", 8, RATE_FMT),
    ("Share %", 9, RATE_FMT),
    ("Reach x", 9, RATE_FMT),
    ("Duration s", 11, COUNT_FMT),
    ("Language", 10, None),
    ("Hashtags", 40, None),
    ("Sound", 30, None),
    ("Description", 60, None),
    ("URL", 45, None),
]

# Number formats for pass-through CSV/JSON columns, by header name.
COUNT_HEADERS = {
    "followers", "total_likes", "post_count_sampled", "video_count_sampled",
    "avg_views", "median_views", "max_views", "min_views", "avg_likes",
    "avg_comments", "avg_shares", "avg_saves", "total_engagement",
    "views", "likes", "comments", "shares", "saves", "reposts",
    "image_count", "duration", "checked", "matched", "mismatched",
    "failed", "unsupported", "views_api", "views_check", "likes_api",
    "likes_check", "views (api)", "views (check)", "likes (api)", "likes (check)",
}
RATE_HEADERS = {
    "engagement_rate", "save_rate", "share_rate", "reach_ratio",
    "views_per_follower", "posts_per_week", "views_delta_pct", "likes_delta_pct",
    "views Δ%", "likes Δ%",
}
CSV_WIDTHS = {
    "post_url": 45, "profile_url": 45, "url": 45, "description": 50,
    "hashtags": 35, "music_title": 28, "author_nickname": 22, "nickname": 20,
    "author": 20, "username": 18, "post_id": 20, "video_id": 20,
    "platform": 10, "post_type": 10, "status": 12, "created_at": 26,
    "top_hashtags": 40, "top_creators": 30, "post_type_counts": 20, "error": 40,
}

README_SECTIONS = [
    ("Source", [
        "Collected from TikTok's public web endpoints by discovery.py, profiles.py and verify.py; see the Overview sheet for the collection date.",
        "Content sheet: trending posts from the explore feed, sampled per category.",
        "Creator posts sheet: each tracked creator's recent posts sampled from their profile collection, including photo/carousel posts.",
        "Verification sheet: re-check of API stats for a sample of videos.",
        "Recommendations sheet: per-category hashtag, sound and creator leads derived from the collected sample.",
    ]),
    ("Metric definitions", [
        "Views — TikTok-reported play count (playCount).",
        "Likes, Comments, Shares, Saves — TikTok-reported counters (diggCount, commentCount, shareCount, collectCount).",
        "Reposts — not exposed by TikTok's API.",
        "Total engagement — likes + comments + shares + saves.",
        "ER % — total engagement / views × 100.",
        "Save %, Share % — saves or shares / views × 100.",
        "Reach x — views per follower.",
        "Engagement rate (Creator posts) — the same formula computed per post.",
        "Median views — middle value across the sampled posts of a group.",
        "post_count_sampled — number of recent posts sampled per creator (Creators sheet).",
        "posts_per_week — -1.0 means the sampling window was too short to estimate cadence.",
    ]),
    ("Limitations", [
        "All engagement stats are TikTok-reported at collection time; they are not independently verified except where the Verification sheet says so.",
        "The explore feed is video-only, so the Content sheet contains no photo/carousel posts; those come from the creator profile collection (Creator posts sheet).",
        "True repost counts are not exposed by TikTok's API, so the Reposts column is always empty.",
        "This is a sample, not a census: only the top posts per category and a recent sample per creator are included; totals do not represent all of TikTok.",
        "Creator posts and Verification are optional: when their input files are absent, those sheets contain a note instead of data.",
    ]),
]


def _num(value, default=0):
    """Coerce a possibly missing or stringy counter to a number."""
    if value is None:
        return default
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        if isinstance(value, float) and math.isnan(value):
            return default
        return value
    try:
        return float(value) if "." in str(value) else int(value)
    except (TypeError, ValueError):
        return default

def _text(value, default=""):
    return value if isinstance(value, str) else (default if value is None else str(value))

def _opt_num(value):
    """Numeric cell for a counter TikTok may not expose: blank when absent."""
    return "" if value is None else _num(value)

def _rate(numerator, denominator):
    """Percentage rate as discovery.py computes it: round(n/d*100, 2)."""
    denominator = _num(denominator)
    if denominator <= 0:
        return 0.0
    return round(_num(numerator) / denominator * 100, 2)

def _engagement(item: dict, views):
    return _num(
        item.get("engagement_rate"),
        _rate(
            _num(item.get("like_count"))
            + _num(item.get("comment_count"))
            + _num(item.get("share_count"))
            + _num(item.get("save_count")),
            views,
        ),
    )

def _reach(item: dict):
    """Reach multiple (views per follower), matching discovery.py's reach_ratio."""
    followers = _num(item.get("author_followers"))
    if followers <= 0:
        return 0.0
    return _num(item.get("reach_ratio"), round(_num(item.get("play_count")) / followers, 2))

def _style_header(ws, row, ncols):
    for col in range(1, ncols + 1):
        cell = ws.cell(row=row, column=col)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(vertical="center")

def _widths(ws, widths):
    for idx, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(idx)].width = width

def _write_table(ws, start_row, headers, rows, widths=None, fmts=None, col_offset=0):
    """Write a header row plus data rows starting at col_offset+1; returns the next free row."""
    for col, header in enumerate(headers, start=col_offset + 1):
        ws.cell(row=start_row, column=col, value=header)
    _style_header(ws, start_row, col_offset + len(headers))
    if col_offset:
        for col in range(1, col_offset + 1):
            ws.cell(row=start_row, column=col).fill = PatternFill()
    for r_offset, row in enumerate(rows, start=1):
        for col, value in enumerate(row, start=col_offset + 1):
            cell = ws.cell(row=start_row + r_offset, column=col, value=value)
            if fmts and fmts[col - col_offset - 1]:
                cell.number_format = fmts[col - col_offset - 1]
    if widths:
        _widths(ws, widths)
    return start_row + len(rows) + 2

def _note(ws, row, text, ncols=3):
    ws.cell(row=row, column=1, value=text).font = NOTE_FONT
    return row + 2

def _format_columns(ws, headers, start_row=2):
    """Apply number formats to pass-through columns by header name."""
    for idx, header in enumerate(headers, start=1):
        key = _text(header).strip().lower()
        fmt = COUNT_FMT if key in COUNT_HEADERS else RATE_FMT if key in RATE_HEADERS else None
        if fmt:
            for cell in ws.iter_rows(min_row=start_row, min_col=idx, max_col=idx):
                cell[0].number_format = fmt

def _median(values):
    if not values:
        return 0
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2

def _top_detail(detail, key):
    entries = detail.get(key) if isinstance(detail, dict) else None
    if isinstance(entries, list) and entries:
        first = entries[0]
        if isinstance(first, dict):
            return _text(first.get("value") or first.get("name") or first.get("username"))
        return _text(first)
    if isinstance(entries, dict):
        best = max(entries.items(), key=lambda kv: _num(kv[1]), default=None)
        return _text(best[0]) if best else ""
    return ""

def _top_n(detail, key, n=3):
    """Top-n entry values from a by_category_detail list or dict."""
    entries = detail.get(key) if isinstance(detail, dict) else None
    values: list[str] = []
    if isinstance(entries, list):
        for entry in entries:
            if isinstance(entry, dict):
                values.append(_text(entry.get("value") or entry.get("name") or entry.get("username")))
            else:
                values.append(_text(entry))
    elif isinstance(entries, dict):
        ranked = sorted(entries.items(), key=lambda kv: _num(kv[1]), reverse=True)
        values = [_text(name) for name, _count in ranked]
    return [value for value in values if value][:n]

def _top_counts(values, n=3):
    counts: dict[str, int] = {}
    for value in values:
        if value:
            counts[value] = counts.get(value, 0) + 1
    return [name for name, _count in sorted(counts.items(), key=lambda kv: kv[1], reverse=True)[:n]]

def _video_url(item: dict) -> str:
    url = _text(item.get("video_url"))
    if url:
        return url
    video_id = _text(item.get("video_id"))
    username = _text(item.get("author_username"))
    if video_id:
        return f"https://www.tiktok.com/@{username}/video/{video_id}" if username else f"https://www.tiktok.com/video/{video_id}"
    return ""

def load_input(path: Path) -> dict:
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)

def load_csv(path: Path) -> tuple[list[str], list[dict]] | None:
    """Read a CSV into (fieldnames, rows), or None when the file is absent."""
    if not path.is_file():
        return None
    with path.open(encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        fields = list(reader.fieldnames or [])
        return fields, list(reader)

def sheet_readme(wb: Workbook) -> None:
    ws = wb.active
    ws.title = "Read me"
    row = 1
    for title, lines in README_SECTIONS:
        ws.cell(row=row, column=1, value=title).font = SECTION_FONT
        row += 1
        for line in lines:
            ws.cell(row=row, column=1, value="• " + line)
            row += 1
        row += 1
    ws.column_dimensions["A"].width = 110

def sheet_overview(wb: Workbook, data: dict) -> None:
    ws = wb.create_sheet("Overview")
    items = data.get("items") or []
    summary = data.get("summary") or {}
    detail = summary.get("by_category_detail") or {}
    categories = sorted(detail.keys()) or sorted((summary.get("by_category") or {}).keys())

    views = sum(_num(it.get("play_count")) for it in items)
    creators = {_text(it.get("author_username")) for it in items if it.get("author_username")}

    row = 1
    meta = [
        ("Collected at", _text(data.get("collected_at"))),
        ("Total items", _num(summary.get("total_items"), len(items)) or len(items)),
        ("Categories", len(categories)),
        ("Total views", views),
        ("Total creators", len(creators)),
    ]
    for label, value in meta:
        ws.cell(row=row, column=1, value=label).font = Font(bold=True)
        cell = ws.cell(row=row, column=2, value=value)
        if isinstance(value, int):
            cell.number_format = COUNT_FMT
        row += 1
    row += 1

    cat_rows = []
    for category in categories:
        cd = detail.get(category)
        if not isinstance(cd, dict):
            cd = {}
        cat_items = [it for it in items if it.get("category") == category]
        cat_views = _num(cd.get("total_views")) or sum(
            _num(it.get("play_count")) for it in cat_items
        )
        median = cd.get("median_views")
        median = _num(median) if median is not None else _median(
            [_num(it.get("play_count")) for it in cat_items]
        )
        top_tag = _top_detail(cd, "top_hashtags")
        top_sound = _top_detail(cd, "top_sounds")
        top_creator = _top_detail(cd, "top_creators")
        if not top_tag:
            top_tag = next(iter(_top_counts(
                (tag for it in cat_items for tag in (it.get("hashtags") or []))
            )), "")
        if not top_sound:
            top_sound = next(iter(_top_counts(
                (_text(it.get("music_title")) for it in cat_items)
            )), "")
        if not top_creator:
            top_creator = next(iter(_top_counts(
                (_text(it.get("author_username")) for it in cat_items)
            )), "")
        cat_count = _num(cd.get("items"), len(cat_items)) or len(cat_items)
        cat_rows.append([
            category,
            cat_count,
            median,
            cat_views,
            top_tag,
            top_sound,
            top_creator,
        ])
    row = _write_table(
        ws, row,
        ["Category", "Items", "Median views", "Total views", "Top hashtag", "Top sound", "Top creator"],
        cat_rows,
        widths=[18, 8, 14, 14, 24, 28, 20],
        fmts=[None, COUNT_FMT, COUNT_FMT, COUNT_FMT, None, None, None],
    )

    hashtags = summary.get("top_hashtags") or []
    sounds = summary.get("top_sounds") or []
    tag_rows = [[e.get("value", ""), _num(e.get("count"))] for e in hashtags[:10] if isinstance(e, dict)]
    sound_rows = [[e.get("value", ""), _num(e.get("count"))] for e in sounds[:10] if isinstance(e, dict)]
    _write_table(ws, row, ["Hashtag", "Count"], tag_rows, fmts=[None, COUNT_FMT])
    _write_table(ws, row, ["Sound", "Count"], sound_rows, fmts=[None, COUNT_FMT], col_offset=2)
    _widths(ws, [18, 8, 14, 14, 24, 28, 20, 28, 10])

def sheet_content(wb: Workbook, items: list[dict]) -> None:
    ws = wb.create_sheet("Content")
    ws.append([header for header, _width, _fmt in CONTENT_COLUMNS])
    ordered = sorted(items, key=lambda it: _num(it.get("play_count")), reverse=True)
    for rank, item in enumerate(ordered, start=1):
        views = _num(item.get("play_count"))
        row = [
            rank,
            _text(item.get("category")),
            _text(item.get("post_type")) or "video",
            _opt_num(item.get("image_count")),
            _text(item.get("author_nickname")) or _text(item.get("author_username")),
            _num(item.get("author_followers")),
            views,
            _num(item.get("like_count")),
            _num(item.get("comment_count")),
            _num(item.get("share_count")),
            _num(item.get("save_count")),
            _opt_num(item.get("repost_count")),
            _num(item.get("total_engagement"),
                 _num(item.get("like_count")) + _num(item.get("comment_count"))
                 + _num(item.get("share_count")) + _num(item.get("save_count"))),
            _engagement(item, views),
            _num(item.get("save_rate"), _rate(_num(item.get("save_count")), views)),
            _num(item.get("share_rate"), _rate(_num(item.get("share_count")), views)),
            _reach(item),
            _num(item.get("duration")),
            _text(item.get("language")),
            " ".join(f"#{tag}" for tag in (item.get("hashtags") or [])),
            _text(item.get("music_title")),
            _text(item.get("description")),
            _video_url(item),
        ]
        ws.append(row)
        url_cell = ws.cell(row=ws.max_row, column=len(CONTENT_COLUMNS))
        url = _video_url(item)
        if url:
            url_cell.hyperlink = url
            url_cell.font = HYPERLINK_FONT

    for col, (_header, width, fmt) in enumerate(CONTENT_COLUMNS, start=1):
        ws.column_dimensions[get_column_letter(col)].width = width
        if fmt:
            for cell in ws.iter_rows(min_row=2, min_col=col, max_col=col):
                cell[0].number_format = fmt
    _style_header(ws, 1, len(CONTENT_COLUMNS))
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(CONTENT_COLUMNS))}{max(ws.max_row, 1)}"

def sheet_categories(wb: Workbook, data: dict) -> None:
    ws = wb.create_sheet("Categories")
    items = data.get("items") or []
    by_category: dict[str, list[dict]] = {}
    for item in items:
        by_category.setdefault(_text(item.get("category")), []).append(item)

    headers = ["Category", "Rank", "Author", "Views", "ER %", "Description", "URL"]
    ws.append(headers)
    _style_header(ws, 1, len(headers))
    for category in sorted(by_category):
        top = sorted(by_category[category], key=lambda it: _num(it.get("play_count")), reverse=True)[:10]
        for rank, item in enumerate(top, start=1):
            views = _num(item.get("play_count"))
            ws.append([
                category,
                rank,
                _text(item.get("author_nickname")) or _text(item.get("author_username")),
                views,
                _engagement(item, views),
                _text(item.get("description")),
                _video_url(item),
            ])
            url_cell = ws.cell(row=ws.max_row, column=7)
            url = _video_url(item)
            if url:
                url_cell.hyperlink = url
                url_cell.font = HYPERLINK_FONT
    _widths(ws, [18, 6, 24, 12, 8, 60, 45])
    for col, fmt in ((4, COUNT_FMT), (5, RATE_FMT)):
        for cell in ws.iter_rows(min_row=2, min_col=col, max_col=col):
            cell[0].number_format = fmt
    ws.freeze_panes = "A2"

def sheet_creators_posts(wb: Workbook, posts: tuple[list[str], list[dict]] | None, posts_path: Path) -> None:
    ws = wb.create_sheet("Creator posts")
    if posts is None:
        ws.cell(row=1, column=1, value=f"Creator posts file not found: {posts_path} (photo/carousel posts unavailable)").font = NOTE_FONT
        ws.column_dimensions["A"].width = 60
        return
    fields, rows = posts
    ws.append(fields)
    _style_header(ws, 1, len(fields))
    url_col = fields.index("post_url") + 1 if "post_url" in fields else None
    for record in rows:
        ws.append([record.get(field, "") for field in fields])
        if url_col:
            url = _text(record.get("post_url"))
            if url:
                cell = ws.cell(row=ws.max_row, column=url_col)
                cell.hyperlink = url
                cell.font = HYPERLINK_FONT
    _format_columns(ws, fields)
    _widths(ws, [CSV_WIDTHS.get(field, 14) for field in fields])
    ws.freeze_panes = "A2"

def sheet_creators(wb: Workbook, creators_path: Path) -> None:
    ws = wb.create_sheet("Creators")
    if not creators_path.is_file():
        ws.cell(row=1, column=1, value=f"Creators file not found: {creators_path}").font = NOTE_FONT
        ws.column_dimensions["A"].width = 60
        return
    with creators_path.open(encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        fields = list(reader.fieldnames or [])
        rows = list(reader)
    headers = fields + ["Profile URL"]
    ws.append(headers)
    _style_header(ws, 1, len(headers))
    for record in rows:
        username = _text(record.get("username"))
        profile_url = f"https://www.tiktok.com/@{username}" if username else ""
        ws.append([record.get(field, "") for field in fields] + [profile_url])
        cell = ws.cell(row=ws.max_row, column=len(headers))
        if profile_url:
            cell.hyperlink = profile_url
        cell.font = HYPERLINK_FONT
    _format_columns(ws, headers)
    _widths(ws, [CSV_WIDTHS.get(field, max(12, min(len(field) + 4, 40))) for field in headers])
    ws.freeze_panes = "A2"

def sheet_changes(wb: Workbook, diff_path: Path) -> None:
    ws = wb.create_sheet("Changes")
    if not diff_path.is_file():
        ws.cell(row=1, column=1, value=f"Diff file not found: {diff_path}").font = NOTE_FONT
        ws.column_dimensions["A"].width = 60
        return
    with diff_path.open(encoding="utf-8") as fh:
        diff = json.load(fh)
    sections = [
        ("New", diff.get("new")),
        ("Dropped", diff.get("dropped")),
        ("Gainers", diff.get("gainers")),
    ]
    row = 1
    for title, entries in sections:
        ws.cell(row=row, column=1, value=title).font = SECTION_FONT
        row += 1
        if not entries:
            row = _note(ws, row, "No entries.")
            continue
        if isinstance(entries, dict):
            entries = [dict(value=value, **{"key": key}) if not isinstance(value, dict) else {"key": key, **value}
                       for key, value in entries.items()]
        headers = sorted({key for entry in entries if isinstance(entry, dict) for key in entry})
        rows = [[entry.get(header, "") for header in headers] for entry in entries if isinstance(entry, dict)]
        row = _write_table(ws, row, headers, rows)
    _widths(ws, [24] * 8)

def sheet_verification(wb: Workbook, verification_path: Path) -> None:
    ws = wb.create_sheet("Verification")
    if not verification_path.is_file():
        ws.cell(row=1, column=1, value=f"Verification file not found: {verification_path} (run verify.py to add it)").font = NOTE_FONT
        ws.column_dimensions["A"].width = 60
        return
    with verification_path.open(encoding="utf-8") as fh:
        verification = json.load(fh)
    summary = verification.get("summary") or {}
    summary_keys = ["checked", "matched", "mismatched", "failed", "unsupported"]
    row = _write_table(
        ws, 1,
        [key.capitalize() for key in summary_keys],
        [[_num(summary.get(key)) for key in summary_keys]],
        fmts=[COUNT_FMT] * len(summary_keys),
    )
    item_rows = [
        [
            _text(entry.get("video_id")),
            _text(entry.get("author")),
            _text(entry.get("category")),
            _num(entry.get("views_api")),
            _num(entry.get("views_check")),
            _num(entry.get("views_delta_pct")),
            _num(entry.get("likes_api")),
            _num(entry.get("likes_check")),
            _num(entry.get("likes_delta_pct")),
            _text(entry.get("status")),
            _text(entry.get("error")),
        ]
        for entry in verification.get("items") or []
        if isinstance(entry, dict)
    ]
    end = _write_table(
        ws, row,
        ["Video ID", "Author", "Category", "Views API", "Views check", "Views Δ%",
         "Likes API", "Likes check", "Likes Δ%", "Status", "Error"],
        item_rows,
        widths=[20, 20, 14, 12, 12, 10, 12, 12, 10, 12, 40],
        fmts=[None, None, None, COUNT_FMT, COUNT_FMT, RATE_FMT, COUNT_FMT, COUNT_FMT, RATE_FMT, None, None],
    )
    _note(ws, end, "Statuses: matched = API stats reproduced within tolerance; mismatched = differed; failed = check could not run; unsupported = metric not verifiable.")
    ws.freeze_panes = "A4"

def _username_categories(items: list[dict]) -> dict[str, str]:
    """Majority category per author username, from the discovery items."""
    counts: dict[str, dict[str, int]] = {}
    for item in items:
        username = _text(item.get("author_username"))
        category = _text(item.get("category"))
        if username and category:
            per_category = counts.setdefault(username, {})
            per_category[category] = per_category.get(category, 0) + 1
    return {username: max(per_category, key=per_category.get) for username, per_category in counts.items()}

def _best_post_types(post_rows: list[dict], username_category: dict[str, str]) -> dict[str, str]:
    """Best post type per category by median views in the creator-posts sample."""
    grouped: dict[str, dict[str, list[float]]] = {}
    for row in post_rows:
        category = username_category.get(_text(row.get("username")), "")
        if not category:
            continue
        post_type = _text(row.get("post_type")) or "video"
        views = _num(row.get("views"))
        if views <= 0:
            continue
        grouped.setdefault(category, {}).setdefault(post_type, []).append(views)
    best: dict[str, str] = {}
    for category, by_type in grouped.items():
        medians = {post_type: _median(views) for post_type, views in by_type.items()}
        if medians:
            best[category] = max(medians, key=medians.get)
    return best

def sheet_recommendations(wb: Workbook, data: dict, post_rows: list[dict] | None) -> None:
    ws = wb.create_sheet("Recommendations")
    items = data.get("items") or []
    detail = (data.get("summary") or {}).get("by_category_detail") or {}
    categories = sorted(detail.keys()) or sorted({it.get("category") for it in items if it.get("category")})
    username_category = _username_categories(items)
    best_types = _best_post_types(post_rows or [], username_category)

    headers = ["Category", "Top 3 hashtags", "Top 3 sounds", "Top 3 creators", "Best post type", "Median views"]
    ws.append(headers)
    _style_header(ws, 1, len(headers))
    for category in categories:
        cd = detail.get(category) if isinstance(detail.get(category), dict) else {}
        cat_items = [it for it in items if it.get("category") == category]
        median = cd.get("median_views")
        median = _num(median) if median is not None else _median(
            [_num(it.get("play_count")) for it in cat_items]
        )
        tags = ", ".join(_top_n(cd, "top_hashtags")) or ", ".join(_top_counts(
            tag for it in cat_items for tag in (it.get("hashtags") or [])
        ))
        sounds = ", ".join(_top_n(cd, "top_sounds")) or ", ".join(_top_counts(
            _text(it.get("music_title")) for it in cat_items
        ))
        creators = ", ".join(_top_n(cd, "top_creators")) or ", ".join(_top_counts(
            _text(it.get("author_username")) for it in cat_items
        ))
        ws.append([category, tags, sounds, creators, best_types.get(category, "video"), median])
    for cell in ws.iter_rows(min_row=2, min_col=6, max_col=6):
        cell[0].number_format = COUNT_FMT
    row = _note(
        ws, max(ws.max_row, 1) + 2,
        "Best post type is the post type with the highest median views in the Creator posts sample; 'video' means creator-posts data was unavailable (the explore feed is video-only).",
    )
    _note(ws, row, "Recommendations are derived from the collected sample only, not all of TikTok.")
    _widths(ws, [18, 44, 40, 34, 14, 14])
    ws.freeze_panes = "A2"

def build_report(
    input_path: Path,
    creators_path: Path,
    diff_path: Path,
    posts_path: Path,
    verification_path: Path,
    out_path: Path,
) -> list[str]:
    data = load_input(input_path)
    items = data.get("items") or []
    posts = load_csv(posts_path)

    wb = Workbook()
    sheet_readme(wb)
    sheet_overview(wb, data)
    sheet_content(wb, items)
    sheet_categories(wb, data)
    sheet_creators_posts(wb, posts, posts_path)
    sheet_creators(wb, creators_path)
    sheet_changes(wb, diff_path)
    sheet_verification(wb, verification_path)
    sheet_recommendations(wb, data, posts[1] if posts else None)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out_path)
    return [ws.title for ws in wb.worksheets]

def main() -> None:
    parser = argparse.ArgumentParser(description="Export a marketing XLSX report from discovery output.")
    parser.add_argument("--input", default="data/trending.json", help="Discovery JSON path")
    parser.add_argument("--creators", default="data/creators.csv", help="Creators CSV path (optional)")
    parser.add_argument("--diff", default="data/history/latest_diff.json", help="Latest diff JSON path (optional)")
    parser.add_argument("--posts", default="data/creators_posts.csv", help="Creator posts CSV path (optional)")
    parser.add_argument("--verification", default="data/verification.json", help="Verification JSON path (optional)")
    parser.add_argument("--out", default="data/reports/marketing_report.xlsx", help="Output XLSX path")
    args = parser.parse_args()

    sheets = build_report(
        Path(args.input), Path(args.creators), Path(args.diff),
        Path(args.posts), Path(args.verification), Path(args.out),
    )
    print(f"Report written to {args.out}")
    print(f"Sheets: {', '.join(sheets)}")

if __name__ == "__main__":
    main()
