# Cross-Thread Swarm Topologies, Collaboration, and Workflow Pipelines

Reference guide for `overnight-watch` when routing per-thread swarm topologies, coordinating related threads via `thread-collab` and `--sibling-contracts`, running unified 15-minute stall-triggered ticks, launching `Depth 1 -> Depth 2` Swarms-Inside-Swarms, and executing native Antigravity `run_workflow` scripts.

## 1. Per-Thread Topology Routing & `--topology-overrides`

Compute deterministic per-thread topology assignments during each 15-minute tick:

```bash
python ~/.agents/skills/overnight-watch/scripts/t3_watch_ledger.py classify \
  --threads <scratch>/threads.json --all-threads <scratch>/all_threads.json \
  --supervisor-id <id> --watcher-ids <csv> --dnd-ids <csv> \
  [--priority-ids thread-cost-01,thread-sync-01] \
  --sibling-contracts <scratch>/sibling_contracts.json \
  --topology-overrides thread-cost-01=scout_synth,thread-viewer-01=tournament --json
```

| `recommended_topology` | Coupling & Scope Trigger | Worker Allocation (`emulated_antigravity` Only, Zero Flash) | Write & Isolation Contract |
| --- | --- | --- | --- |
| `scout_synth` | Coupled `2-10`-file shared-schema, fixture, UI, or metric pipeline (`rho_x >= 0.35`) | `3-5` parallel read-only scouts (`gemini-4-neon`, `< 600`-token `ScoutBrief`) -> `1` cohesive writer (`gemini-4-neon` or `gemini-4-carbon`) | Single writer owns coupled files; blind `L5` falsifies |
| `dag_swarm` | `3+` modules split along clean bridge edges (`rho_x < 0.35`) | `3-8+` concurrent builders (`gemini-4-neon`) + `1` `L3` barrel wirer + `1` `L5` skeptic (`gemini-4-carbon` `high`) | Pairwise-disjoint `W(i) intersect W(j) == empty` + `symbol-contract` |
| `tournament` | Hard algorithmic, formal proof, UI redesign, or 3D bottleneck | `K = 3..5` isolated candidates (`gemini-4-neon` / `gemini-4-hydrogen`) + AST dedup + `L5` | Locked `immutable_harness_files`; isolated `worktree` / `branch` per candidate |
| `synthesis_studio` | Research reports, technical specs, strategy or math memos | `K = 3..5` lens proposers (`gemini-4-neon`) -> anonymized critique -> `1` synthesizer | Zero `git init`; enforce `render-table`, `check-table-parity`, `check-prose` |
| `hierarchical_subswarm` | Large multi-subsystem repo (`> 4,000` exploration tokens across `2+` sub-slices) | `Depth 1` `TypeName: "self"`, `Model: "inherit"` sub-coordinators -> `Depth 2` leaf specialist swarms | `W(child) subseteq W(parent)`, `Workspace: "share"` at `Depth 1`, zero `Depth 3` |
| `run_workflow_pipeline` | Multi-stage coded fan-out/aggregate loops on native Antigravity | Python `run_workflow` script (`phase` / `parallel` / `pipeline`, `type_name="self"`, `model="inherit"`) | Disjoint slice writes or structured JSON `schema` patches; zero `*flash*` |

Pin explicit per-thread overrides on the CLI via `--topology-overrides thread-cost-01=scout_synth,thread-search-01=hierarchical_subswarm,thread-backtest-01=run_workflow_pipeline`.

## 2. Cross-Thread Collaboration (`thread-collab`, `--sibling-contracts`, `check-clashes`)

Use `thread-collab` for live coordination across active sibling threads and `--sibling-contracts` when two threads exchange generated artifacts:

1. **`thread-collab` silent harvest & queue handoffs:** Run `python -I -B ~/.agents/skills/thread-collab/scripts/sibling_digest.py --current-thread <id> --json` before sending cross-thread updates. Send only actionable `EXPLICIT_HANDOFF` or `CONTRACT_SYNC` notices with `[THREAD-COLLAB]` via `t3_thread_send(mode: "queue")`; skip noise with `REPLY_SKIP`.
2. **Read-only export contracts (`--sibling-contracts`):** When a producer thread generates verified artifacts for a consumer thread (for example, a mesh exporter feeding a scene viewer), declare `<scratch>/sibling_contracts.json`:

```json
{
  "contracts": [
    {
      "producer_id": "thread-export-01",
      "consumer_id": "thread-viewer-01",
      "shared_export_dir": "~/exports/shared_assets",
      "producer_write_set": ["~/projects/mesh-exporter", "~/exports/shared_assets"],
      "consumer_write_set": ["~/projects/scene-viewer"],
      "artifact_description": "Verified GLB mesh and texture export batches"
    }
  ]
}
```

- **Disjoint write boundary (`W(producer) intersect W(consumer) == empty`):** `producer` writes `shared_export_dir` + `manifest.json` (SHA-256 digests and source commit SHA after tests pass). `consumer` treats `shared_export_dir` strictly read-only. Any overlapping write path fails `sibling_contract_validation`, and multi-branch repo collisions are caught read-only by `overnight_preflight.py check-clashes <repo> --branches <b1,b2> --json` (routed to `P1`).

## 3. Unified 15-Minute `tick --json` & Stall/Thrash Nudges

Run one unified 15-minute `schedule` cadence (`CronExpression: "*/15 * * * *"` or 900s one-shot timer) backed by `night_state.json` stored outside target repos (`<artifactDir>/scratch/night_state.json`):

```bash
python ~/.agents/skills/overnight-watch/scripts/t3_watch_ledger.py tick \
  --state-path <scratch>/night_state.json \
  --threads <scratch>/threads.json --all-threads <scratch>/all_threads.json \
  --telemetry-json <scratch>/telemetry.json \
  --proxy-health-url http://127.0.0.1:48765/health \
  --supervisor-id <id> --watcher-ids <csv> --dnd-ids <csv> \
  [--priority-ids <csv>] [--verified-complete-ids <csv>] \
  [--sibling-contracts <scratch>/sibling_contracts.json] \
  [--topology-overrides <id=topology,...>] [--no-new-projects] [--no-ram-cap] --json
```

- **Nudge only on stall or thrash:** Emit nudges via `t3_thread_send(mode: "auto")` ONLY when a watched thread hits `idle >= 30m` OR `consecutive_no_progress >= 3`. Automatically skip `blockedOnThreadWait`, `pendingBackgroundTasks`, human-wait, `do_not_disturb`, snoozed/archived threads, subagents, control-plane watchers, verified-complete threads (`verify-receipt` + `stop-gate`), and overlapping sibling write sets.
- **Circuit breakers & alert tiers:** Each thread trips `OPEN` (`BLOCKED_FOR_MORNING`, routed to `P1`) after `max_nudges = 3` without verified progress. If `:48765/health` fails or `connector.sso_reauth_needed == true`, the global breaker trips `OPEN`, halts all nudges, and fires a `P0` alert (`ntfy` + email to `operator@example.com`). Routine healthy ticks log silently to `night_state.json` (`P2`).
- **Explicit `--no-ram-cap` uncapped mode:** When the operator explicitly removes RAM/worker caps and asks for 15-minute Mega-Swarm reminders, pass `--no-ram-cap` to `telemetry`, `wave-gate`, and `reminder-targets` while still honoring `blockedOnThreadWait`, `pendingBackgroundTasks`, DND, circuit breakers, and `< 12.0 GB` acute disk `P0` alerts.

## 4. Swarms-Inside-Swarms (`Depth 1 -> Depth 2` `W(child) subseteq W(parent)`)

