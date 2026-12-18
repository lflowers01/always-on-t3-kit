# Always-on operations runbook

Operational reference for running `always-on-t3-kit` on Windows in either `always-on-server` mode (dedicated 24/7 machine) or `desktop-app` mode (daily-driver workstation).

## 1. Operating modes

Pick one mode in `~/.always-on-t3/config.toml` under `[kit]`: `mode = "always-on-server"` or `mode = "desktop-app"`.

- **`always-on-server`**: Runs the T3 server headless on `:3773` via Windows Scheduled Tasks (`AlwaysOnT3-Server`, `AlwaysOnT3-Watchdog`, `AlwaysOnT3-UiIdleRetire`, and optional `AlwaysOnT3-BatteryGuard`). Sets power and lid-close rules so the machine stays awake, and keeps remote access inside Tailscale.
- **`desktop-app`**: Uses the normal T3 Code desktop app on your workstation. Skips headless server tasks, lid-close overrides, and idle UI retirement. You can still turn on the workspace templates, Agent Tree Visualizer (`:8448`), Warm CDP Browser (`:9222`), and `ntfy` alerts.

## 2. Fast coordinator dispatch (`<5s` turn budget)

If you run a coordinator thread (chief-of-staff pattern), keep it idle and ready for incoming phone or desktop messages.

When a task arrives, spawn one or more worker threads for builds, test runs, web research, or multi-file edits. Reply with the worker thread links and finish the coordinator turn in under 5 seconds.

Route workers through your local `emulated-antigravity` (`gemproxy`) provider configured in `[connector]`.

For unattended overnight supervision, run `python -B ~/.agents/skills/overnight-watch/scripts/t3_watch_ledger.py tick --sqlite --state-path ~/.t3/overnight-watch/night_state.json --no-new-projects --json` on each 15-minute tick instead of ad-hoc inline Python parsing. That tick persists per-thread state, enforces the 3-retry Stage-7 upstream-timeout cap (`BLOCKED_FOR_MORNING` with `HALF_OPEN` recovery once `gemproxy` is healthy), and flags Stage-7 Round 3+ `thermo-nuclear-code-quality-review` churn.

## 3. T3 server persistence (`always-on-server` mode)

In `always-on-server` mode, `~/.t3/bin/run-t3-server.cmd` serves T3 on `:3773` under Windows Scheduled Task `AlwaysOnT3-Server` (customizable via `[t3].server_task_name`).

The task runs with `LogonType=S4U` and `RunLevel=HighestAvailable`, so it starts after a reboot without waiting for an interactive desktop login.

Task recovery settings:

- Triggers: `AtStartup` (`BootTrigger`), `AtLogOn`, wake `EventTrigger` on System log events (`Microsoft-Windows-Power-Troubleshooter` ID `1`, `Microsoft-Windows-Kernel-Power` IDs `107` and `507`, with a 10-second delay), and a 5-minute `TimeTrigger` safety net.
- Concurrency: `MultipleInstancesPolicy=IgnoreNew`, so repeated triggers are no-ops when `:3773` is already up.
- Restart and power policy: `RestartOnFailure` every 1 minute up to 999 retries, `ExecutionTimeLimit=PT0S` (no timeout), `DisallowStartIfOnBatteries=false`, and `StopIfGoingOnBatteries=false`.

## 4. Idle UI retirement (`always-on-server` mode)

Leaving an unused Electron or browser window open on a headless laptop wastes RAM and GPU memory. Scheduled Task `AlwaysOnT3-UiIdleRetire` runs the idle retirement watcher in the background.

Every 30 seconds, the watcher checks Windows input idle time via `GetLastInputInfo`. Once idle time hits `T3_UI_IDLE_SECONDS` (default `3600` seconds, 1 hour) and `~/.t3/userdata/ui_window_state.json` lists active `ui_pids`, it closes those UI process trees with `taskkill /PID <pid> /T`, clears `ui_pids`, and records `retired_headless_at`.

The headless T3 server on `:3773` keeps running. Skip this task in `desktop-app` mode.

## 4a. Watchdog and optional battery guard (`always-on-server` mode)

- **`AlwaysOnT3-Watchdog`**: Monitors free RAM, system drive space, T3 `:3773`, and `gemproxy` `:48765` health on a recurring schedule, writing pressure state (`pressure_band`, `new_spawns_allowed`) for the control plane.
- **`AlwaysOnT3-BatteryGuard` (optional)**: Recommended for laptops running 24/7 on AC power. Enable via `-EnableBatteryGuard` in `setup.ps1` to monitor battery state and alert if the machine drops onto battery or hits low charge thresholds.

## 5. Desktop app mode operations

In `desktop-app` mode, T3 Code manages its own lifecycle when you open the app.

- Start `emulated-antigravity` (`gemproxy`) on `http://127.0.0.1:48765` before launching agent sessions.
- Start the optional Agent Tree Visualizer (`http://127.0.0.1:8448`) or Warm CDP Browser (`http://127.0.0.1:9222`) only when you want them.
- Run `python host/preflight_audit.py` anytime you change `config.toml` or upgrade `emulated-antigravity`.

## 6. Network boundaries and Tailscale guard

Keep all remote access inside your private Tailscale tailnet (for example `https://my-host.tailnet.ts.net` or `http://100.64.0.1:3773`).

- Leave Tailscale Funnel disabled (`tailscale funnel status` must never show `Funnel on`).
- Do not expose `:3773`, `:48765`, `:8448`, or `:9222` on public network interfaces.
- Core local health endpoints:
  - T3 server: `http://127.0.0.1:3773/`
  - `emulated-antigravity` (`gemproxy`): `http://127.0.0.1:48765/health`
  - Agent Tree Visualizer (optional): `http://127.0.0.1:8448/`
  - `ntfy` alerts (optional): configured via `[notifications].ntfy_url`

## 7. Remote Saved Environment and secondary PC thin-client access

- **T3 Saved Environment (phone or secondary desktop):** Connect over Tailscale to `https://<your-host>.tailnet.ts.net` (or `http://<your-tailscale-ip>:3773`) as a T3 Saved Environment. No local proxy is needed on the client device.
- **Browserless thin-client relay (optional, secondary Windows PC):** If you want local T3 Code or CLI agents on a laptop or secondary desktop to share your always-on host's `emulated-antigravity` (`gemproxy`) gateway over Tailscale without signing into a browser on the secondary machine, install `emulated-antigravity` separately (it is not bundled in this kit) and configure it in relay mode:
  - Point the client at your host's Tailscale relay URL with `python gemproxy.py relay-connect <upstream_tailscale_url> <token>`, wire T3 Code with `python gemproxy.py setup-t3`, and run `gemproxy.py serve` locally on `http://127.0.0.1:48765`.
  - If you run a Remote Connector Relay alongside `emulated-antigravity`, a thin-client bootstrap script (`install-client.ps1 -UpstreamUrl <upstream_tailscale_url> -Token <token>`) automates these steps: it verifies upstream `/health`, installs `agy.exe` if missing, locks the local install directory ACL to the current Windows user SID, writes `bin/agy.cmd`, runs `relay-connect` and `setup-t3`, and starts the local relay detached on `http://127.0.0.1:48765/health`.
- **Pairing hygiene:** Never paste raw pairing tokens, relay tokens, or QR payloads into chat logs or git commits.
- **Health check:** Run `python host/preflight_audit.py` to confirm T3 `:3773`, `gemproxy` `:48765`, Tailscale status, scheduled tasks (in `always-on-server` mode), RAM, and free disk space.
- **Pre-push hygiene:** Run `python scripts/scan_pii.py` and `pytest` before pushing changes.
