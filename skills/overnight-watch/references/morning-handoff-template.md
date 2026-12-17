# Morning Handoff Ledger & Deterministic Report Template

Use this workflow and template when closing out an `overnight-watch` session or writing the operator's morning handoff artifact.

## 1. Deterministic Closeout Sequence

Never type summary counts or telemetry numbers by hand. Generate the JSON metrics ledger first (including `--sibling-contracts` and `--topology-overrides` when active), render the summary table deterministically, and prove `0.0%` table parity plus clean prose before presenting the report:

```bash
python ~/.agents/skills/overnight-watch/scripts/overnight_preflight.py telemetry \
  --studio-status ~/work/watchdog/status.json --drive C:/ --top 10 \
  --min-ram-gb 3.5 --min-commit-gb 8.0 --min-disk-gb 15.0 [--no-ram-cap] --json > <scratch>/morning_telemetry.json

python ~/.agents/skills/overnight-watch/scripts/t3_watch_ledger.py morning-table \
  --threads <scratch>/threads.json --all-threads <scratch>/all_threads.json \
  --telemetry-json <scratch>/morning_telemetry.json \
  --priority-ids thr-1001,thr-1002 --supervisor-id <id> \
  --watcher-ids <csv> --dnd-ids <csv> \
  [--sibling-contracts <scratch>/sibling_contracts.json] \
  [--topology-overrides <id=topology,...>] \
  --metrics-out <scratch>/morning_metrics.json \
  --output <scratch>/morning_ledger.md --json

python ~/.agents/skills/relentless-goal/scripts/cook_audit.py render-table \
  <scratch>/morning_metrics.json -o <scratch>/summary_table.md

python ~/.agents/skills/relentless-goal/scripts/cook_audit.py check-table-parity \
  <handoff.md> <scratch>/morning_metrics.json

python ~/.agents/skills/relentless-goal/scripts/cook_audit.py check-prose <handoff.md>
```

Before ending the overnight watch session:
1. Call `manage_task(Action: "list")` and `kill` every active supervisor timer and cron, including both the 10-minute `schedule` tick timer (`DurationSeconds: 600`) and any standing 15-minute Mega-Swarm reminder cron (`CronExpression: "*/15 * * * *"`), so ticks and broadcasts stop firing after handoff.
2. Call `manage_subagents(Action: "list")` and `kill` any finished direct helper subagents after saving their scratch outputs.

## 2. `morning_metrics.json` Keys & Parity Formatting Rules

`t3_watch_ledger.py morning-table` writes a flat numeric dictionary to `--metrics-out` with these exact keys:

| Metric Key | Meaning |
| --- | --- |
| `total_unsettled_threads` | Unsettled threads remaining in the T3 sidebar at handoff |
| `priority_existing_threads` | Unsettled `priority_existing` threads (`preserve_existing_permissions`) |
| `active_existing_threads` | Unsettled `active_existing` work threads (`preserve_existing_permissions`) |
| `local_spawned_threads` | Unsettled `local_spawned` overnight waves (`local_only_hold`) |
| `do_not_disturb_threads` | Untouched `do_not_disturb` study/exam/pinned sessions |
| `redundant_watcher_threads` | Remaining unsettled duplicate watcher threads (`0` target after drain) |
| `settleable_subagents` | Remaining unsettled idle/completed subagent threads (`0` target) |
| `running_subagents` | Subagents still actively `running` at handoff |
| `avail_ram_gb` | Available physical RAM in GB (when `--telemetry-json` is passed) |
| `avail_commit_gb` | Available Windows commit charge in GB (when `--telemetry-json` is passed) |
| `free_disk_gb` | Free system drive space in GB (when `--telemetry-json` is passed) |

**Strict `check-table-parity` rules:**
- Keep exactly one bare number per `Value` cell in the `| Metric | Value | Notes |` summary table, matching every numeric key emitted into `morning_metrics.json`. Put units (`GB`, `threads`), thresholds (`>= 3.5 GB`), and before/after context inside the `Notes` column.
- Escape every literal pipe character inside thread titles as `\|` (`t3_watch_ledger.py morning-table` escapes titles automatically) so Markdown columns never shift.
- Keep prose plain, direct, and free of em-dashes, negative parallelisms, banned AI vocabulary, and local OS username paths (`~/...` only).

## 3. Morning Handoff Markdown Template

Adapt the structure below, splicing in the exact `| Metric | Value | Notes |` rows produced by `morning-table` or `cook_audit.py render-table`:

