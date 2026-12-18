# T3 MCP Mechanics, State Schema, Circuit Breakers, and Overnight Pitfalls

Operational reference for `overnight-watch`. Load this file when wiring parent `t3-code` MCP calls, interpreting `overnight_preflight.py` or `t3_watch_ledger.py` JSON outputs (`tick`, `classify`, `reminder-targets`, `settle-plan`, `wave-gate`, `verify-receipt`, `check-clashes`, `morning-table`, `morning-html`), managing `night_state.json` and circuit breakers, or recovering from Windows virtual-commit and disk incidents.

## 1. Parent-Only `t3-code` MCP vs `emulated_antigravity` Subagents

The `t3-code` MCP server attaches exclusively to the top-level parent T3 thread. Child workers launched via `invoke_subagent` or `run_workflow` do not inherit `t3_*` tools.

| Operation | Owner | Exact Tool or Script | Guardrail |
| --- | --- | --- | --- |
| List workspace and global threads | Parent only | `t3_thread_list` (`allProjects: true`) | Save raw JSON to `<artifactDir>/scratch/all_threads.json` |
| Read recent thread progress | Parent only | `t3_thread_read` (`limit: 3..5`) | Read short tails and `goal.json`; skip full transcript dumps |
| Send stall nudges or `thread-collab` handoffs | Parent only | `t3_thread_send` (`mode: "auto"` or `mode: "queue"`) | Filter nudges via `tick --json`; never send to `do_not_disturb`; never use `mode: "steer"` unless `status == "running"` |
| Register unthreaded repo and spawn local wave (override only) | Parent only | `t3_project_register` -> `t3_thread_create` | Only when `--no-new-projects` is explicitly overridden; run `baseline-git --apply`, `classify`, and `wave-gate` first |
| Settle drained duplicate watchers or subagents | Parent only | `verify-receipt` -> `settle_guard.py check-settle` -> `t3_thread_organize` (`action: "settle"`) | Require `can_settle_now == true`, `safe_to_settle == true` (`statev2.sqlite` + `:48765/health`), and harvested deliverables; never settle `thread:subagent:*` on `idle` alone |
| Auto-snooze utility/timer/scheduled threads | Parent only | `t3_thread_organize` (`action: "snooze"`, `snoozedUntil: "9999-12-31T23:59:59.000Z"`) | Keeps background timers and supervision threads out of the active sidebar |
| Read T3 host CPU/RAM/disk snapshot | Parent only | `t3_environment_read` | Pair with `overnight_preflight.py telemetry` to catch private commit hogs |
| Repo scans, `Depth 1 -> Depth 2` sub-swarms, workflows, tests, and blind `L5` | `emulated_antigravity` worker | `invoke_subagent` (`Model: "inherit"` or `"pro"`) or `run_workflow` (`model="inherit"`) | Never use `*flash*` / `flash_lite`; `W(child) subseteq W(parent)`; `Depth 2` leaf workers spawn zero children |

### Model Lock, Scratch Boundaries, and Subprocess Hygiene

- **Allowed `emulated_antigravity` models:** Default to `gemini-4-neon` (`xhigh` where supported; omit `target.options` on local `always-on-host` `emulated_antigravity`), reserve `gemini-4-carbon` (`high` only) for complex/precision/L5/`thermos` work, and use `gemini-4-hydrogen` (`xhigh`) for fast/simple tasks. Block every `*flash*`, `flash_lite`, and `gemini-auto` model on every role (`[FORBIDDEN_FLASH_MODEL]`), and never route swarm workers to metered `claudeAgent`, `codex`, `opencode`, or `cursor`. Keep `emulated_antigravity` workers on the designated always-on host.
- **Cross-conversation `<appDataDir>/brain/` write scope:** Subagents can `read_file` parent scratch files directly, while `write_file` under `<appDataDir>/brain/` is scoped to each worker's own `<appDataDir>/brain/<own-conversation-id>/scratch/`. Have workers write outputs inside their own scratch directory and return exact file paths in `< 1,000`-char `send_message` summaries.
- **Windows subprocess execution:** Invoke `git`, `python`, or `tasklist /FO CSV /NH` directly with `creationflags=(0x08000000 if os.name == "nt" else 0)` (`CREATE_NO_WINDOW`), use Win32 `ctypes` for memory and process snapshots, and put multi-line Python logic in scratch `.py` scripts.

