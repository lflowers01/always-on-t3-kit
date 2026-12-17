---
name: overnight-watch
description: "Use when the user invokes overnight watch, watch night mode, monitor my t3 threads overnight, overnight supervisor, babysit all my chats overnight, settle unneeded chats and consolidate watchers, remove ram cap or no-ram-cap uncapped mega cook, spawn swarms inside the swarms, every 15 minutes remind everyone to mega swarm it, or coordinate maximum optimal swarm workflows across all threads, or when multiple T3 threads and local repositories need unattended overnight supervision while the operator sleeps."
---

# Overnight Watch

Run unattended multi-thread T3 supervision across existing chats and local laptop repositories without losing work, leaking secrets, exhausting Windows virtual commit, or waking protected study sessions.

**Core principle:** Every overnight action must be reversible via standalone local git tags, matched to each thread's coupling topology, gated by measured RAM/commit/disk headroom, and verified by deterministic CLI gates before sidebar settlement. **Violating the letter of these rules is violating the spirit of these rules.**

**REQUIRED SUB-SKILLS:** Load and enforce `zerg` and `relentless-goal` (`## INHERITED MODE: FULL ZERG COOK MODE (ACTIVE)`). Start directly in concise normal-case prose with zero deprecated startup banners.

## When to Use (and When to Skip)

**Activate when:**
- Operator asks for `overnight watch`, `watch night mode`, `overnight supervisor`, `monitor my t3 threads overnight`, `babysit all my chats overnight`, `settle unneeded chats and consolidate watchers`, `remove ram cap` / `no-ram-cap`, `spawn swarms inside the swarms`, `every 15 minutes remind everyone to mega swarm it`, or `coordinate maximum optimal swarm workflows across all threads`.
- Multiple T3 threads, batch monitoring campaigns, or local repositories need unattended swarm topology routing, sibling export wiring, resource gating, and morning handoff reporting.

**Skip when:**
- Working inside a single self-contained task with zero cross-thread T3 orchestration (use `zerg` and `relentless-goal` directly).
- Touching any `do_not_disturb` study, exam, tutor, flashcard, practice quiz, or pinned user thread.

## Quick Reference: 10-Minute Supervisor Tick & 15-Minute Reminder Cron

Execute each supervisor pass in this exact order:

| Step | Action | Required Command or Tool | Hard Gate |
| --- | --- | --- | --- |
| 1 | Sample RAM, commit, `pagefile.sys`, disk, and top hogs | `python ~/.agents/skills/overnight-watch/scripts/overnight_preflight.py telemetry --studio-status ~/work/watchdog/status.json --drive C:/ --top 10 --min-ram-gb 3.5 --min-commit-gb 8.0 --min-disk-gb 15.0 [--no-ram-cap] --json` | `avail_ram_gb >= 3.5`, `avail_commit_gb >= 8.0`, `free_disk_gb >= 15.0` (or passive `--no-ram-cap`) |
| 2 | Snapshot live T3 threads and host state | Parent calls `t3_thread_list(allProjects: true)` and `t3_environment_read`, saving JSON to `<artifactDir>/scratch/` | Parent-only MCP execution |
| 3 | Classify threads, topologies, and sibling contracts | `python ~/.agents/skills/overnight-watch/scripts/t3_watch_ledger.py classify --threads <scratch>/threads.json --all-threads <scratch>/all_threads.json --priority-ids <csv> --supervisor-id <id> --watcher-ids <csv> --dnd-ids <csv> [--sibling-contracts <scratch>/sibling_contracts.json] [--topology-overrides <id=topology,...>] --json` | Skip `do_not_disturb`; emit `recommended_topology` |
| 4 | Audit active threads; steer topology and sibling exports | Parent calls `t3_thread_read` (short tail) and `t3_thread_send(mode: "auto")` | `preserve_existing_permissions` vs `local_only_hold`; `W(producer) intersect W(consumer) == empty` |
| 5 | Broadcast 15m Mega-Swarm / sub-swarm nudges | `python ~/.agents/skills/overnight-watch/scripts/t3_watch_ledger.py reminder-targets --threads <scratch>/threads.json --all-threads <scratch>/all_threads.json --priority-ids <csv> --supervisor-id <id> --watcher-ids <csv> --dnd-ids <csv> [--verified-complete-ids <csv>] [--sibling-contracts <scratch>/sibling_contracts.json] [--topology-overrides <id=topology,...>] [--no-ram-cap] --json` then `t3_thread_send(mode: "auto")` | Active `running` work threads only; skip `blockedOnThreadWait`, `pendingBackgroundTasks`, DND, subagents, watchers, `completed` |
| 6 | Drain, run `settle_guard.py check-settle`, and settle completed subagents and duplicate clocks | `python ~/.agents/skills/overnight-watch/scripts/t3_watch_ledger.py settle-plan --threads <scratch>/threads.json --all-threads <scratch>/all_threads.json --priority-ids <csv> --supervisor-id <id> --watcher-ids <csv> --dnd-ids <csv> --json` -> `python ~/.agents/skills/zerg/scripts/settle_guard.py check-settle <thread_id> --json` -> `t3_thread_organize(action: "settle")` | `status != "running"`, `0` pending tasks, `safe_to_settle == true`, deliverables harvested |
| 7 | Check wave admission and hysteresis | `python ~/.agents/skills/overnight-watch/scripts/t3_watch_ledger.py wave-gate --telemetry-json <scratch>/telemetry.json --cpu-pct <cpu> --active-local-waves <n> --max-local-waves 6 [--prev-paused] [--no-ram-cap] --json` | Hysteresis `4.2 / 10.0 / 16.5` after pause (or uncapped `--no-ram-cap`) |
| 8 | Baseline git on next local repo and launch wave | `python ~/.agents/skills/overnight-watch/scripts/overnight_preflight.py baseline-git <project_dir> --date YYYYMMDD --tag-prefix backup/pre-overnight --max-file-mb 25.0 --apply --json` | `safety_verified == true` and tag created |
| 9 | Retire finished scouts; arm 10m tick + `*/15` cron | `manage_subagents(Action: "list")` -> `kill` finished scouts; `schedule(DurationSeconds: 600, TimerCondition: "any", ...)` + standing `schedule(CronExpression: "*/15 * * * *", ...)` | End turn immediately; zero `sleep` loops |

