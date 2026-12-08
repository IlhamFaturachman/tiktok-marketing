#!/usr/bin/env bash
# Bootstrap the TikTok marketing database schema.
# This script applies db/schema.sql; it does NOT create the database itself.
# If the database does not exist yet, create it first, e.g.:
#   createdb "postgresql://postgres@127.0.0.1:5432/tiktok_marketing"
# or: createdb -h 127.0.0.1 -p 5432 -U postgres tiktok_marketing

set -euo pipefail

cd "$(dirname "$0")/.."

# Load .env if present (for DATABASE_URL); do not override existing env.
if [[ -f .env ]]; then
    set -a
    # shellcheck disable=SC1091
    source .env
    set +a
fi

DATABASE_URL="${DATABASE_URL:-postgresql://postgres@127.0.0.1:5432/tiktok_marketing}"

psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/schema.sql
echo "Schema applied: $DATABASE_URL"
