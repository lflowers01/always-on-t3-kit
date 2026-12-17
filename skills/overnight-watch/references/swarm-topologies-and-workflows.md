# Cross-Thread Swarm Topologies, Sibling Contracts, and Workflow Pipelines

Reference guide for `overnight-watch` when routing optimal swarm topologies across T3 threads, wiring `--sibling-contracts` read-only export directories, launching `Depth 1 -> Depth 2` Swarms-Inside-Swarms, running native Antigravity `run_workflow` scripts, and broadcasting 15-minute `reminder-targets` nudges.

## 1. Per-Thread Topology Routing & `--topology-overrides`

Compute deterministic per-thread topology assignments during each supervisor pass:

```bash
python ~/.agents/skills/overnight-watch/scripts/t3_watch_ledger.py classify \
  --threads <scratch>/threads.json --all-threads <scratch>/all_threads.json \
  --priority-ids thr-1001,thr-1002 --supervisor-id <id> \
  --watcher-ids <csv> --dnd-ids <csv> \
  --sibling-contracts <scratch>/sibling_contracts.json \
  --topology-overrides thr-1001=scout_synth,cons0001=tournament --json
```

| `recommended_topology` | Coupling & Scope Trigger | Worker Allocation (`emulated_antigravity` Only, Zero Flash) | Write & Isolation Contract |
| --- | --- | --- | --- |
| `scout_synth` | Coupled `2-10`-file shared-schema, fixture, UI, or metric pipeline (`rho_x >= 0.35`) | `3-5` parallel read-only scouts (`gemini-4-neon` `xhigh`, `< 600`-token `ScoutBrief`) -> `1` cohesive writer (`gemini-4-neon` `xhigh` or `carbon` `high`) | Single writer owns coupled files; blind `L5` falsifies |
| `dag_swarm` | `3+` modules split along clean bridge edges (`rho_x < 0.35`) | `3-8+` concurrent builders (`gemini-4-neon` `xhigh`) + `1` `L3` barrel wirer + `1` `L5` skeptic (`gemini-4-carbon` `high`) | Pairwise-disjoint `W(i) intersect W(j) == empty` + `symbol-contract` |
| `tournament` | Hard algorithmic, formal proof, UI redesign, or 3D bottleneck | `K = 3..5` isolated candidates (`gemini-4-neon` / `gemini-4-hydrogen` `xhigh`) + AST dedup + `L5` | Locked `immutable_harness_files`; isolated `worktree` / `branch` per candidate |
| `synthesis_studio` | Research reports, technical specs, strategy or math memos | `K = 3..5` lens proposers (`carbon` `high` / `neon` `xhigh`) -> anonymized critique -> `1` synthesizer | Zero `git init`; enforce `render-table`, `check-table-parity`, `check-prose` |
| `hierarchical_subswarm` | Large multi-subsystem repo (`> 4,000` exploration tokens across `2+` sub-slices) | `Depth 1` `TypeName: "self"`, `Model: "inherit"` sub-coordinators -> `Depth 2` leaf specialist swarms | `W(child) subseteq W(parent)`, `Workspace: "share"` at `Depth 1`, zero `Depth 3` |
| `run_workflow_pipeline` | Multi-stage coded fan-out/aggregate loops on native Antigravity | Python `run_workflow` script (`phase` / `parallel` / `pipeline`, `type_name="self"`, `model="inherit"`) | Disjoint slice writes or structured JSON `schema` patches; zero `*flash*` |

Pin explicit per-thread overrides on the CLI via `--topology-overrides thr-1001=scout_synth,thr-1002=hierarchical_subswarm,thr-1003=run_workflow_pipeline`.

## 2. Cross-Thread Sibling Collaboration Contracts (`--sibling-contracts`)

When two watched threads produce and consume related artifacts (such as signal/replay research feeding `sim-bot`, or `mesh-exporter` GLB/material exporters feeding a 3D game repo), declare an explicit contract in `<scratch>/sibling_contracts.json`:

```json
{
  "contracts": [
    {
      "producer_id": "mcp:launch:prod0001",
      "consumer_id": "cons0001",
      "shared_export_dir": "~/exports/mesh_shared",
      "producer_write_set": ["~/mesh-exporter", "~/exports/mesh_shared"],
      "consumer_write_set": ["~/work/3d-sandbox-game"],
      "artifact_description": "Verified GLB mesh and BC7/ATI2N texture export batches"
    }
  ]
}
```