## Pillar 1: Parent-Only `t3-code` MCP & Hard No-Flash Delegation

Only the top-level parent T3 thread holds the `t3-code` MCP connection (`t3_thread_list`, `t3_thread_read`, `t3_thread_send`, `t3_thread_create`, `t3_thread_organize`, `t3_project_list`, `t3_project_register`, `t3_environment_read`, `orchestrator_capabilities`). Delegated `emulated_antigravity` subagents cannot call `t3_*` tools.

1. **Parent owns T3 I/O; subagents own heavy compute:** Execute all `t3_*` reads, sends, project registrations, thread spawns, and settlements directly in the parent turn. Save JSON payloads to `<artifactDir>/scratch/` and delegate filesystem discovery, repo audits, code edits, test suites, and blind `L5` falsification to `emulated_antigravity` subagents via `invoke_subagent` or `run_workflow`.
2. **Exclusive `emulated_antigravity` routing & Flash ban (`[FORBIDDEN_FLASH_MODEL]`):** Default `gemini-4-neon` (`xhigh`); reserve `gemini-4-carbon` (`high`) for complex/L5/`thermos`; use `gemini-4-hydrogen` (`xhigh`) for fast/simple tasks (or `Model: "inherit"`/`"pro"`). Never use metered providers, `*flash*`, `flash_lite`, `gemini-auto`, or `low` thought.
3. **Subagent Cook Mode inheritance & I/O rules:** Every `Depth 1` and `Depth 2` brief must include `## INHERITED MODE: FULL ZERG COOK MODE (ACTIVE)` and instruct the worker to `read_file` `~/.agents/skills/zerg/SKILL.md` and `~/.agents/skills/relentless-goal/SKILL.md` first. Write `> 12 KB` files in `<= 12 KB` chunks (`Overwrite: true` on Chunk 1, `Append: true` on `2..N`).

## Pillar 2: Optimal Swarm Topologies, Swarms-Inside-Swarms & Sibling Contracts

Route every watched and spawned thread by `t3_watch_ledger.py classify` -> `recommended_topology` (pinned when needed via `--topology-overrides <id=topology,...>`):