## 2. Unified 15-Minute `tick --sqlite --json`, `night_state.json`, and Circuit Breakers

Run one unified 15-minute supervisor pass via `t3_watch_ledger.py tick --sqlite --json` directly on every recurring tick WITHOUT re-reading `WORKFLOW.md` or `SKILL.md` and without ad-hoc inline `python -c` JSON parsing:

```bash
python -B ~/.agents/skills/overnight-watch/scripts/t3_watch_ledger.py tick \
  --sqlite \
  --state-path ~/.t3/overnight-watch/night_state.json \
  --proxy-health-url http://127.0.0.1:48765/health \
  --no-new-projects --json
```

`tick --sqlite --json` reads unsettled threads, projects, subagent statuses, and live host/`gemproxy` telemetry in one deterministic call from read-only `file:~/.t3/userdata/statev2.sqlite?mode=ro`, persists per-thread state (stall/retry/upstream-recovery/Stage-7/block metadata) into `night_state.json`, atomically refreshes `unsettled_threads.json`, `all_threads.json`, `all_projects.json`, and `telemetry.json` alongside `night_state.json`, flags Stage-7 threads past Round 2 still spawning advisory-only `thermo-nuclear-code-quality-review` in `stage7_churn_alerts`, and emits clean structured JSON errors (exit code `2`, zero raw tracebacks) if any required input file is missing.

Fallback JSON-file mode (when operating on exported MCP snapshots instead of SQLite):

```bash
python ~/.agents/skills/overnight-watch/scripts/t3_watch_ledger.py tick \
  --state-path <scratch>/night_state.json \
  --threads <scratch>/threads.json --all-threads <scratch>/all_threads.json \
  --telemetry-json <scratch>/telemetry.json \
  --proxy-health-url http://127.0.0.1:48765/health \
  --supervisor-id <id> --watcher-ids <csv> --dnd-ids <csv> \
  [--priority-ids <csv>] [--no-new-projects] [--no-ram-cap] --json
```

### `night_state.json` Schema & Outside-Repo Rule

**Outside-repo rule:** Always store `night_state.json` outside every watched git repository (for example `<artifactDir>/scratch/night_state.json` or `~/.t3/overnight-watch/night_state.json`). Never place it inside a target repo where it can pollute `git status`, trigger false `check-clashes`, or get swept into rollback commits.

```json
{
  "schema_version": 2,
  "session_id": "overnight-20261217",
  "started_at": "2026-12-17T03:00:00Z",
  "tick_count": 4,
  "profile": "always-on-host",
  "no_new_projects": true,
  "global_breaker": {
    "state": "CLOSED",
    "proxy_healthy": true,
    "sso_reauth_needed": false,
    "tripped_reason": null
  },
  "threads": {
    "thread-cost-01": {
      "last_head_sha": "a1b2c3d",
      "last_activity_at": "2026-12-17T03:45:00Z",
      "idle_minutes": 32.0,
      "consecutive_no_progress": 2,
      "nudge_count": 1,
      "max_nudges": 3,
      "breaker_state": "CLOSED",
      "blocked_for_morning": false
    }
  },
  "alerts_sent": ["p0:disk:2026-12-17T03:30:00Z"],
  "p2_log": []
}
```

### Stall/Thrash Nudges & Per-Thread / Global Circuit Breakers