- **Disjoint write boundary (`W(producer) intersect W(consumer) == empty`):** `producer` owns all writes inside `producer_write_set` including `shared_export_dir` (`access_mode: "read_write_export"`, writing `manifest.json` with SHA-256 digests and source git commit SHA after tests pass). `consumer` treats `shared_export_dir` strictly read-only (`access_mode: "read_only_import"`) and writes only inside `consumer_write_set`. Any overlapping path sets `sibling_contract_validation.valid = false`.
- **Parent relay:** The supervisor checks `sibling_contract_validation.valid == true` and relays verified export batch SHAs between `producer_id` and `consumer_id` via `t3_thread_send(mode: "auto")`.

## 3. Consolidated 15-Minute `reminder-targets` Cron (`*/15 * * * *`)

When the operator asks to remind active chats every 15 minutes to Mega-Swarm or spawn Swarms-Inside-Swarms, arm a single standing supervisor cron (`schedule(CronExpression: "*/15 * * * *", Prompt: "15m Mega-Swarm reminder pass: snapshot threads, run reminder-targets, and nudge active running threads.")`) and filter recipients deterministically:

```bash
python ~/.agents/skills/overnight-watch/scripts/t3_watch_ledger.py reminder-targets \
  --threads <scratch>/threads.json --all-threads <scratch>/all_threads.json \
  --priority-ids thr-1001,thr-1002 --supervisor-id <id> \
  --watcher-ids <csv> --dnd-ids <csv> \
  --verified-complete-ids <csv> \
  --sibling-contracts <scratch>/sibling_contracts.json \
  --topology-overrides thr-1001=scout_synth,cons0001=tournament \
  [--no-ram-cap] --json
```

- **Sent (`targets`):** Active `status == "running"` watched work threads (`priority_existing`, `active_existing`, `local_spawned`) with zero blocking delegate or background waits and valid sibling contracts. Send each entry's `reminder_message` via `t3_thread_send(mode: "auto")`.
- **Skipped automatically (`skipped` with explicit `skip_reason`):**
  1. `waiting`-on-delegate threads (`blockedOnThreadWait == true` or `status == "waiting"` -> `"waiting_on_delegated_children"`).
  2. Reactive `pendingBackgroundTasks` waits (`len(pendingBackgroundTasks) > 0` -> `"reactive_pending_background_tasks"`).
  3. `do_not_disturb` / live interactive study, exam, tutor, flashcard, practice quiz, and pinned threads (`"do_not_disturb_interactive"`).
  4. Child subagents (`"subagent_read_only_thread"`) and control-plane watchers (`"supervisor_or_watcher_control_plane"`).
  5. `stop-gate`-verified `completed` threads (`--verified-complete-ids` -> `"stop_gate_verified_complete"`), snoozed or archived threads (`"snoozed_or_archived"`), non-running threads (`"not_running_turn"`), already settled threads (`"already_settled"`), and overlapping sibling contracts (`"sibling_write_set_overlap"`).

## 4. Swarms-Inside-Swarms (`Depth 1 -> Depth 2` `W(child) subseteq W(parent)`)

For `hierarchical_subswarm`, the thread coordinator (`Depth 0`) delegates subsystem ownership to `Depth 1` sub-coordinators (`TypeName: "self"`, `Model: "inherit"`, `Workspace: "share"`), and each `Depth 1` sub-coordinator fans out `Depth 2` leaf workers (`Workspace: "inherit"` inside that shared workspace, zero nested worktrees, zero `Depth 3` spawns):

```json
{
  "TypeName": "self",
  "Model": "inherit",
  "Workspace": "share",
  "Role": "Engine Sub-Swarm Coordinator",
  "Prompt": "## INHERITED MODE: FULL ZERG COOK MODE (ACTIVE)\nDepth 1 of max_recursion_depth: 2. Read ~/.agents/skills/zerg/SKILL.md and ~/.agents/skills/relentless-goal/SKILL.md first.\nOwned parent slice W(parent): ['src/engine/', 'tests/engine/']. Fan out 3 parallel Depth 2 leaf specialists (TypeName: 'self', Model: 'inherit', Workspace: 'inherit', zero Flash) with pairwise-disjoint W(child_i) subseteq W(parent): (1) src/engine/parser.py, (2) src/engine/solver.py, (3) tests/engine/test_solver.py. Each Depth 2 brief must forbid further subagent spawns. Run pytest and return verified diff summary via send_message."
}
```

## 5. Native Antigravity `run_workflow` Pipeline (`model="inherit"`, Zero Flash)

Save multi-stage orchestration scripts to `<artifactDir>/scratch/zerg_pipeline_workflow.py` and launch with `run_workflow(ScriptPath="<artifactDir>/scratch/zerg_pipeline_workflow.py", Description="Staged Zerg slice build and L5 audit")`:

```python
COOK_HEADER = (
    "## INHERITED MODE: FULL ZERG COOK MODE (ACTIVE)\n"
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
gate_steps = ["Wire barrel exports and run python -m pytest -q", "Run blind L5 >=3 counterexample probes passing baseline self-oracle"]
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
