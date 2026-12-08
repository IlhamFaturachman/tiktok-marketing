#!/usr/bin/env bash
# Backup the TikTok marketing database with pg_dump (custom format) and
# enforce local retention. Never run against a database you cannot dump read-only.
#
# Usage: scripts/backup_db.sh
# Environment overrides:
#   DATABASE_URL            required; connection string to dump
#   PG_DUMP / PG_RESTORE    binaries to use (default: pg_dump / pg_restore)
#   BACKUP_DIR              output directory relative to repo root (default: data/backups)
#   BACKUP_RETENTION_DAYS   delete local *.dump older than this (default: 14)

set -euo pipefail

cd "$(dirname "$0")/.."

# Load .env if present. An already-exported variable always wins over a .env
# value: after sourcing, re-assert every variable the environment had
# exported before (e.g. a systemd Environment=DATABASE_URL=... must never be
# silently replaced by .env and point the backup at the wrong database).
if [[ -f .env ]]; then
    prev_exports="$(export -p)"
    set -a
    # shellcheck disable=SC1091
    source .env
    set +a
    source <(printf '%s\n' "$prev_exports")
    unset prev_exports
fi

if [[ -z "${DATABASE_URL:-}" ]]; then
    echo "backup_db.sh: DATABASE_URL is not set (export it or put it in .env)" >&2
    exit 1
fi

PG_DUMP="${PG_DUMP:-pg_dump}"
PG_RESTORE="${PG_RESTORE:-pg_restore}"
BACKUP_DIR="${BACKUP_DIR:-data/backups}"
RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-14}"

if [[ ! "$RETENTION_DAYS" =~ ^[0-9]+$ ]]; then
    echo "backup_db.sh: BACKUP_RETENTION_DAYS must be a non-negative integer (got: $RETENTION_DAYS)" >&2
    exit 1
fi

# Derive a filesystem-safe database name from the URL path component.
db_name="${DATABASE_URL%%\?*}"  # strip query string
db_name="${db_name%%#*}"        # strip fragment
db_name="${db_name%/}"          # strip trailing slash
db_name="${db_name##*/}"        # everything after the last '/'
db_name="$(printf '%s' "$db_name" | tr -c 'A-Za-z0-9._-' '_')"
if [[ -z "$db_name" ]]; then
    echo "backup_db.sh: could not derive a database name from DATABASE_URL" >&2
    exit 1
fi

mkdir -p "$BACKUP_DIR"

stamp="$(date -u +%Y%m%dT%H%M%SZ)"
final_path="${BACKUP_DIR}/${db_name}_${stamp}.dump"
tmp_path="${BACKUP_DIR}/.${db_name}_${stamp}.dump.tmp"

cleanup() {
    rm -f -- "$tmp_path"
}
trap cleanup EXIT

echo "Dumping to $tmp_path ..."
"$PG_DUMP" --format=custom --no-owner --no-acl --file="$tmp_path" "$DATABASE_URL"

# A dump that is missing or empty is a failure, not a success to clean up later.
if [[ ! -s "$tmp_path" ]]; then
    echo "backup_db.sh: dump file is missing or empty: $tmp_path" >&2
    exit 1
fi

# Validate the archive before publishing it under its final name.
if ! "$PG_RESTORE" --list "$tmp_path" >/dev/null; then
    echo "backup_db.sh: pg_restore --list rejected the dump: $tmp_path" >&2
    exit 1
fi

mv -- "$tmp_path" "$final_path"

# Write the checksum alongside the dump.
checksum="$( (command -v sha256sum >/dev/null 2>&1 && sha256sum -- "$final_path") \
    || (command -v shasum >/dev/null 2>&1 && shasum -a 256 -- "$final_path") \
    || { echo "backup_db.sh: neither sha256sum nor shasum is available" >&2; exit 1; } )"
# Normalize to the plain "hash  filename" form using the bare file name, so
# `cd data/backups && sha256sum -c <file>.sha256` verifies directly.
printf '%s  %s\n' "${checksum%% *}" "$(basename -- "$final_path")" > "${final_path}.sha256"
checksum="${checksum%% *}"

# Retention: only our own dump artifacts, never anything else in BACKUP_DIR.
find "$BACKUP_DIR" -maxdepth 1 -type f -name '*.dump' -mtime "+$RETENTION_DAYS" -delete
find "$BACKUP_DIR" -maxdepth 1 -type f -name '*.dump.sha256' -mtime "+$RETENTION_DAYS" -delete

size="$(ls -lh -- "$final_path" | awk '{ print $5 }')"
echo "Backup complete:"
echo "  path:     $final_path"
echo "  size:     $size"
echo "  sha256:   $checksum"