For `hierarchical_subswarm`, the thread coordinator (`Depth 0`) delegates subsystem ownership to `Depth 1` sub-coordinators (`TypeName: "self"`, `Model: "inherit"`, `Workspace: "share"`), and each `Depth 1` sub-coordinator fans out `Depth 2` leaf workers (`Workspace: "inherit"`, zero nested worktrees, zero `Depth 3` spawns):

```json
{
  "TypeName": "self",
  "Model": "inherit",
  "Workspace": "share",
  "Role": "Engine Sub-Swarm Coordinator",
  "Prompt": "Workflow mode: thorough verification (active)\nDepth 1 of max_recursion_depth: 2. Read ~/.agents/skills/zerg/SKILL.md and ~/.agents/skills/relentless-goal/SKILL.md first.\nOwned parent slice W(parent): ['src/engine/', 'tests/engine/']. Fan out 3 parallel Depth 2 leaf specialists (TypeName: 'self', Model: 'inherit', Workspace: 'inherit', zero Flash) with pairwise-disjoint W(child_i) subseteq W(parent): (1) src/engine/parser.py, (2) src/engine/solver.py, (3) tests/engine/test_solver.py. Each Depth 2 brief must forbid further subagent spawns. Run pytest and return verified diff summary via send_message."
}
```

## 5. Native Antigravity `run_workflow` Pipeline (`model="inherit"`, Zero Flash)

Save multi-stage orchestration scripts to `<artifactDir>/scratch/zerg_pipeline_workflow.py` and launch with `run_workflow(ScriptPath="<artifactDir>/scratch/zerg_pipeline_workflow.py", Description="Staged Zerg slice build and L5 audit")`:

```python
COOK_HEADER = (
    "Workflow mode: thorough verification (active)\n"
    "Read ~/.agents/skills/zerg/SKILL.md and ~/.agents/skills/relentless-goal/SKILL.md first. "
    "Spawn zero Flash models.\n"
)
SLICES = [
    {"name": "ingest", "files": ["src/ingest.py", "tests/test_ingest.py"]},
    {"name": "rollup", "files": ["src/rollup.py", "tests/test_rollup.py"]},
    {"name": "export", "files": ["src/export.py", "tests/test_export.py"]},
]

phase("L1 Scout Invariants")
scout_briefs = await parallel(SLICES, lambda s: agent(
    prompt=f"{COOK_HEADER}Read-only scout for {s['files']}. Lock schema and boundary invariants in <500 tokens.",
    schema={"type": "string"},
    role=f"Scout {s['name']}",
    type_name="self",
    workspace="inherit",
    model="inherit",
))

phase("L2 Disjoint Slice Builders")
build_reports = await parallel(list(zip(SLICES, scout_briefs)), lambda pair: agent(
    prompt=f"{COOK_HEADER}Own ONLY {pair[0]['files']} (disjoint write set). Invariants: {pair[1]}. Implement and pass pytest on your slice.",
    schema={"type": "object", "properties": {"slice": {"type": "string"}, "passed": {"type": "boolean"}}, "required": ["slice", "passed"]},
    role=f"Build {pair[0]['name']}",
    type_name="self",
    workspace="inherit",
    model="inherit",
))

phase("L3-L5 Integration Gate and Blind Falsifier")
gate_steps = [
    "Wire barrel exports and run python -m pytest -q",
    "Loop blind L5 (>=3 counterexample probes passing baseline self-oracle) + pstack thermos with no round cap until only non-critical warnings or zero issues remain on final HEAD",
]
gate_results = await pipeline(gate_steps, lambda step_goal: agent(
    prompt=f"{COOK_HEADER}{step_goal}. Prior slice status: {build_reports}.",
    schema={"type": "object", "properties": {"step": {"type": "string"}, "unresolved_defects": {"type": "integer"}}, "required": ["step", "unresolved_defects"]},
    role=step_goal[:28],
    type_name="self",
    workspace="inherit",
    model="inherit",
))
log(gate_results)
```