- **Stall/thrash nudge trigger:** Emit a nudge ONLY when a watched work thread has `idle >= 30m` OR `consecutive_no_progress >= 3`, excluding `blockedOnThreadWait`, `pendingBackgroundTasks`, human-wait, `do_not_disturb`, snoozed/archived, subagents, control-plane watchers, and verified-complete threads. Send nudges with `t3_thread_send(mode: "auto")`.
- **Per-thread circuit breaker (`max_nudges = 3`):** Each nudge increments `nudge_count` and resets to `0` on verified forward progress (new commit SHA, new passing receipt, or meaningful turn advancement). When `nudge_count >= 3` with zero progress, the breaker transitions to `OPEN` (`BLOCKED_FOR_MORNING`), stops all further nudges to that thread, and logs a `P1` item for the `08:30` morning report.
- **Upstream-timeout `HALF_OPEN` auto-recovery (`max_upstream_recoveries = 2`):** In `tick --json`, threads parked due to upstream provider/proxy timeouts or transient network/router drops (`10-minute`, `provider retry timeout`, `upstream` timeout, `getaddrinfo`, `502`/`503`/`504`, `attempt exceeded 360s`, or previously tripped `OPEN` during proxy errors) are distinguished from real human-decision waits (sign-off, go-public, destructive approval, MFA/CAPTCHA). Once global `gemproxy` health is `ok` and `--upstream-recovery-cooldown-minutes` (default `30`) elapses, `tick --json` transitions the thread to `HALF_OPEN` and emits a targeted `upstream_half_open_recovery` action in `upstream_recoveries` and `reminders.targets`, up to `--max-upstream-recoveries` (default `2`) per night before routing to `BLOCKED_FOR_MORNING` (`P1`). Never wakes `do_not_disturb`, pinned, study/coursework, or real human-wait threads.
- **Global proxy/SSO circuit breaker:** Checked every tick against `http://127.0.0.1:48765/health` and the host watchdog status file (`T3_KIT_WATCHDOG_STATUS` / `~/.always-on-t3/runtime/watchdog_status.json` for `connector.sso_reauth_needed`, `pressure_band`, `new_spawns_allowed`). If `:48765/health` fails or `sso_reauth_needed == true`, trip `global_breaker.state = "OPEN"`, pause all nudges and spawns, fire a `P0` alert, never restart-loop `gemproxy`, and inspect `python -B control_plane/boss_ctl.py status --json` while prompting the operator to re-authenticate.

## 3. `verify-receipt`, `check-clashes`, and `thread-collab`

```bash
python ~/.agents/skills/overnight-watch/scripts/overnight_preflight.py verify-receipt \
  <repo_dir> [--baseline-ref backup/pre-overnight-YYYYMMDD] --json

python ~/.agents/skills/overnight-watch/scripts/overnight_preflight.py check-clashes \
  <repo_dir> --branches <branch_a,branch_b> --json

python -I -B ~/.agents/skills/thread-collab/scripts/sibling_digest.py \
  --current-thread <id> --json
```

- **`verify-receipt`:** Confirms that a thread's claimed deliverable commit SHA actually exists in the target repo, matches `HEAD` (or recorded branch tip), and has recorded deterministic test/verification evidence before accepting completion or listing it in `Verified Deliverables`.
- **`check-clashes`:** Detects two or more active threads modifying overlapping git repos, branches, or write sets. On any clash, halt conflicting nudges, log the overlapping paths and thread links, and route to `P1` (or steer disjoint sibling boundaries immediately if reversible).
- **`thread-collab`:** Use `sibling_digest.py --current-thread <id> --json` for read-before-send silent harvesting across related active threads, applying the 3-tier gate (`[THREAD-COLLAB]`, `mode: "queue"` for `EXPLICIT_HANDOFF` / `CONTRACT_SYNC`, `REPLY_SKIP` when no action is needed).

## 4. Alert Routing Tiers (P0 / P1 / P2)

| Tier | Triggers | Action & Channel |
| --- | --- | --- |
| `P0` (Critical / Immediate) | SSO sign-out, `:48765` proxy down, `< 12.0 GB` disk, `< 5.0 GB` commit, `< 2.5 GB` RAM, unrecoverable crash, MFA/CAPTCHA | Immediate deduplicated `ntfy` (`boss_ctl.py notify`) + email alert to `operator@example.com` |
| `P1` (Morning Action) | Decisions waiting on the operator, `BLOCKED_FOR_MORNING` tripped breakers, git clashes (`check-clashes`), non-critical Stage 7 warnings | Included in the `08:30` morning report (60-second action-first layout) |
| `P2` (Silent Log) | Routine 15m ticks, healthy telemetry, settled subagents | Silent log entry inside `night_state.json` |

