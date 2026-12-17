# T3 MCP Mechanics, CLI Contracts, and Overnight Pitfalls

Operational reference for `overnight-watch`. Load this file when wiring parent `t3-code` MCP calls, interpreting `overnight_preflight.py` or `t3_watch_ledger.py` JSON outputs (`classify`, `reminder-targets`, `settle-plan`, `wave-gate`, `morning-table`), or recovering from Windows virtual-commit and disk incidents.

## 1. Parent-Only `t3-code` MCP vs `emulated_antigravity` Subagents

The `t3-code` MCP server attaches exclusively to the top-level parent T3 thread. Child workers launched via `invoke_subagent` or `run_workflow` do not inherit `t3_*` tools.

| Operation | Owner | Exact Tool or Script | Guardrail |
| --- | --- | --- | --- |
| List workspace and global threads | Parent only | `t3_thread_list` (`allProjects: true`) | Save raw JSON to `<artifactDir>/scratch/all_threads.json` |
| Read recent thread progress | Parent only | `t3_thread_read` (`limit: 3..5`) | Read short tails and `goal.json`; skip full transcript dumps |
| Send wake-ups, 15m topology nudges, sibling contracts, or skill reloads | Parent only | `t3_thread_send` (`mode: "auto"`) | Filter 15m nudges via `reminder-targets`; never send to `do_not_disturb`; never use `mode: "steer"` unless `status == "running"` |
| Register unthreaded repo and spawn local wave | Parent only | `t3_project_register` -> `t3_thread_create` | Run `baseline-git --apply`, `classify` (`recommended_topology`), and `wave-gate` before spawning |
| Settle drained duplicate watchers or subagents | Parent only | `settle_guard.py check-settle` -> `t3_thread_organize` (`action: "settle"`) | Require `can_settle_now == true`, `safe_to_settle == true` (`statev2.sqlite` + `:48765/health`), and harvested deliverables; never settle `thread:subagent:*` on `idle` alone |
| Read T3 host CPU/RAM/disk snapshot | Parent only | `t3_environment_read` | Pair with `overnight_preflight.py telemetry` to catch private commit hogs |
| Repo scans, `Depth 1 -> Depth 2` sub-swarms, workflows, tests, and blind `L5` | `emulated_antigravity` worker | `invoke_subagent` (`Model: "inherit"` or `"pro"`) or `run_workflow` (`model="inherit"`) | Never use forbidden `*flash*` / `flash_lite`; `W(child) subseteq W(parent)`; `Depth 2` leaf workers spawn zero children |

### Model Lock, Scratch Boundaries, and Subprocess Hygiene

- **Allowed `emulated_antigravity` models:** Default to `gemini-4-neon` (`xhigh` where supported; omit `target.options` on local `emulated_antigravity` if unsupported), reserve `gemini-4-carbon` (`high` only; `"low"`, `"medium"`, and `"xhigh"` disallowed for L5/`stop-gate`) for complex/precision/L5/`thermos` work, and use `gemini-4-hydrogen` (`xhigh`) for fast/simple tasks. Block every `*flash*`, `flash_lite`, and `gemini-auto` model on every role (`[FORBIDDEN_FLASH_MODEL]`), and never route swarm workers to metered `claudeAgent`, `codex`, `opencode`, or `cursor`.
- **Cross-conversation `<appDataDir>/brain/` write scope:** Subagents can `read_file` parent or supervisor scratch files directly, while `write_file` under `<appDataDir>/brain/` is scoped to each worker's own `<appDataDir>/brain/<own-conversation-id>/scratch/`. Have workers write scratch outputs inside their own sanctioned `brain/<own-conversation-id>/scratch/` directory and return the exact file paths in `< 1,000`-char `send_message` summaries so the parent reads or stages them cleanly.
- **Windows subprocess execution:** Interactive `pwsh` user profiles add 15s+ startup latency per call. In Python scripts, invoke `git`, `python`, or `tasklist /FO CSV /NH` directly with `creationflags=(0x08000000 if os.name == "nt" else 0)` (`CREATE_NO_WINDOW`), use Win32 `ctypes` for memory and process snapshots, and put multi-line Python logic in scratch `.py` scripts rather than `> 3`-statement `python -c` strings.

