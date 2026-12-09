# Scheduling the daily pipeline

`scripts/run_daily.sh` runs the whole pipeline: discovery -> creator profiles
(manual `data/creators.txt` seed expanded daily with the top 20 trending-video
authors via `--include-trending data/trending.json --max-discovered 20`, up to
100 posts per creator with a 150-post hard ceiling) -> verification ->
history snapshot -> XLSX report -> Postgres load. Pick
**one** scheduler below and install only that one — never enable launchd,
systemd, and cron together, or two collections can run at the same time and
corrupt `data/` outputs.

Two facts apply to every scheduler:

- **Timezone:** the schedule below fires at 06:00 **Asia/Jakarta**. On macOS
  the job runs in the system timezone, so set the machine (or the user running
  the job) to `Asia/Jakarta` (`sudo systemsetup -settimezone Asia/Jakarta`, or
  `sudo launchctl config user timezone Asia/Jakarta` for launchd jobs).
  On Linux with systemd the timer carries its own timezone (`Asia/Jakarta` in
  the `OnCalendar` line), so no host change is needed. With cron, add
  `CRON_TZ=Asia/Jakarta` at the top of the crontab if your cron supports it.
- **Egress IP:** the pipeline needs an **Indonesian egress IP** to reach
  TikTok. Run the scheduler on a host that routes through one, otherwise
  discovery and verification will fail.

Before installing any scheduler, make sure the target host has the project at
the right path, a working `.venv`, and `data/logs/` present:

```bash
cd /opt/tiktok-marketing        # Linux path used below
mkdir -p data/logs
# Seed the creator list once, then replace the example account.
[ -f data/creators.txt ] || cp config/creators.example.txt data/creators.txt
```

---

## macOS: launchd (recommended on macOS)

The plist ships with a `__PROJECT_DIR__` placeholder so the same file works
from any checkout location.

```bash
# 1. Fill in your project directory.
PROJECT_DIR="$HOME/tiktok-marketing"
sed -e "s|__PROJECT_DIR__|$PROJECT_DIR|g" \
    deploy/launchd/com.tiktokmarketing.daily.plist \
    > "$HOME/Library/LaunchAgents/com.tiktokmarketing.daily.plist"

# 2. Load it (bootstrap the user domain).
launchctl bootstrap gui/$(id -u) \
    "$HOME/Library/LaunchAgents/com.tiktokmarketing.daily.plist"

# 3. Confirm the schedule is registered.
launchctl print gui/$(id -u)/com.tiktokmarketing.daily | grep -E 'state|program|run interval'
```

- `RunAtLoad` is `false`: the job only runs at 06:00, not when the plist is
  loaded. To test once by hand:
  `launchctl kickstart gui/$(id -u)/com.tiktokmarketing.daily`
- Logs: `data/logs/launchd.out.log` and `data/logs/launchd.err.log` under
  `__PROJECT_DIR__`.
- To unload: `launchctl bootout gui/$(id -u)/com.tiktokmarketing.daily`.

## Linux: systemd timer (recommended on Linux)

Copy the unit files into place, reload, and enable the timer:

```bash
sudo cp deploy/systemd/tiktok-marketing.service deploy/systemd/tiktok-marketing.timer \
    /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now tiktok-marketing.timer

# Confirm the next run is scheduled at 06:00 Asia/Jakarta.
systemctl list-timers tiktok-marketing.timer
```

- The service runs as `User=tiktok`, `Group=tiktok` with
  `WorkingDirectory=/opt/tiktok-marketing`. Create the user if it does not
  exist: `sudo useradd --system --home /opt/tiktok-marketing tiktok`
- To run once by hand: `sudo systemctl start tiktok-marketing.service`, then
  read the output with `journalctl -u tiktok-marketing.service`.

## Linux/macOS: cron (fallback)

`deploy/cron/tiktok-marketing` contains the commented example plus the
schedule line:

```
0 6 * * * cd /opt/tiktok-marketing && /bin/bash scripts/run_daily.sh >> data/logs/cron.log 2>&1
```

Install it:

```bash
crontab deploy/cron/tiktok-marketing        # as the user that owns /opt/tiktok-marketing
# or: sudo crontab -u tiktok deploy/cron/tiktok-marketing
```

Output is appended to `data/logs/cron.log`. Cron inherits almost no
environment, which is fine: `run_daily.sh` sources `.env` itself.

---

## Verify

After the first scheduled (or manual) run, check the outputs:

```bash
cd /opt/tiktok-marketing
ls -l data/trending.json data/reports/marketing_report.xlsx
tail -n 50 data/logs/errors.log        # run_daily.sh failure log
tail -n 50 data/logs/launchd.err.log   # launchd only
journalctl -u tiktok-marketing.service # systemd only
tail -n 50 data/logs/cron.log          # cron only
```

## Checklist

- `.env` must be readable by the service user (`tiktok` on Linux, the user
  whose LaunchAgents domain loads the plist on macOS):
  `chmod 640 .env && chown tiktok:tiktok .env`. The systemd unit loads it via
  `EnvironmentFile`; `run_daily.sh` also sources it as a fallback.
- On Linux, `data/` (and everything under it) must be writable by `tiktok` —
  the pipeline writes `data/logs/`, `data/history/`, `data/reports/`, and the
  CSV/JSON outputs. If you created them as root during prep, fix ownership
  before the first timer run:
  `sudo chown -R tiktok:tiktok /opt/tiktok-marketing/data`. Also make sure the
  checkout and `.venv` are at least readable/executable by `tiktok`
  (`sudo -u tiktok /opt/tiktok-marketing/.venv/bin/python --version` as a
  quick check).
- Never enable more than one scheduler — overlapping collections duplicate
  writes and race on `data/trending.json`.
- Each run takes up to a few minutes (`TimeoutStartSec=2h` on systemd leaves
  generous headroom); leave the machine awake and online at 06:00.
