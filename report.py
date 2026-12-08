"""Build the marketing XLSX report from discovery output.

Usage:
    python report.py [--input data/trending.json] [--creators data/creators.csv]
                     [--diff data/history/latest_diff.json] [--out data/marketing_report.xlsx]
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

COUNT_FMT = "#,##0"
RATE_FMT = "0.00"

VIDEO_COLUMNS = [
    ("Rank", 6, COUNT_FMT),
    ("Category", 16, None),
    ("Author", 20, None),
    ("Followers", 12, COUNT_FMT),
    ("Views", 12, COUNT_FMT),
    ("Likes", 12, COUNT_FMT),
    ("Comments", 11, COUNT_FMT),
    ("Shares", 10, COUNT_FMT),
    ("Saves", 10, COUNT_FMT),
    ("ER %", 8, RATE_FMT),
    ("Save %", 8, RATE_FMT),
    ("Share %", 9, RATE_FMT),
    ("Reach x", 9, RATE_FMT),
    ("Duration s", 11, COUNT_FMT),
    ("Language", 10, None),
    ("Hashtags", 40, None),
    ("Sound", 30, None),
    ("Description", 60, None),
    ("Video URL", 45, None),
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


def sheet_overview(wb: Workbook, data: dict) -> list[str]:
    ws = wb.active
    ws.title = "Overview"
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
            tag_counts: dict[str, int] = {}
            for it in cat_items:
                for tag in it.get("hashtags") or []:
                    if tag:
                        tag_counts[tag] = tag_counts.get(tag, 0) + 1
            if tag_counts:
                top_tag = max(tag_counts, key=tag_counts.get)
        if not top_sound:
            sound_counts: dict[str, int] = {}
            for it in cat_items:
                sound = _text(it.get("music_title"))
                if sound:
                    sound_counts[sound] = sound_counts.get(sound, 0) + 1
            if sound_counts:
                top_sound = max(sound_counts, key=sound_counts.get)
        if not top_creator:
            creator_counts: dict[str, int] = {}
            for it in cat_items:
                creator = _text(it.get("author_username"))
                if creator:
                    creator_counts[creator] = creator_counts.get(creator, 0) + 1
            if creator_counts:
                top_creator = max(creator_counts, key=creator_counts.get)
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
    return ["Overview"]


def sheet_videos(wb: Workbook, items: list[dict]) -> None:
    ws = wb.create_sheet("Videos")
    ws.append([header for header, _width, _fmt in VIDEO_COLUMNS])
    ordered = sorted(items, key=lambda it: _num(it.get("play_count")), reverse=True)
    for rank, item in enumerate(ordered, start=1):
        views = _num(item.get("play_count"))
        row = [
            rank,
            _text(item.get("category")),
            _text(item.get("author_nickname")) or _text(item.get("author_username")),
            _num(item.get("author_followers")),
            views,
            _num(item.get("like_count")),
            _num(item.get("comment_count")),
            _num(item.get("share_count")),
            _num(item.get("save_count")),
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
        url_cell = ws.cell(row=ws.max_row, column=len(VIDEO_COLUMNS))
        url = _video_url(item)
        if url:
            url_cell.hyperlink = url
            url_cell.font = HYPERLINK_FONT

    for col, (_header, width, fmt) in enumerate(VIDEO_COLUMNS, start=1):
        ws.column_dimensions[get_column_letter(col)].width = width
        if fmt:
            for cell in ws.iter_rows(min_row=2, min_col=col, max_col=col):
                cell[0].number_format = fmt
    _style_header(ws, 1, len(VIDEO_COLUMNS))
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(VIDEO_COLUMNS))}{max(ws.max_row, 1)}"


def sheet_categories(wb: Workbook, data: dict) -> None:
    ws = wb.create_sheet("Categories")
    items = data.get("items") or []
    by_category: dict[str, list[dict]] = {}
    for item in items:
        by_category.setdefault(_text(item.get("category")), []).append(item)

    headers = ["Category", "Rank", "Author", "Views", "ER %", "Description", "Video URL"]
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


def sheet_creators(wb: Workbook, creators_path: Path) -> None:
    ws = wb.create_sheet("Creators")
    if not creators_path.is_file():
        ws.cell(row=1, column=1, value=f"Creators file not found: {creators_path}").font = NOTE_FONT
        ws.column_dimensions["A"].width = 60
        return
    with creators_path.open(encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        fields = reader.fieldnames or []
        rows = list(reader)
    headers = list(fields) + ["Profile URL"]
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
    _widths(ws, [max(12, min(len(field) + 4, 40)) for field in fields] + [45])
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
        ("New", diff.get("new") or []),
        ("Gainers", diff.get("gainers") or []),
        ("Dropped", diff.get("dropped") or []),
    ]
    row = 1
    for title, entries in sections:
        ws.cell(row=row, column=1, value=title).font = Font(bold=True)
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


def build_report(input_path: Path, creators_path: Path, diff_path: Path, out_path: Path) -> list[str]:
    data = load_input(input_path)
    items = data.get("items") or []

    wb = Workbook()
    sheets = sheet_overview(wb, data)
    sheet_videos(wb, items)
    sheet_categories(wb, data)
    sheet_creators(wb, creators_path)
    sheet_changes(wb, diff_path)
    sheets += [ws.title for ws in wb.worksheets[1:]]

    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out_path)
    return sheets


def main() -> None:
    parser = argparse.ArgumentParser(description="Export a marketing XLSX report from discovery output.")
    parser.add_argument("--input", default="data/trending.json", help="Discovery JSON path")
    parser.add_argument("--creators", default="data/creators.csv", help="Creators CSV path (optional)")
    parser.add_argument("--diff", default="data/history/latest_diff.json", help="Latest diff JSON path (optional)")
    parser.add_argument("--out", default="data/marketing_report.xlsx", help="Output XLSX path")
    args = parser.parse_args()

    sheets = build_report(Path(args.input), Path(args.creators), Path(args.diff), Path(args.out))
    print(f"Report written to {args.out}")
    print(f"Sheets: {', '.join(sheets)}")


if __name__ == "__main__":
    main()