## 2. Classification, Topology Overrides, 15m `reminder-targets` & Settlement

Run `classify`, `reminder-targets`, and `settle-plan` on exported thread snapshots:

```bash
python ~/.agents/skills/overnight-watch/scripts/t3_watch_ledger.py classify \
  --threads <scratch>/threads.json --all-threads <scratch>/all_threads.json \
  --priority-ids thr-1001,thr-1002 --supervisor-id <id> \
  --watcher-ids <csv> --dnd-ids <csv> \
  --sibling-contracts <scratch>/sibling_contracts.json \
  --topology-overrides thr-1001=scout_synth,cons0001=tournament --json

python ~/.agents/skills/overnight-watch/scripts/t3_watch_ledger.py reminder-targets \
  --threads <scratch>/threads.json --all-threads <scratch>/all_threads.json \
  --priority-ids thr-1001,thr-1002 --supervisor-id <id> \
  --watcher-ids <csv> --dnd-ids <csv> \
  --verified-complete-ids <csv> \
  --sibling-contracts <scratch>/sibling_contracts.json \
  --topology-overrides thr-1001=scout_synth,cons0001=tournament [--no-ram-cap] --json

python ~/.agents/skills/overnight-watch/scripts/t3_watch_ledger.py settle-plan \
  --threads <scratch>/threads.json --all-threads <scratch>/all_threads.json \
  --priority-ids thr-1001,thr-1002 --supervisor-id <id> \
  --watcher-ids <csv> --dnd-ids <csv> --json
```

`t3_watch_ledger.py` accepts raw `{"threads": [...]}`, step-wrapped `{"output": "{\"threads\": ...}"}`, or plain `[...]` lists, assigns 9 deterministic categories, attaches `recommended_topology` (`scout_synth`, `dag_swarm`, `tournament`, `synthesis_studio`, `hierarchical_subswarm`, `run_workflow_pipeline`, overridable via `--topology-overrides`), and annotates paired `--sibling-contracts`:

| `category` | Match Rule | `publicity_gate` | `recommended_send_mode` | Auto-Settle? |
| --- | --- | --- | --- | --- |
| `supervisor_self` | Matches `--supervisor-id`, `currentThreadId`, or title `Overnight T3 Thread Supervision` / `Overnight Watch` | `preserve_existing_permissions` | `auto` | Never while supervising |
| `consolidated_watcher` | Matches `--watcher-ids` or title `Watch · Director` | `preserve_existing_permissions` | `auto` | Settles itself after each 30m pass |
| `do_not_disturb` | Matches `--dnd-ids`, `pinned == true` (non-supervisor), or study/exam titles (`Study Exam`, `Exam `, `Tutor`, `Flashcard`, `Practice Quiz`, `LMS Study`) | `read_only_do_not_disturb` | `do_not_send` (`steer_allowed: false`) | Never |
| `redundant_watcher` | Duplicate clock/poller threads (`Watch · Clock`, `Heartbeat clock:`, standalone `clock`/`poller` outside `consolidated_watcher`) | `preserve_existing_permissions` | `auto` | Yes, once drained |
| `settleable_subagent` | `relationshipToParent == "subagent"` or `thread:subagent:*` / `thread:delegated-task:*` with `settled == false` and `status` in `{"idle", "completed", "stopped", "failed", "cancelled", "done"}` | `preserve_existing_permissions` | `auto` | Yes, after `settle_guard.py check-settle` + harvest |
| `running_subagent` | Subagent with `status == "running"` | `preserve_existing_permissions` | `auto` | Wait to finish |
| `priority_existing` | Matches `--priority-ids` (exact or prefix; empty by default) | `preserve_existing_permissions` | `auto` | Never auto-settle active work |
| `local_spawned` | `createdBy == "agent"` and title containing `(Local)` or `ZERG Mega Cook` (excluding `(Public)` or `Open problem`) | `local_only_hold` | `auto` | Only after `L5` + `stop-gate` exit `0` |
| `active_existing` | Remaining top-level user/work threads | `preserve_existing_permissions` | `auto` | Only when verified complete |