## 5. Thread Classification, Safe Settle & `settle_blocker` Codes

| `category` | Match Rule | `publicity_gate` | `recommended_send_mode` | Auto-Settle? |
| --- | --- | --- | --- | --- |
| `supervisor_self` | Matches `--supervisor-id`, `currentThreadId`, or supervisor title | `preserve_existing_permissions` | `auto` | Never while supervising |
| `consolidated_watcher` | Matches `--watcher-ids` or consolidated director title | `preserve_existing_permissions` | `auto` | Settles itself after each pass |
| `do_not_disturb` | Matches `--dnd-ids`, `pinned == true` (non-supervisor), course codes (`MATH`, `CHEM`, `PHYS`, `ENG`, `COM`, `CS`, `ECE`, `ME`, `STAT`, `BIO`), or study/exam/tutor/flashcard/quiz/gradescope titles | `read_only_do_not_disturb` | `do_not_send` (`steer_allowed: false`) | Never |
| `redundant_watcher` | Duplicate clock/poller threads outside `consolidated_watcher` | `preserve_existing_permissions` | `auto` | Yes, once drained |
| `settleable_subagent` | `relationshipToParent == "subagent"` or `thread:subagent:*` / `thread:delegated-task:*` with `settled == false` and terminal status (`idle`, `completed`, `stopped`, `failed`, `cancelled`, `done`) | `preserve_existing_permissions` | `auto` | Yes, after `settle_guard.py check-settle` + harvest |
| `running_subagent` | Subagent with `status == "running"` | `preserve_existing_permissions` | `auto` | Wait to finish |
| `priority_existing` | Matches `--priority-ids` | `preserve_existing_permissions` | `auto` | Never auto-settle active work |
| `local_spawned` | `createdBy == "agent"` and title containing `(Local)` or `ZERG Mega Cook` | `local_only_hold` | `auto` | Only after Stage 7 + `verify-receipt` + `stop-gate` exit `0` |
| `active_existing` | Remaining top-level user/work threads | `preserve_existing_permissions` | `auto` | Only when verified complete |

- **`can_settle_now` & `settle_guard.py` gate:** Before calling `t3_thread_organize(action: "settle")` on any thread or `thread:subagent:*`, run `python ~/.agents/skills/zerg/scripts/settle_guard.py check-settle <thread_id> --json` (`safe_to_settle == true` against `statev2.sqlite` `mode=ro` and `:48765/health`) and harvest deliverables. Exact `settle_blocker` values: `"running_turn_must_stop_or_complete_first"`, `"do_not_disturb_protected"`, `"already_settled"`, `"pending_background_tasks"`, `"supervisor_or_consolidated_watcher"`, `"active_work_thread"`.
- **Drain sequence for `redundant_watcher`:** Finish the active turn, cancel standing timers via `manage_task`, call `unwatch_pull_request` on watched PRs, confirm `status != "running"` and `pendingBackgroundTasks == []`, then settle.
- **Stage 7 verification (no round cap):** Inside each project thread, run `gemini-4-carbon` L5 Skeptic (`>= 3` self-oracle probes; fix or drop `[BROKEN_PROBE_SELF_ORACLE_FAIL]`) and `pstack thermos` in a loop with **no round cap** until only non-critical warnings or zero issues remain on final `HEAD`. Report any remaining non-critical warnings as `P1`, confirm `cook_audit.py stop-gate` exit `0`, and verify receipts with `verify-receipt`.

## 6. Standalone Git Rollback Baselining & Resource Hysteresis

When `--no-new-projects` is explicitly overridden to spawn local waves on unthreaded repos, preview with `--dry-run` before `--apply`:

```bash
python ~/.agents/skills/overnight-watch/scripts/overnight_preflight.py baseline-git <project_dir> \
  --date YYYYMMDD --tag-prefix backup/pre-overnight --max-file-mb 25.0 --apply --json
```