1. **Six per-thread swarm topologies:**
   - **`scout_synth`:** Coupled `2-10`-file shared-schema/fixture/metric pipelines (`rho_x >= 0.35`); fan out `3-5` read-only scouts (`< 600`-token `ScoutBrief`) feeding `1` cohesive pipeline writer.
   - **`dag_swarm`:** Disjoint bridge-split modules (`rho_x < 0.35`); fan out `3-8+` parallel builders with pairwise-disjoint writes (`L3` barrel wiring + `symbol-contract` -> `L4` integration tests -> `L5` `orphans` + falsification).
   - **`tournament`:** `K = 3..5` isolated worktree/branch candidates + `immutable_harness_files` + AST dedup before `L3` synthesis and `L5` falsification on hard algorithmic, UI, formal proof, or 3D bottlenecks.
   - **`synthesis_studio`:** Non-coding research, specs, and analytical memos (`K = 3..5` lens proposers -> anonymized critique -> `render-table` + `check-prose` synthesis -> `L5` falsifier).
   - **`hierarchical_subswarm` (Swarms-Inside-Swarms):** For multi-subsystem scopes (`> 4,000` exploration tokens across `2+` disjoint sub-slices), `Depth 1` sub-coordinators (`TypeName: "self"`, `Model: "inherit"`, `Workspace: "share"`) fan out `Depth 2` leaf specialist swarms with `W(child) subseteq W(parent)`, pairwise-disjoint sibling writes, and zero `Depth 3` spawns.
   - **`run_workflow_pipeline`:** Staged `run_workflow` Python `phase` / `parallel` / `pipeline` scripts on native Antigravity (`type_name="self"`, `model="inherit"`, zero Flash) when orchestration itself loops over modules, stages, or verification gates.
2. **Cross-thread sibling contracts (`--sibling-contracts <scratch>/sibling_contracts.json`):** Pair complementary threads via read-only export contracts: `producer` writes verified artifacts, schemas, and commit SHAs into `shared_export_dir`, `consumer` reads strictly read-only, and `W(producer) intersect W(consumer) == empty` on non-Flash `emulated_antigravity` workers.

## Pillar 3: Split Publicity & External-Contact Gate

Apply two distinct permission regimes keyed by `t3_watch_ledger.py classify` (`publicity_gate`):

- **Existing user threads (`priority_existing`, `active_existing`, `consolidated_watcher`) -> `preserve_existing_permissions`:** Keep every permission the operator already granted on that thread intact, including pre-approved `-beta` soak/release gates, GitHub PR watches, and approved external release scopes. Never blanket-revoke push or release rights on pre-existing user threads.
- **Supervisor-spawned overnight threads (`local_spawned`, titled `<repo> · ZERG Mega Cook (Local)`) -> `local_only_hold`:** Enforce a 100% local-only boundary until morning operator approval. Allow local branches/worktrees (`zerg/overnight-mega-cook`), local commits/tags, and local replay (`Autonomy L0`). Block all `git push`, PRs/releases, publishes, live orders, emails, and social posts.

## Pillar 4: Secret-Safe Standalone Git Rollback Baselining

Before launching local overnight waves on unthreaded laptop repositories, scan candidate roots and lock a secret-safe git rollback snapshot:

```bash
python ~/.agents/skills/overnight-watch/scripts/overnight_preflight.py scan-projects \
  --roots ~/Desktop ~/Documents ~/work ~/.t3/projects ~ \
  --max-depth 3 --threads-json <scratch>/threads.json --max-file-mb 25.0 --json

python ~/.agents/skills/overnight-watch/scripts/overnight_preflight.py baseline-git <project_dir> \
  --date YYYYMMDD --tag-prefix backup/pre-overnight --max-file-mb 25.0 --dry-run --json

python ~/.agents/skills/overnight-watch/scripts/overnight_preflight.py baseline-git <project_dir> \
  --date YYYYMMDD --tag-prefix backup/pre-overnight --max-file-mb 25.0 --apply --json
```

1. **Ancestor `~/.git` collision check:** `scan-projects` flags `"parent_git_collision"` whenever `<project_dir>/.git` is absent while `git rev-parse --show-toplevel` resolves to an ancestor directory such as `~/.git`. `baseline-git --apply` runs `git init` inside `<project_dir>` (with local fallback `user.name` / `user.email` when unconfigured) before staging so home-directory files are never touched.
2. **Pre-stage `.gitignore` secret & `> 25 MB` shield:** `baseline-git` merges `.gitignore` rules before `git add` to block `.env*` (keeping `.env.example`/`.sample`/`.template`), keys/certs (`*.pem`, `*.key`, `*.age`, SSH), `*cookies*.json`, `*credentials*.json`, `*storageState*.json`, `.cache*`, `.lake/`, `node_modules/`, and `> 25 MB` blobs, failing closed on staged matches.
3. **Dirty-tree snapshot, idempotent tag & `.lake` protection:** Dirty working trees are committed cleanly and tagged `backup/pre-overnight-YYYYMMDD` idempotently. Never delete active Lean `.lake` caches (`protected_caches_preserved`); rebuilding Mathlib or `FormalConjectures` costs 2-3 GB RAM and 8-10 GB disk.

