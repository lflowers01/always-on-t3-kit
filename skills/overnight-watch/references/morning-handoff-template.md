# Morning Handoff Ledger & 60-Second Action-First Template

Use this closeout sequence and template at `08:30` (or whenever closing an `overnight-watch` session) so the operator can scan decisions, verified deliverables, and incidents in under 60 seconds.

**Omit empty sections:** If a section has zero items (for example, zero decisions waiting or zero incidents), omit that section completely instead of printing placeholder rows.

## 1. Deterministic Closeout Sequence

Never type counts or telemetry numbers by hand, and never hand-write morning HTML. Generate the metrics JSON, render the summary table deterministically, prove `0.0%` parity drift and clean prose, and generate the self-contained `.html` report via `t3_watch_ledger.py morning-html` before sending the report:

```bash
python ~/.agents/skills/overnight-watch/scripts/overnight_preflight.py telemetry \
  --drive C:/ --top 10 --min-ram-gb 3.5 --min-commit-gb 8.0 --min-disk-gb 15.0 \
  [--no-ram-cap] --json > <scratch>/morning_telemetry.json

python ~/.agents/skills/overnight-watch/scripts/t3_watch_ledger.py morning-table \
  --threads <scratch>/threads.json --all-threads <scratch>/all_threads.json \
  --telemetry-json <scratch>/morning_telemetry.json \
  --supervisor-id <id> --watcher-ids <csv> --dnd-ids <csv> \
  [--priority-ids <csv>] [--sibling-contracts <scratch>/sibling_contracts.json] \
  [--topology-overrides <id=topology,...>] \
  --metrics-out <scratch>/morning_metrics.json \
  --output <scratch>/morning_ledger.md --json

python ~/.agents/skills/relentless-goal/scripts/cook_audit.py render-table \
  <scratch>/morning_metrics.json -o <scratch>/summary_table.md

python ~/.agents/skills/relentless-goal/scripts/cook_audit.py check-table-parity \
  <handoff.md> <scratch>/morning_metrics.json

python ~/.agents/skills/relentless-goal/scripts/cook_audit.py check-prose <handoff.md>

python ~/.agents/skills/overnight-watch/scripts/t3_watch_ledger.py morning-html \
  --markdown <handoff.md> \
  --metrics-json <scratch>/morning_metrics.json \
  --output <handoff.html> --json
```

Before ending the session:
1. Call `manage_task(Action: "list")` and `kill` the standing 15-minute supervisor `schedule` task so ticks stop firing after handoff.
2. Call `manage_subagents(Action: "list")` and `kill` any finished direct helper subagents after harvesting their scratch outputs.

## 2. `morning_metrics.json` Parity Rules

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
| `avail_ram_gb` | Available physical RAM in GB |
| `avail_commit_gb` | Available Windows commit charge in GB |
| `free_disk_gb` | Free system drive space in GB |

- Put exactly one bare number per `Value` cell in the telemetry/metrics table matching `morning_metrics.json`; put units and thresholds in `Notes`.
- Escape every literal pipe character inside thread titles as `\|` so Markdown columns never shift.
- Keep prose plain, direct, and free of em-dashes, negative parallelisms, banned AI vocabulary, and local OS username paths (`~/...` only).

## 3. 60-Second Action-First Morning Report Template

Follow this exact section order and **omit any section with zero items**:

```markdown
# Overnight Watch Morning Report (YYYY-MM-DD)

**Status:** `<GREEN | YELLOW | RED>` | `<ticks>` ticks (`22:00-08:00`) | `<deliverables>` verified | `<decisions>` waiting on you | `<blocked>` blocked | `<p0_count>` P0 alerts | `<dnd_count>` DND untouched

## 1. Decisions Waiting on You

- **[Thread Title](t3-thread://v2/<project-id>/<thread-id>):** `<1-line issue or gate>`. **Recommendation:** `<concrete action to take>`.
- **[Thread Title](t3-thread://v2/<project-id>/<thread-id>):** `<non-critical Stage 7 warning or merge/push approval>`. **Recommendation:** `<concrete action to take>`.

## 2. Verified Deliverables

| Thread | Commit / Receipt (`verify-receipt`) | Verification & Rollback |
| --- | --- | --- |
| [Thread Title](t3-thread://v2/<project-id>/<thread-id>) | `<short-sha>` (`verify-receipt: PASS`) | `<test counts>`, Stage 7 `gemini-4-carbon` L5 + `pstack thermos` clean on `HEAD`, `stop-gate` exit `0` |
| [Thread Title](t3-thread://v2/<project-id>/<thread-id>) | `<short-sha>` (`verify-receipt: PASS`) | Held local-only (`backup/pre-overnight-YYYYMMDD`), ready for review |

## 3. Blocked / Incidents

- **Tripped Circuit Breaker (`BLOCKED_FOR_MORNING`):** [Thread Title](t3-thread://v2/<project-id>/<thread-id>) tripped `OPEN` after `3/3` nudges with zero progress (`<reason>`). Next step: `<concrete unblock action>`.
- **Git Clash (`check-clashes`):** `<repo-path>` touched by [Thread A](t3-thread://v2/<project-id>/<thread-a>) and [Thread B](t3-thread://v2/<project-id>/<thread-b>) on `<overlapping files>`.
- **P0 Alerts Fired:** `<timestamp> <trigger> (ntfy + email sent to operator@example.com; current state: recovered | still open)>`.

## 4. Telemetry & Sidebar Footer

| Metric | Value | Notes |
| --- | --- | --- |
| total_unsettled_threads | 8 | Active work, priority, consolidated watcher, and DND threads |
| priority_existing_threads | 2 | Pre-approved permissions preserved |
| active_existing_threads | 4 | Pre-approved permissions preserved |
| local_spawned_threads | 0 | Default `--no-new-projects` on `always-on-host` |
| do_not_disturb_threads | 2 | Zero messages sent; zero state changes |
| redundant_watcher_threads | 0 | Drained and settled |
| settleable_subagents | 0 | All finished subagents verified and settled |
| running_subagents | 0 | Active child workers |
| avail_ram_gb | 12.4 | Gate threshold >= 3.5 GB |
| avail_commit_gb | 24.8 | Gate threshold >= 8.0 GB |
| free_disk_gb | 38.2 | Gate threshold >= 15.0 GB |
```
