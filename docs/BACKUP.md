# Database backups

`scripts/backup_db.sh` dumps the TikTok marketing database with `pg_dump`
(custom format) into `data/backups/`, validates the archive, writes a
SHA-256 checksum, and prunes old backups by age.

**Warning:** a dump contains every scraped creator record — usernames,
avatars URLs, engagement metrics tied to real accounts — i.e. personal
data. `data/` is gitignored, but that only keeps dumps out of git. Store
backups offsite in encrypted storage (e.g. `gpg`/`age` before upload, or a
bucket with server-side encryption and restricted access) and never commit,
share, or publish them.

## Backup

```bash
scripts/backup_db.sh
```

The script:

1. Sources `.env` when present. Values already exported in the environment
   (e.g. systemd `Environment=` or a shell export) take precedence over
   `.env`; the script re-asserts the original environment after sourcing.
2. Requires `DATABASE_URL` to be set.
3. Dumps to a hidden `.tmp` file with `--format=custom --no-owner --no-acl`,
   then validates it with `pg_restore --list` before renaming it into place,
   so a failed dump never looks like a good backup.
4. Writes `<name>.dump.sha256` next to the dump.
5. Deletes `*.dump` and `*.dump.sha256` older than the retention window.
6. Prints the backup path, size, and checksum. Any failure exits nonzero.

The dump file name is derived from the database name in `DATABASE_URL` plus
a UTC timestamp, e.g. `tiktok_marketing_20260101T030000Z.dump`.

### Environment overrides

| Variable                 | Default        | Meaning                                   |
|--------------------------|----------------|-------------------------------------------|
| `DATABASE_URL`           | —              | Required; connection string to dump        |
| `PG_DUMP`                | `pg_dump`      | `pg_dump` binary to use                    |
| `PG_RESTORE`             | `pg_restore`   | `pg_restore` binary used for validation    |
| `BACKUP_DIR`             | `data/backups` | Output directory (relative to repo root)   |
| `BACKUP_RETENTION_DAYS`  | `14`           | Delete local dumps older than this         |

## Schedule it

### cron (daily at 03:00)

```cron
0 3 * * * cd /path/to/tiktok-marketing && mkdir -p data/logs && ./scripts/backup_db.sh >> data/logs/backup.log 2>&1
```

### systemd timer

`/etc/systemd/system/tiktok-backup.service`:

```ini
[Unit]
Description=TikTok marketing database backup

[Service]
Type=oneshot
WorkingDirectory=/path/to/tiktok-marketing
ExecStart=/path/to/tiktok-marketing/scripts/backup_db.sh
```

`/etc/systemd/system/tiktok-backup.timer`:

```ini
[Unit]
Description=Run tiktok-marketing backup daily

[Timer]
OnCalendar=*-*-* 03:00:00
Persistent=true

[Install]
WantedBy=timers.target
```

```bash
sudo systemctl daemon-reload && sudo systemctl enable --now tiktok-backup.timer
```

## Verify a checksum

```bash
cd data/backups
shasum -a 256 -c tiktok_marketing_20260101T030000Z.dump.sha256
# or on GNU systems: sha256sum -c ...
```

`sha256sum` and BSD `shasum -a 256` write the same `hash  filename` format,
so either tool verifies either checksum file.

## Restore (into a throwaway database)

Always restore into a scratch database first — never restore over the live
database to "fix" it without checking what you get:

```bash
DB_URL="postgresql://postgres@127.0.0.1:5433/tiktok_restore_check"

# createdb does not accept a postgresql:// URI as its dbname argument.
createdb -h 127.0.0.1 -p 5433 -U postgres tiktok_restore_check
pg_restore --no-owner --no-acl --dbname="$DB_URL" \
    data/backups/tiktok_marketing_20260101T030000Z.dump

# Sanity-check row counts against expectations.
psql "$DB_URL" -v ON_ERROR_STOP=1 -c "
SELECT 'creators' AS table_name, count(*) FROM creators
UNION ALL
SELECT 'creator_posts', count(*) FROM creator_posts
UNION ALL
SELECT 'trending_items', count(*) FROM trending_items;"

# Done inspecting? Drop the scratch database.
dropdb -h 127.0.0.1 -p 5433 -U postgres tiktok_restore_check
```

Adjust the table list in the count query to whatever matters for the
restore (see `docs/DATA_CONTRACT.md` for the tables). If counts look right,
the same `pg_restore` command against a fresh empty production database is
the real restore.

## Retention

`BACKUP_RETENTION_DAYS=14` keeps roughly two weeks of daily local backups;
older `*.dump` / `*.dump.sha256` files in `BACKUP_DIR` are deleted on each
run. Set it higher (e.g. `30`) in cron/systemd environments if you want a
larger local window, and rely on offsite copies for anything you cannot
afford to lose — local pruning plus disk failure can still destroy every
local copy at once.
