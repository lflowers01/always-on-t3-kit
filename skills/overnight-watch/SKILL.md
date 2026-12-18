---
name: overnight-watch
description: "Use when the user invokes overnight watch, watch night mode, monitor my t3 threads overnight, overnight supervisor, babysit all my chats overnight, settle unneeded chats and consolidate watchers, remove ram cap or no-ram-cap uncapped mega cook, spawn swarms inside the swarms, or coordinate maximum optimal swarm workflows across all threads while the operator sleeps."
---

# Overnight Watch

Run unattended multi-thread T3 supervision across active chats and local repositories without losing work, leaking secrets, exhausting Windows virtual commit, or waking protected study sessions.

**Core principle:** Every overnight action is reversible, gated by measured RAM/commit/disk headroom and circuit breakers, verified by deterministic CLI receipts before settlement, and reported in a 60-second action-first morning brief.

**Required sub-skills:** Load and enforce `zerg` and `relentless-goal` (`Workflow mode: thorough verification (active)`). Start directly in concise prose with zero startup banners.

## Default Profile (`always-on-host`) & Scope

- **Default profile:** `always-on-host`, `--no-new-projects` (supervise existing threads; start zero new projects), `22:00-08:00` local watch window, mandatory `08:00-08:30` morning handoff producing both `.md` and `.html` delivered directly to the operator.
- **Desktop / local-wave override:** Omit `--no-new-projects` only when the operator explicitly asks to launch new local waves on unthreaded repos (requires `baseline-git --apply` rollback tags and `local_only_hold`).
- **Skip when:** Working inside one self-contained task (use `zerg` + `relentless-goal` directly) or touching any `do_not_disturb` / pinned / study / exam / course-code thread (`\b(MATH|CHEM|PHYS|ENG|COM|CS|ECE|ME|STAT|BIO)\s*\d{3,4}[A-Z]?\b`).

## Unified 15-Minute Supervisor Tick

Run one unified 15-minute tick via `schedule` (`CronExpression: "*/15 * * * *"` or 900s one-shot timer; zero dual timers, zero `sleep` loops). **No per-tick doc re-reads:** On recurring 15-minute ticks, execute `t3_watch_ledger.py tick --sqlite --json` directly WITHOUT re-reading `WORKFLOW.md` or `SKILL.md` and without ad-hoc inline `python -c` JSON parsing.

| Step | Action | Command or Tool | Hard Gate |
| --- | --- | --- | --- |
| 1 | Run deterministic SQLite tick (threads, projects, subagents, live telemetry, `:48765/health`, atomic snapshots) | `python -B ~/.agents/skills/overnight-watch/scripts/t3_watch_ledger.py tick --sqlite --state-path ~/.t3/overnight-watch/night_state.json --no-new-projects --json` | Single command replaces inline `python -c` and manual snapshot stitching; persists per-thread state to `night_state.json`, refreshes snapshot JSONs atomically, and trips global breaker + `P0` if proxy down, SSO signed out, or `< 2.5 / < 5.0 / < 12.0` GB |
| 2 | Check git clashes on active repos | `overnight_preflight.py check-clashes <repo> --branches <b1,b2> --json` | Store `night_state.json` outside target repos; escalate clashes to `P1` |
| 3 | Act on emitted nudges, Stage-7 churn steers, & `thread-collab` | `t3_thread_send(mode: "auto")` for `reminders.targets` + `stage7_churn_alerts`, plus `sibling_digest.py --current-thread <id> --json` (`mode: "queue"`) | Nudge only on `idle >= 30m` OR `consecutive_no_progress >= 3`; steer Stage-7 threads past Round 2 to drop advisory-only `thermo-nuclear-code-quality-review`; trip `OPEN` at `max_nudges = 3` or `3` per-round upstream-timeout retries |
| 4 | Verify receipts, auto-snooze utilities, settle | `overnight_preflight.py verify-receipt <repo> --json` -> `settle_guard.py check-settle <id> --json` -> `t3_thread_organize(action: "settle")` | `safe_to_settle == true`, `0` pending tasks, deliverables harvested; snooze utilities to `9999-12-31T23:59:59.000Z` |
| 5 | Re-arm 15m tick or deliver `08:00-08:30` handoff | `morning-table` + `cook_audit.py` (`render-table`, `check-table-parity`, `check-prose`) + `t3_watch_ledger.py morning-html` | Emit `.md` and deterministic `.html` via `morning-html` (never hand-write HTML) directly to the operator; kill 15m schedule via `manage_task`; `0.0%` parity drift |