## Pillar 5: RAM, Virtual Commit, `pagefile.sys` & Disk Admission Guard

Physical `avail_ram_gb` (`memoryAvailableGb`) misses private virtual-commit leaks on Windows, where a single runaway Python worker allocating 23+ GB private commit expands `C:/pagefile.sys` to 49+ GB and drops `free_disk_gb` below 10 GB.

1. **Fast Win32 telemetry & stale watchdog guard:** Run `overnight_preflight.py telemetry` every tick (`GlobalMemoryStatusEx` + `FindFirstFileW` on `C:/pagefile.sys` + `CreateToolhelp32Snapshot` in `< 1s` with `CREATE_NO_WINDOW = 0x08000000`). When `--studio-status` `time` is `> 120s` old, treat watchdog state as `fresh: false` and `effective_level: "tight"`.
2. **Admission, emergency pause & hysteresis (`t3_watch_ledger.py wave-gate`):**
   - **Normal admission (`--prev-paused` omitted):** Requires `avail_ram_gb >= 3.5`, `avail_commit_gb >= 8.0`, `free_disk_gb >= 15.0`, `cpu_pct <= 92.0`, and `active_local_waves < max_local_waves` (`6`).
   - **Emergency pause:** Triggers when `avail_ram_gb < 2.5`, `avail_commit_gb < 5.0`, or `free_disk_gb < 12.0` (`action = "pause_waves_and_inspect_hogs"`, `admit_allowed = false`, `next_paused_state = true`).
   - **Hysteresis recovery (`--prev-paused` passed):** Holds new wave admissions until `avail_ram_gb >= 4.2`, `avail_commit_gb >= 10.0`, `free_disk_gb >= 16.5`, and `cpu_pct <= 85.0`.
3. **Commit-hog & disk recovery boundaries:** Inspect `top_processes` (`pid`, `ppid`, `private_mb`, `working_set_mb`) and command line before stopping a runaway script; never kill mid-write. Reclaim `_cacache` via `npm cache clean --force` and cap scratch at `< 50 MB`. Leave `wsl-crashes`, user files, active `.t3/worktrees`, and active `.lake` caches untouched.
4. **Explicit `--no-ram-cap` (`uncapped` mode):** When the operator removes RAM/worker caps (`"remove ram cap"`, `"no-ram-cap"`, `"uncapped"`), pass `--no-ram-cap` to `telemetry`, `wave-gate`, and `reminder-targets` (`ram_cap_mode: "uncapped"`, `admit_allowed: true`, `per_thread_subagent_cap: null`), logging passive telemetry while keeping `< 12.0 GB` acute disk warnings active.

## Pillar 6: Watcher Consolidation, DND, Settlement & 15-Minute `reminder-targets`

Run `t3_watch_ledger.py classify`, `reminder-targets`, and `settle-plan` before messaging or settling sidebar threads:

1. **Single-block watcher consolidation:** Consolidate periodic external polling into one `consolidated_watcher` (`Watch · Director`). Drain duplicate pollers (`redundant_watcher`: `Watch · Clock`, `Heartbeat clock:`, standalone `clock`/`poller`) via `manage_task` + `unwatch_pull_request`, keeping waiting campaign leads at `settled: true` until a real trigger arrives.
2. **`do_not_disturb` & `mode: "auto"` discipline:** Never message, steer, or auto-settle `pinned` threads, `--dnd-ids`, or study/exam sessions (`Study Exam`, `Exam `, `Tutor`, `Flashcard`, `Practice Quiz`, `LMS Study`; `recommended_send_mode == "do_not_send"`). Always pass `mode: "auto"` (`mode: "steer"` fails whenever `status != "running"`).
3. **Drain turns & run `settle_guard.py` before `settle`:** Never settle while `status == "running"`, `pendingBackgroundTasks` is non-empty, or `thread:subagent:*` is `idle` alone. Run `python ~/.agents/skills/zerg/scripts/settle_guard.py check-settle <thread_id> --json` (`safe_to_settle == true`) + harvest deliverables first; run `audit-settled` periodically.
4. **15-minute `reminder-targets` cron (`*/15 * * * *`):** Arm one supervisor cron, run `t3_watch_ledger.py reminder-targets ... --json` (Step 5), and nudge only active `running` watched threads via `t3_thread_send(mode: "auto")`, skipping `blockedOnThreadWait`, `pendingBackgroundTasks`, DND, snoozed/archived, subagents, watchers, and `completed` threads.