- **Parent `~/.git` collision & secret shield:** `scan-projects` flags `parent_git_collision` when `<project_dir>/.git` is absent above `~/.git`. `baseline-git --apply` runs `git init` inside `<project_dir>`, merges `.gitignore` rules blocking `.env*` (keeping `.env.example`/`.sample`/`.template`), `*.pem`, `*.key`, `*cookies*.json`, `*credentials*.json`, `*storageState*.json`, `.lake/`, `node_modules/`, and files `> 25.0 MB`, fails closed on staged matches, tags `backup/pre-overnight-YYYYMMDD`, and preserves active `.lake/` caches (`protected_caches_preserved`).

| `wave-gate` Regime | Condition | Output |
| --- | --- | --- |
| **Emergency pause (`P0`)** | `avail_ram_gb < 2.5` or `avail_commit_gb < 5.0` or `free_disk_gb < 12.0` | `action: "pause_waves_and_inspect_hogs"`, `admit_allowed: false`, `next_paused_state: true` |
| **Normal admission** | `avail_ram_gb >= 3.5`, `avail_commit_gb >= 8.0`, `free_disk_gb >= 15.0`, `cpu_pct <= 92.0`, `active_local_waves < max_local_waves` | `admit_allowed: true`, `next_paused_state: false` |
| **Hysteresis recovery (`--prev-paused`)** | Requires `avail_ram_gb >= 4.2`, `avail_commit_gb >= 10.0`, `free_disk_gb >= 16.5`, `cpu_pct <= 85.0` | Holds `next_paused_state: true` until all 4 recovery marks clear |
| **Uncapped swarm (`--no-ram-cap`)** | Explicit operator uncapped directive | `ram_cap_mode: "uncapped"`, `admit_allowed: true`, `per_thread_subagent_cap: null` (keeps `< 12.0 GB` disk `P0` alert active) |

- **Commit-hog & disk recovery:** Inspect `telemetry.json` `pagefile_gb` and `top_processes` (`private_mb`, `working_set_mb`) plus command line before stopping a runaway worker. Reclaim npm tarballs via `npm cache clean --force`; never delete `AppData/Local/Temp/wsl-crashes`, user files, active `.t3/worktrees`, or active `.lake` directories.

## 7. Profile Matrix (`always-on-host` Default vs Desktop Override)

| Dimension | Default Profile (`always-on-host`) | Generic / Desktop Override |
| --- | --- | --- |
| Schedule & window | Unified 15m tick (`22:00-08:00`) -> `08:00-08:30` morning handoff (`.md` + deterministic `.html` via `t3_watch_ledger.py morning-html` delivered directly to the operator) | Same unified 15m tick + `08:00-08:30` (`.md` + deterministic `.html` via `morning-html`) morning report |
| Project scope | `--no-new-projects` (supervise existing threads only) | Omit `--no-new-projects` to baseline and spawn `local_spawned` waves (`local_only_hold`) |
| Watchdog telemetry | `T3_KIT_WATCHDOG_STATUS` (`~/.always-on-t3/runtime/watchdog_status.json`) + `control_plane/boss_ctl.py status --json` + `:48765/health` | `overnight_preflight.py telemetry --drive C:/ --json` |
| Stage 7 verification | Loop `gemini-4-carbon` L5 + `pstack thermos` with **no round cap** until only non-critical warnings or zero issues remain on `HEAD` | Same (no round cap) |
| Alerts & connector auth | `P0` (`ntfy` + email `operator@example.com`), `P1` (`08:30` report), `P2` (`night_state.json`); alert the operator to re-authenticate on SSO sign-out; report HTTP 502/connector errors to the operator | `P0`/`P1`/`P2` routing via available local alert channel and morning report |

### Deterministic Morning HTML Generation (`morning-html`)

Never hand-write morning HTML. After passing `cook_audit.py check-table-parity` and `check-prose` on `<handoff.md>`, generate the self-contained `.html` report deterministically (zero external CDNs, light/dark system typography, escaped HTML, clickable `t3-thread://` links, zero em-dashes):

```bash
python ~/.agents/skills/overnight-watch/scripts/t3_watch_ledger.py morning-html \
  --markdown <handoff.md> \
  --metrics-json <scratch>/morning_metrics.json \
  --output <handoff.html> --json
```

`morning-table` also accepts `--html-out <path>` when rendering a quick standalone ledger HTML snapshot.