## Alert Routing (P0 / P1 / P2)

| Tier | Triggers | Action & Destination |
| --- | --- | --- |
| `P0` (Critical / Immediate) | SSO sign-out, `:48765` proxy down, `< 12.0 GB` disk, `< 5.0 GB` commit, `< 2.5 GB` RAM, unrecoverable crash, MFA/CAPTCHA | Immediate deduplicated `ntfy` + email alert to `operator@example.com` |
| `P1` (Morning Action) | Decisions waiting on the operator, `BLOCKED_FOR_MORNING` tripped threads, git clashes (`check-clashes`), non-critical Stage 7 warnings | Surface in the `08:30` morning report (action-first layout) |
| `P2` (Silent Log) | Routine ticks, healthy telemetry, settled subagents | Silent log in `night_state.json` |

## Core Operational Rules

### 1. Parent-Only `t3-code` MCP & Non-Flash Model Lock

- Subagents lack `t3-code` MCP; execute all `t3_*` calls in the parent thread and save snapshots under `<artifactDir>/scratch/`.
- Route workers strictly to `emulated_antigravity`: `gemini-4-neon` default (`xhigh` where supported; omit `target.options` on local `always-on-host`), `gemini-4-carbon` (`high`) for complex/L5/`thermos`, `gemini-4-hydrogen` (`xhigh`) for fast/simple.
- Ban `*flash*`, `flash_lite`, and `gemini-auto` (`[FORBIDDEN_FLASH_MODEL]`). Keep `emulated_antigravity` workers on the designated always-on host.

### 2. Stall/Thrash Nudges & Circuit Breakers

- Nudge active watched threads ONLY on `idle >= 30m` OR `consecutive_no_progress >= 3` using `mode: "auto"` (`mode: "steer"` fails when `status != "running"`).
- Exclude `blockedOnThreadWait`, `pendingBackgroundTasks`, human-wait, `do_not_disturb`, snoozed/archived, subagents, control-plane watchers, and verified-complete threads.
- **Per-thread circuit breaker:** After `max_nudges = 3` without progress, trip `OPEN` (`BLOCKED_FOR_MORNING`), halt nudges to that thread, and route to `P1`.
- **Upstream-timeout `HALF_OPEN` auto-recovery:** When a non-protected thread halts/completes early or trips `OPEN` due to upstream Gemini Enterprise / `gemproxy` timeouts or transient network drops (`10-minute`, `provider retry timeout`, `getaddrinfo`, `502`, `attempt exceeded 360s`), `tick --sqlite --json` automatically emits a `HALF_OPEN` recovery probe once `:48765/health` is `ok` and cooldown elapses (default `30m`, capped at `max_upstream_round_retries = 3` per round before marking `BLOCKED_FOR_MORNING`). Never auto-wake `do_not_disturb`, pinned, study/coursework, or real human-decision wait threads (sign-off, go-public, destructive approval, MFA/CAPTCHA).
- **Stage-7 churn guard:** `tick --sqlite --json` inspects active Stage-7 subagents and flags any thread past Round 2 (Round 3+) still spawning advisory-only `thermo-nuclear-code-quality-review` in `stage7_churn_alerts` (`P1`). Steer the flagged thread with `t3_thread_send(mode: "auto")` to drop `thermo-nuclear-code-quality-review` and re-run only Zerg L5 Skeptic + `thermo-nuclear-review` against clean final `HEAD`.
- **Global proxy/SSO breaker:** Check `:48765/health` and the host watchdog status file (`T3_KIT_WATCHDOG_STATUS` / `~/.always-on-t3/runtime/watchdog_status.json`, field `connector.sso_reauth_needed`). On failure, trip `OPEN`, fire `P0`, never restart-loop `gemproxy`, and inspect `python -B control_plane/boss_ctl.py status --json` while alerting the operator to re-authenticate.

### 3. State Hygiene, `verify-receipt`, `check-clashes` & `thread-collab`