## Pillar 7: 10-Minute Schedule Tick, Skill-Sync Broadcast, Stop-Gate & Morning Ledger

1. **10-minute `schedule` tick & clean handoff:** Retire finished scouts (`manage_subagents(Action: "list")` -> `kill`), arm `schedule(DurationSeconds: 600, TimerCondition: "any", Prompt: "Overnight watch 10m tick...")`, and end the turn with zero `sleep` loops. Kill the 10m timer and any `*/15` cron via `manage_task` at morning handoff.
2. **`v3.6` live skill-sync reload broadcast:** Commit `.git` rollback history in `~/.agents/skills/<skill>` before mirroring across `~/.agents/skills`, `~/.claude/skills`, `~/.codex/skills`, `~/.gemini/config/skills`, and `~/.t3/.../config/skills`, then broadcast reload notices via `t3_thread_list(allProjects: true)` -> `t3_thread_send(mode: "auto")`.
3. **Blind `L5` + `stop-gate` before settling local waves:** Require `verify-deliverable`/`check-prose`/`check-contrast`, a blind `Depth 1` read-only `L5` skeptic (`>= 3` self-oracle probes), `0` defects, `remaining_credible_improvements == []`, and exit `0` from `cook_audit.py stop-gate <goal.json> --require-complete --require-cook-mode --require-exhaustion`.
4. **Deterministic morning ledger (`0.0%` parity drift):**
   ```bash
   python ~/.agents/skills/overnight-watch/scripts/t3_watch_ledger.py morning-table \
     --threads <scratch>/threads.json --all-threads <scratch>/all_threads.json \
     --telemetry-json <scratch>/telemetry.json --priority-ids <csv> --supervisor-id <id> \
     --watcher-ids <csv> --dnd-ids <csv> \
     [--sibling-contracts <scratch>/sibling_contracts.json] [--topology-overrides <id=topology,...>] \
     --metrics-out <scratch>/morning_metrics.json --output <scratch>/morning_ledger.md --json
   python ~/.agents/skills/relentless-goal/scripts/cook_audit.py render-table <scratch>/morning_metrics.json -o <scratch>/summary_table.md
   python ~/.agents/skills/relentless-goal/scripts/cook_audit.py check-table-parity <handoff.md> <scratch>/morning_metrics.json
   python ~/.agents/skills/relentless-goal/scripts/cook_audit.py check-prose <handoff.md>
   ```

Read [references/swarm-topologies-and-workflows.md](references/swarm-topologies-and-workflows.md) for topology routing, `--sibling-contracts`, `Depth 1 -> Depth 2` templates, `reminder-targets`, and `run_workflow` scripts. Read [references/t3-mcp-and-pitfalls.md](references/t3-mcp-and-pitfalls.md) for MCP schemas and commit-hog playbooks, and [references/morning-handoff-template.md](references/morning-handoff-template.md) for the morning report template.

## Always-On Host Supervision Profile (Optional Overrides)

When running on a dedicated always-on T3 host under your coordinator workspace `AGENTS.md`, apply these host-specific overrides while keeping the full overnight morning report active:

- **Silent ticks vs mandatory morning report:** Routine daytime supervision stays silent (`schedule_task`: **30m** default, **2h** lazy, **10m**/**15m** high-priority). **Overnight-watch sessions always generate the full morning report** (`morning-table`, `render-table`, `check-table-parity`, `check-prose`, [morning-handoff-template.md](references/morning-handoff-template.md)).
- **Watchdog & host telemetry:** Read your local watchdog `status.json` (`timestamp`, `pressure_band`, `new_spawns_allowed`, `connector.sso_reauth_needed`) and `python -B control_plane/boss_ctl.py status --json` (system drive >= `10 GB` floor; critical disk `< 12.0 GB`, commit `< 5.0 GB`).
- **Model routing & thread-owned closeout:** Default `gemini-4-neon`; reserve `gemini-4-carbon` for complex/L5/`thermos` inside each project thread; `gemini-4-hydrogen` for fast/simple; ban `*flash*`/`flash_lite`. Omit `target.options` when your local `emulated_antigravity` connector rejects options.
- **Protected threads, auto-snooze & `thread-collab`:** Protect course codes (`\b(CHM|CHEM|MA|MATH|PHYS|ENG|ENGR|COM|CS|ECE|ME|STAT|BIOL|BIO)\s*\d{3,4}[A-Z]?\b`), coursework/midterm, `snoozed`, `archived`, `plan`, and `auto_settle_disabled`. Auto-snooze utility/timer threads (`9999-12-31T23:59:59.000Z`). Use `thread-collab` (`sibling_digest.py --current-thread <id> --json`, `mode: "queue"` handoffs).
- **Connector auth guard:** Never restart-loop the local connector proxy on `signed_out`; notify the operator to complete re-authentication in the visible UI instead.

## Rationalization Counter-Table

| Excuse | Reality |
| --- | --- |
| "I'll delegate `t3_thread_list` and `t3_thread_send` to a scout subagent." | Subagents lack the parent's `t3-code` MCP server. Execute every `t3_*` call in the parent turn. |
| "`flash_lite` is fine for quick scouts or `run_workflow` helpers at 4 AM." | All `*flash*` and `flash_lite` models are banned across every role (`[FORBIDDEN_FLASH_MODEL]`). Use `gemini-4-neon` (`xhigh`) by default, `gemini-4-carbon` (`high`) for complex/L5, `gemini-4-hydrogen` (`xhigh`) for fast/simple, or `model="inherit"`. |
| "Every 15 minutes I'll nudge every unsettled chat so nothing idles." | Unfiltered nudges break `blockedOnThreadWait` and `pendingBackgroundTasks` reactive waits, wake `completed` waves, or hit DND study threads. Filter strictly via `t3_watch_ledger.py reminder-targets`. |
| "Both paired threads can write shared schemas into the same repo folder." | Overlapping cross-thread writes corrupt git state. Enforce `--sibling-contracts`: `producer` writes `shared_export_dir`, `consumer` reads read-only, `W(producer) intersect W(consumer) == empty`. |
| "To play it safe overnight, I'll block pushes and releases on every open thread." | Blanket holds break pre-approved soak/release gates. Keep `preserve_existing_permissions` on existing threads and `local_only_hold` on `local_spawned` threads. |
| "`git status` worked in the folder, so I can `git add -A` without `baseline-git`." | Missing `<project>/.git` above an ancestor `~/.git` stages home-directory secrets and huge blobs. Always run `baseline-git --apply`. |
| "`t3_environment_read` shows 3.8 GB free RAM, so launching 3 more waves is safe." | Physical RAM hides 23+ GB private commit leaks and 49+ GB `pagefile.sys` growth. Gate waves with `overnight_preflight.py telemetry` and `wave-gate`. |
| "This subagent or local wave looks done; I'll call `settle` right away." | Drain `running` turns and `pendingBackgroundTasks` first (`can_settle_now == true`), run `settle_guard.py check-settle <thread_id> --json` (`safe_to_settle == true`) + harvest deliverables, and require blind `L5` + `stop-gate` exit `0` on `local_spawned` waves. |

## Red Flags - Stop and Correct Immediately

- Never call `t3_*` tools inside a subagent, never pass forbidden `*flash*` / `flash_lite` / `gemini-auto` models anywhere, and never spawn `Depth 3` grandchildren inside a `Depth 2` worker.
- Broadcasting 15-minute reminders without `t3_watch_ledger.py reminder-targets`, messaging `blockedOnThreadWait` / `pendingBackgroundTasks` / `do_not_disturb` / `completed` threads, or passing `mode: "steer"` when `status != "running"`.
- Allowing overlapping sibling writes (`W(producer) intersect W(consumer) != empty`), shattering a coupled `rho_x >= 0.35` pipeline across disjoint writers instead of `scout_synth` / `tournament`, or funneling disjoint modules through `1` worker.
- Staging git snapshots without `overnight_preflight.py baseline-git` (`~/.git` collision guard, `.env*`/`*.key`/`> 25 MB` shield, `backup/pre-overnight-YYYYMMDD` tag) or deleting `.lake` / `wsl-crashes`.
- Bypassing `telemetry` + `wave-gate` headroom/hysteresis in gated mode (or ignoring `< 12.0 GB` acute disk warnings under `--no-ram-cap`), polling with `sleep`, settling local waves before `stop-gate` exits `0`, or hand-typing morning tables.
