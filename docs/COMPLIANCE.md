# Compliance Notes

This toolkit scrapes TikTok's web endpoints directly. Read this before
sharing anything it produces.

## Unofficial API / Terms of Service risk

- The collectors use undocumented, unofficial TikTok endpoints
  (`/api/explore/item_list/`, `/api/creator/item_list/`) and yt-dlp. This is
  against TikTok's Terms of Service, which prohibit automated collection
  without permission.
- The TikTok Research API is not available to commercial users, so there is
  no sanctioned alternative in this price bracket. That is a risk decision,
  not a technical one: endpoints can change, throttle, or get access
  blocked at any time, and usage carries ToS exposure for the operator.
- Keep request rates low (`TT_DELAY` >= 2.5s is enforced), and treat any
  CAPTCHA as terminal — never retry around it.

## PII minimization

- Only public, business-relevant fields are kept: public post counters
  (views/likes/comments/shares/saves), public author handle, display name,
  and follower count. No private profiles, no contact details, no exact
  location, no follower lists.
- Captions/descriptions are truncated to 200 characters; only the top 8
  hashtags are stored per creator.
- Do not add fields that expand the PII footprint without a documented need.

## `data/` retention

- Everything under `data/` — raw JSON, CSVs, history snapshots, XLSX
  reports — contains scraped personal data and is git-ignored. **Never
  commit it, never attach it to tickets, never paste it into shared docs.**
- Delete raw scrapes and derived files when the analysis or campaign that
  needed them ends; keep only the final deliverable the team actually uses.
- Postgres holds the same personal data: apply the same retention window,
  and drop rows/snapshots past it.

## Access control

- The API must run behind `API_KEY` (bearer auth) whenever it is reachable
  beyond localhost. Leave auth off only for local development.
- Set `CORS_ORIGINS` to only the frontends that need read access.
- Database credentials live in `.env` (git-ignored); never bake a DSN into a
  script, a report, or a Slack message.
- Restrict managed-Postgres access to the team; the local dev cluster is
  bound to `127.0.0.1` for the same reason.

## No redistribution

- Aggregated, internal analysis only. Do not republish raw scraped data,
  resell it, or feed it to third parties/datasets.
- Deliverables (`data/reports/marketing_report.xlsx`, API responses) are for
  internal decision-making; if anything leaves the company, it must be
  aggregated and approved first.

## Hard limits (do not work around them)

- **Reposts are unavailable.** The creator API does not expose a true repost
  count — only `shareCount` (shares). `repost_count`/`reposts` columns stay
  NULL; never fill them with share counts or estimates.
- **TikTok only.** Instagram and YouTube collectors are not implemented and
  need their own tooling and access.
- **Keyword/tag search is dead.** `tiktok.com/search`, `/api/search/*`,
  hashtag feeds via yt-dlp, and third-party wrappers all fail (CAPTCHA or
  empty payloads, verified 2026-12-08). Only the explore feed and the
  creator API work; see `AGENTS.md` for the full dead-endpoint list.

## Legal review

Any external use of this data — client deliverables, published research,
product features built on it — requires a legal/compliance review of TikTok's
current ToS and applicable data-protection law first. This document is not
that review.