### `reminder-targets` Skip Discipline, `settle_blocker` Codes & Scheduled Waiting

- **15-minute `reminder-targets` gating (`*/15 * * * *`):** Broadcast topology-aware Mega-Swarm / Swarms-Inside-Swarms nudges via `t3_thread_send(mode: "auto")` ONLY to threads returned in `targets` (`status == "running"` watched work threads). Automatically skip `waiting`-on-delegate threads (`blockedOnThreadWait`), reactive `pendingBackgroundTasks` waits, `do_not_disturb` / live interactive study threads, subagents, control-plane watchers (`supervisor_self`, `consolidated_watcher`, `redundant_watcher`), `stop-gate`-verified `completed` threads (`--verified-complete-ids`), and overlapping sibling write sets.
- **`can_settle_now` predicate, `settle_guard.py` gate & `settle_blocker` codes:** `not settled and status != "running" and len(pendingBackgroundTasks) == 0 and category in {"redundant_watcher", "settleable_subagent"}`. Before calling `t3_thread_organize(action: "settle")` on any thread or `thread:subagent:*`, run `python ~/.agents/skills/zerg/scripts/settle_guard.py check-settle <thread_id> --json` (and periodic `audit-settled`) to verify `safe_to_settle == true` against `statev2.sqlite` (`mode=ro`) and `:48765/health` (guards `[NATIVE_SUBAGENT_IDLE_ILLUSION]`, `[OPEN_SUBAGENT_PROJECTION]`, `[CONNECTOR_STREAM_INFLIGHT]`, `[CONNECTOR_INTERSTEP_TOOL_CALL_ACTIVE]`, `[SETTLE_QUIESCENCE_WINDOW]`). Exact `t3_watch_ledger.py` `settle_blocker` values: `"running_turn_must_stop_or_complete_first"`, `"do_not_disturb_protected"`, `"already_settled"`, `"pending_background_tasks"`, `"supervisor_or_consolidated_watcher"`, `"active_work_thread"`.
- **Drain sequence for `redundant_watcher`:** Finish the active turn, cancel standing in-thread timers via `manage_task`, call `unwatch_pull_request` on watched GitHub PRs, confirm `status != "running"` and `pendingBackgroundTasks == []`, then call `t3_thread_organize(action: "settle")`.
- **Scheduled waiting vs genuine stalls:** Under Single-Block Consolidated Watch, `Watch · Director` polls external status checks, open PRs, and post-cooldown slots in one 30-minute pass while waiting leads sit at `settled: true` with `0` timers. Never wake a `settled: true` waiting campaign without a real event; only send stall-recovery prompts to non-settled threads stalled `>= 30` minutes with no pending user question.

## 3. Standalone Git Rollback Baselining & `.lake` Protection

Preview every repository with `--dry-run` (default, mutates zero files) before running `--apply`:

```bash
python ~/.agents/skills/overnight-watch/scripts/overnight_preflight.py baseline-git <project_dir> \
  --date 20261215 --tag-prefix backup/pre-overnight --max-file-mb 25.0 --dry-run --json

python ~/.agents/skills/overnight-watch/scripts/overnight_preflight.py baseline-git <project_dir> \
  --date 20261215 --tag-prefix backup/pre-overnight --max-file-mb 25.0 --apply --json
```