```markdown
# Overnight Watch Morning Handoff (YYYY-MM-DD)

Supervised `<N>` T3 ticks (and `<M>` 15-minute `reminder-targets` passes) from `<start-UTC>` to `<end-UTC>`. Active waves ran matched `recommended_topology` workflows on `emulated_antigravity` (zero Flash), paired threads exchanged read-only artifacts via `--sibling-contracts`, existing threads kept pre-approved permissions, newly spawned local waves stayed under `backup/pre-overnight-YYYYMMDD` rollback tags, duplicate watchers consolidated into `Watch · Director`, and `<dnd-count>` `do_not_disturb` study/pinned threads stayed untouched.

## 1. Morning Telemetry & Sidebar Metrics

| Metric | Value | Notes |
| --- | --- | --- |
| total_unsettled_threads | 14 | Active work, priority, consolidated watcher, and DND threads |
| priority_existing_threads | 2 | Pre-approved permissions preserved |
| active_existing_threads | 5 | Pre-approved permissions preserved |
| local_spawned_threads | 4 | Held local-only until operator review |
| do_not_disturb_threads | 2 | Zero messages sent; zero state changes |
| redundant_watcher_threads | 0 | Drained and settled into single consolidated watcher |
| settleable_subagents | 0 | All finished subagent threads settled |
| running_subagents | 1 | Active child worker finishing current slice |
| avail_ram_gb | 5.4 | Gate threshold >= 3.5 GB (or uncapped --no-ram-cap) |
| avail_commit_gb | 21.8 | Gate threshold >= 8.0 GB |
| free_disk_gb | 24.3 | Gate threshold >= 15.0 GB |

## 2. Priority & Existing Work Threads (`preserve_existing_permissions`)

| Thread | ID Prefix | Status | Topology | Overnight Progress & Verified Proof | Held or Open Gate |
| --- | --- | --- | --- | --- | --- |
| `<title \| escaped>` | `thr-1001` | `running` | `scout_synth` | `<scouts + cohesive writer, commits, tests>` | `<soak gate or PR check>` |
| `<title \| escaped>` | `thr-1002` | `idle` | `scout_synth` | `<v3.6 skill sync + 5-root mirror + reload broadcast>` | `<next operator decision>` |

## 3. Newly Spawned Local Zerg Waves (`local_only_hold`)

Every repo below has an isolated branch/worktree and an idempotent rollback tag created via `overnight_preflight.py baseline-git --apply`. Zero pushes, PRs, releases, live orders, or outbound messages ran.

| Repo | Thread Prefix | Topology | Branch & HEAD | Rollback Tag | Verification (`L5` & `stop-gate`) | Rollback Command |
| --- | --- | --- | --- | --- | --- | --- |
| `~/projects/<repo-a>` | `wave-1001` | `hierarchical_subswarm` | `zerg/overnight-mega-cook` (`<sha>`) | `backup/pre-overnight-YYYYMMDD` | `Depth 1 -> Depth 2` + `16` pytest + blind `L5` PASS + `stop-gate` exit `0` | `git -C ~/projects/<repo-a> reset --hard backup/pre-overnight-YYYYMMDD` |
| `~/projects/<repo-b>` | `wave-1002` | `run_workflow_pipeline` | `zerg/overnight-mega-cook` (`<sha>`) | `backup/pre-overnight-YYYYMMDD` | `14/14` unit + E2E + blind `L5` in progress | `git -C ~/projects/<repo-b> reset --hard backup/pre-overnight-YYYYMMDD` |

## 4. Cross-Thread Sibling Contracts, 15m Reminders, Watchers & DND

| Producer (`read_write_export`) | Consumer (`read_only_import`) | `shared_export_dir` & Batch SHA | Disjoint Write Proof |
| --- | --- | --- | --- |
| `prod0001` (`~/mesh-exporter`) | `cons0001` (`~/work/3d-sandbox-game`) | `~/exports/mesh_shared` (`<sha>`) | `W(producer) intersect W(consumer) == empty` |

- **15-minute `reminder-targets` discipline:** Sent topology-aware Mega-Swarm / Swarms-Inside-Swarms nudges only to active `running` work threads; skipped `blockedOnThreadWait`, reactive `pendingBackgroundTasks`, `do_not_disturb`, subagents, watchers, and `stop-gate`-verified `completed` threads. Killed both the 10m timer and `*/15 * * * *` cron at closeout.
- **Single-block consolidated watcher & settled sidebar (`<count>` settled):** `Watch · Director` (`dir0001`) owns the 30-minute external status, open PR, and cooldown checks; settled `<comma-separated prefixes and roles>`; untouched `do_not_disturb`: `<thread prefixes/titles>`.

## 5. Machine Incidents & Untouched Artifacts for Operator Review

- **Commit / `pagefile.sys` events:** `<PID, private_mb, root cause, recovery delta, or 'None'>`.
- **Safe cache cleanup:** `<e.g., npm cache clean --force reclaimed 6.93 GB; or 'None'>`.
- **Left untouched on disk:** `<e.g., ~/AppData/Local/Temp/wsl-crashes (50.3 GB, 55h-old WSL crash dumps left for your review), active .lake caches>`.

## 6. Decisions Waiting on You

1. **Promote or roll back local waves:** Review diffs (`git -C <repo> log backup/pre-overnight-YYYYMMDD..HEAD`) and approve `git push` / merge per repo.
2. **Pending external gates:** `<any held release tag, PR merge, outbound draft, or large temp-dir cleanup>`.
```
