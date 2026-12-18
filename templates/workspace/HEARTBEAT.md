# HEARTBEAT.md - Periodic Health & Supervision Checklist

This checklist runs on every heartbeat tick via `python -B {{KIT_ROOT}}/control_plane/boss_ctl.py heartbeat --run` (backed by `control_plane/engine/boss_engine.py`).

## 1. Infrastructure Health

- Probe T3 Code (`http://127.0.0.1:3773/`) and confirm HTTP 200.
- Probe the connector proxy (`{{GEMPROXY_URL}}/health`) and verify `status` is `ready` (or `auth_state` is `authenticated`). If `signed_out` or an auth error is reported, send an alert requesting re-auth instead of restart-looping the proxy.
- If `[browser].enabled = true`, probe the local CDP endpoint (`http://127.0.0.1:9222/json/version`).
- Read the watchdog status file from `AlwaysOnT3-Watchdog` and check `pressure_band`, `new_spawns_allowed`, `avail_ram_gb`, `free_disk_gb`, and connector auth state. Trigger an acute disk alert if free disk space drops below 5.0 GB.

## 2. Standing Goals and Check-ins

- Query `goals` in the control-plane SQLite store for `active` items with `next_checkin_utc <= now`.
- Surface overdue P0 and P1 goals in the briefing and optional notification digest.
- Keep `GOALS.md` synced atomically after every goal change.

## 3. T3 Thread Supervision

- Open `~/.t3/userdata/statev2.sqlite` read-only (`mode=ro`) and check non-archived, non-deleted `projection_threads` and `projection_thread_sessions`.
- Flag any session in `error` or `failed` state or carrying a non-empty `last_error`.
- Respect protected threads (`do_not_disturb`, pinned threads, and any custom patterns in `[guards].protected_title_patterns`).
- For unattended overnight supervision (`overnight-watch`), run the single deterministic SQLite tick `python -B ~/.agents/skills/overnight-watch/scripts/t3_watch_ledger.py tick --sqlite --state-path ~/.t3/overnight-watch/night_state.json --no-new-projects --json` to persist per-thread state, manage `HALF_OPEN` recovery probes after the 3-retry Stage-7 upstream-timeout cap (`BLOCKED_FOR_MORNING`), and flag Round 3+ `thermo-nuclear-code-quality-review` churn.

## 4. Anti-Spam Alerting

- Compute a SHA-256 fingerprint for each triggered alert (`kind`, `key`, `summary`).
- Push to `[notifications].ntfy_url` (when configured) only when the fingerprint is new or its cooldown window (default 3600s) has elapsed.
- Keep mobile briefings concise and under 1 screen.