1. **`scan-projects` & `parent_git_collision`:** `scan-projects` skips `.git`, `node_modules`, `.lake`, `.venv`, `venv`, `__pycache__`, `AppData`, `.t3/worktrees`, and `$Recycle.Bin`, setting `git_state` to `"standalone_git"`, `"parent_git_collision"`, or `"unversioned"`. When `<project_dir>/.git` is absent above `~/.git`, `baseline-git --apply` runs `git init` inside `<project_dir>` first (with local fallback `user.name` / `user.email` if unset) so staging never touches home-directory files.
2. **Secret & oversize `.gitignore` shield:** Before `git add -A`, `baseline-git` merges `.gitignore` rules blocking `.env`, `.env.*` (keeping `.env.example`, `.env.sample`, `.env.template`), `*.pem`, `*.key`, `*.p12`, `*.pfx`, `*.jks`, `*cookies*.json`, `*credentials*.json`, `.cache`, `.cache*`, `id_rsa`, `id_ed25519`, `.lake/`, `__pycache__/`, `.pytest_cache/`, `*.pyc`, `node_modules/`, and exact relative paths of any file `> max_file_mb` (`25.0` MB), then audits `git diff --cached --name-only` and fails closed (`safety_verified: false`) on any forbidden match.
3. **Lean `.lake` cache discipline:** Keep `.lake/` caches intact (`protected_caches_preserved`). Across the machine, gate concurrent Lean/Lake builds (8 GB build-tree commit cap, 5.5 GB per-process cap, `>= 3 GB` free RAM).

## 4. Windows Commit, `pagefile.sys`, Hysteresis & Disk Recovery

Gate every local wave through `telemetry` + `wave-gate`:

```bash
python ~/.agents/skills/overnight-watch/scripts/overnight_preflight.py telemetry \
  --studio-status ~/work/watchdog/status.json --drive C:/ --top 10 \
  --min-ram-gb 3.5 --min-commit-gb 8.0 --min-disk-gb 15.0 [--no-ram-cap] --json > <scratch>/telemetry.json

python ~/.agents/skills/overnight-watch/scripts/t3_watch_ledger.py wave-gate \
  --telemetry-json <scratch>/telemetry.json --cpu-pct 78.0 \
  --active-local-waves 4 --max-local-waves 6 [--no-ram-cap] --json
```

| `wave-gate` Regime | Condition | Output |
| --- | --- | --- |
| **Emergency pause** | `avail_ram_gb < 2.5` or `avail_commit_gb < 5.0` or `free_disk_gb < 12.0` | `action: "pause_waves_and_inspect_hogs"`, `admit_allowed: false`, `next_paused_state: true` |
| **Normal admission** (`--prev-paused` false) | `avail_ram_gb >= 3.5`, `avail_commit_gb >= 8.0`, `free_disk_gb >= 15.0`, `cpu_pct <= 92.0`, `active_local_waves < max_local_waves` | `admit_allowed: true`, `admit_slots: max_local_waves - active_local_waves`, `next_paused_state: false` |
| **Hysteresis recovery** (`--prev-paused` true) | Requires `avail_ram_gb >= 4.2`, `avail_commit_gb >= 10.0`, `free_disk_gb >= 16.5`, `cpu_pct <= 85.0` | Holds `next_paused_state: true` until all 4 recovery marks clear simultaneously |
| **Uncapped swarm mode** (`--no-ram-cap` or `telemetry.ram_cap_mode == "uncapped"`) | Explicit operator uncapped directive (`"remove ram cap"`, `"as many agents as it wants"`) | `ram_cap_mode: "uncapped"`, `action: "uncapped_admit_all"`, `admit_allowed: true`, `next_paused_state: false`, `per_thread_subagent_cap: null` (passive telemetry + acute disk `< 12.0 GB` warning) |

- **Commit-hog & disk recovery:** Inspect `telemetry.json` `pagefile_gb` and `top_processes` (`private_mb`, `working_set_mb`) plus command line and parent PID before stopping a runaway worker. Reclaim multi-GB npm tarballs via `npm cache clean --force`; never delete `AppData/Local/Temp/wsl-crashes`, user files, active `.t3/worktrees`, or active `.lake` directories.

## 5. `--sibling-contracts`, `v3.6` 5-Root Skill Sync & `L5` Closeout