- Store `night_state.json` strictly outside target git repos (`<artifactDir>/scratch/night_state.json`) so working trees stay clean.
- Run `verify-receipt` to verify commit SHAs and test receipts before accepting completion or listing items in the morning report.
- Run `check-clashes` each tick to catch overlapping cross-thread git/file writes and escalate clashes to `P1`.
- Coordinate related active threads via `thread-collab` (`sibling_digest.py --current-thread <id> --json`, read-before-send, `mode: "queue"`) and disjoint `--sibling-contracts` (`W(producer) intersect W(consumer) == empty`).

### 4. Topologies, Split Publicity & Resource Hysteresis

- Route threads by `recommended_topology` (`scout_synth` for coupled `rho_x >= 0.35`, `dag_swarm`, `tournament`, `synthesis_studio`, `hierarchical_subswarm` max Depth 2 with `W(child) subseteq W(parent)`, `run_workflow_pipeline`).
- Keep `preserve_existing_permissions` on existing user threads. If spawning local waves (desktop override), enforce `local_only_hold` (zero pushes/PRs/outbound messages), run `overnight_preflight.py baseline-git --apply` (`~/.git` collision guard, `.env`/`*.key`/`> 25 MB` shield, `backup/pre-overnight-YYYYMMDD` tag), and keep `.lake` caches intact.
- **Admission & hysteresis:** Admit at `>= 3.5 GB` RAM, `>= 8.0 GB` commit, `>= 15.0 GB` disk, `<= 92%` CPU; emergency pause at `< 2.5 / < 5.0 / < 12.0` (`P0`); recover (`--prev-paused`) at `4.2 / 10.0 / 16.5` and `<= 85%` CPU. Explicit `--no-ram-cap` logs passive telemetry while keeping `< 12.0 GB` disk `P0` alerts active.
- Reclaim npm cache via `npm cache clean --force`; leave `wsl-crashes`, user files, `.t3/worktrees`, and `.lake` untouched.

### 5. Stage 7 Verification (No Round Cap, Churn-Guarded) & Safe Settlement

- Inside each project thread, run all 3 `gemini-4-carbon` reviewers on Round 1 (L5 Skeptic + `thermo-nuclear-review` + `thermo-nuclear-code-quality-review`), then drop advisory-only `thermo-nuclear-code-quality-review` on Round 2+ and loop only L5 Skeptic + `thermo-nuclear-review` with **no round cap** until only non-critical warnings or zero issues remain on final `HEAD` (report non-critical warnings as `P1`), then pass `cook_audit.py stop-gate`.
- Drain `running` turns and `pendingBackgroundTasks`, confirm `verify-receipt`, run `settle_guard.py check-settle <thread_id> --json` (`safe_to_settle == true`), and harvest deliverables before calling `t3_thread_organize(action: "settle")`.

## Red Flags - Stop and Correct Immediately

- Calling `t3_*` tools inside a subagent, passing `*flash*` / `flash_lite` / `gemini-auto`, or spawning `Depth 3` grandchildren.
- Sending unfiltered nudges, hitting `blockedOnThreadWait` / `pendingBackgroundTasks` / human-wait / DND threads, or passing `mode: "steer"` when `status != "running"`.
- Writing `night_state.json` inside a watched git repo, ignoring tripped `OPEN` breakers or `check-clashes`, or restart-looping `gemproxy` on `signed_out`.
- Settling any thread or `thread:subagent:*` on `idle` alone without `settle_guard.py check-settle` (`safe_to_settle == true`) and `verify-receipt`.
- Polling with `sleep` loops, capping Stage 7 verification at 4 rounds, hand-typing morning metrics instead of `morning-table` + `check-table-parity`, or hand-writing morning HTML instead of `t3_watch_ledger.py morning-html`.

## References

- [references/morning-handoff-template.md](references/morning-handoff-template.md): 60-second action-first morning report layout, `morning_metrics.json` parity rules, and closeout sequence.
- [references/t3-mcp-and-pitfalls.md](references/t3-mcp-and-pitfalls.md): Parent MCP contracts, `night_state.json` schema, circuit breakers, `verify-receipt`, `check-clashes`, `tick --json`, and P0/P1/P2 routing.
- [references/swarm-topologies-and-workflows.md](references/swarm-topologies-and-workflows.md): Per-thread topology routing, `thread-collab` + `--sibling-contracts`, Depth 1-2 sub-swarms, and `run_workflow` pipelines.