1. **Cross-thread `--sibling-contracts` export discipline:** Track paired threads via `--sibling-contracts <scratch>/sibling_contracts.json` (see [swarm-topologies-and-workflows.md](swarm-topologies-and-workflows.md)): `producer` writes `shared_export_dir` + SHA manifest, `consumer` reads `shared_export_dir` read-only, `W(producer) intersect W(consumer) == empty`, and 100% of workers run on `emulated_antigravity` (`gemini-4-carbon` `high` or `neon` / `hydrogen` `xhigh`, zero Flash).
2. **`v3.6` 5-root live skill sync:** Commit `.git` rollback history in `~/.agents/skills/<skill>` before mirroring into every present skill root (`~/.agents/skills`, `~/.claude/skills`, `~/.codex/skills`, `~/.gemini/config/skills`, `~/.t3/.../config/skills`), then broadcast a reload notice across active non-DND threads via `t3_thread_list(allProjects: true)` -> `t3_thread_send(mode: "auto")`.
3. **Pre-settlement `L5` self-oracle & `stop-gate`:** Require every new `L5` counterexample probe to pass on the unmutated reference baseline first (`[BROKEN_PROBE_SELF_ORACLE_FAIL]` probes are fixed or dropped immediately), require `>= 3` executed `emulated_antigravity` `L5` commands with `unresolved_defects == 0` and `remaining_credible_improvements == []`, verify exit `0` from `python ~/.agents/skills/relentless-goal/scripts/cook_audit.py stop-gate <goal.json> --require-complete --require-cook-mode --require-exhaustion`, run `settle_guard.py check-settle <thread_id> --json`, and only then settle the finished local wave.

## 6. Always-On Host Supervision Profile Overrides

| Dimension | Standalone Overnight Default | Always-On Host (`AGENTS.md`) |
| --- | --- | --- |
| Cadence & morning report | 10m `schedule` tick + `*/15` broadcast cron + deterministic morning report | Routine daytime supervision stays silent (`30m` default / `2h` lazy / `10m`-`15m` high-priority; no daily briefs); **overnight-watch sessions always generate the full deterministic morning report** (`morning-table`, `render-table`, `check-table-parity`, `check-prose`, `morning-handoff-template.md`) |
| Watchdog telemetry | `--studio-status <path>` | Local watchdog `status.json` + `boss_ctl.py status --json` (system drive >= `10 GB` floor, critical `< 12.0 GB`, commit `< 5.0 GB`) |
| Model routing | `gemini-4-neon` (`xhigh`) default; `gemini-4-carbon` (`high`) complex/L5; `gemini-4-hydrogen` (`xhigh`) fast/simple; zero Flash | Same (`neon` default, `carbon` precision/L5/`thermos` inside each project thread, `hydrogen` fast/simple, zero Flash) |
| Protected threads & auto-snooze | `--dnd-ids`, `pinned`, study/coursework/course-code DND | Same + indefinite auto-snooze (`t3_thread_organize(action="snooze", snoozedUntil="9999-12-31T23:59:59.000Z")`) on utility/timer/supervision/scheduled-task threads |
| Cross-thread collaboration | `reminder-targets` + static `sibling_contracts.json` | `thread-collab` (`python -I -B ~/.agents/skills/thread-collab/scripts/sibling_digest.py --current-thread <id> --json`, read-before-send silent harvest, 3-tier gate, `[THREAD-COLLAB]`, `mode: "queue"` for `EXPLICIT_HANDOFF`/`CONTRACT_SYNC`, `REPLY_SKIP`) |
| Safe settle | Mandatory `settle_guard.py check-settle` (`statev2.sqlite` + connector `/health`) + deliverable harvest | Same (mandatory `settle_guard.py check-settle` + `audit-settled` + deliverable harvest before settling) |
| Connector auth | Not specified | Never restart-loop the local connector proxy on `signed_out`; notify the operator to re-authenticate in the visible UI |
