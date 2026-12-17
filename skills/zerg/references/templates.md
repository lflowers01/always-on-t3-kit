# ZERG templates, topologies, and orchestration recipes (v3.10)

Copy-ready v3.10 schemas (`5` valid task-graph JSON blocks) for `dag_swarm`, `tournament`, `synthesis_studio`, `scout_synth`, and recursive `Depth 0..N` sub-swarms. Every run enforces mandatory `>=1%` `L0` web/prior-art/reference scouting (`l0-plan` + `prior_art_refs` inspected before `L1`), one-pass local-only skill and MCP pairing, cumulative `user_directives` + `request_ledger` (`P0..P2`), uncapped scaling across agents/depth/nodes/`K`/`L5` shards, and calibrated stopping (`slight overcook > undercook, never super-overcook`: `0` defects and `<1%` marginal gain).

## 1. Deterministic validation CLI (`scripts/zerg_validate.py` and `cook_audit.py`)

See [cli-quick-reference.md](cli-quick-reference.md) for the complete v3.10 flag and subcommand matrix:

```bash
python ~/.agents/skills/zerg/scripts/zerg_validate.py l0-plan .gsd/specs/<feature>/l0.json --repo . --json
python ~/.agents/skills/zerg/scripts/zerg_validate.py backlog-sync work/goals/<slug>/goal.json --add REQ-001:"Ship core" --priority P0 --directive "Keep zero deps" --json
python ~/.agents/skills/zerg/scripts/zerg_validate.py route-plan .gsd/specs/<feature>/route.json --repo . --cook-mode --backlog work/goals/<slug>/goal.json --json
python ~/.agents/skills/zerg/scripts/zerg_validate.py graph .gsd/specs/<feature>/task-graph.json --cook-mode --min-fanout 3 --strict --json
python ~/.agents/skills/zerg/scripts/zerg_validate.py compile-brief --role implementation --spec .gsd/specs/<feature>/task-002.json --peers peer-a --collab-dir scratch/collab -o scratch/brief_002.md
python ~/.agents/skills/zerg/scripts/zerg_validate.py stub-contract --task-graph .gsd/specs/<feature>/task-graph.json --contract-manifest .gsd/specs/<feature>/contracts.json --phase pre-l2 --lock-manifest --json
python ~/.agents/skills/zerg/scripts/zerg_validate.py delegation .gsd/specs/<feature>/wave1-payloads.json --cook-mode --min-fanout 3 --json
python ~/.agents/skills/zerg/scripts/zerg_validate.py score-tournament scratch/candidates.json --run-tests --json
python ~/.agents/skills/zerg/scripts/zerg_validate.py harvest-wave .gsd/specs/<feature>/wave1-handles.json --brain-root <brainDir> --require-killed --json
python ~/.agents/skills/zerg/scripts/zerg_validate.py orphans --root . --src src --entry src/cli/main.py --asset-dirs assets --require-pbr --json
python ~/.agents/skills/relentless-goal/scripts/cook_audit.py host-preflight . --min-disk-gb 12.0 --json
python ~/.agents/skills/relentless-goal/scripts/cook_audit.py tournament-fuse scratch/cand_a --inspirations scratch/cand_b scratch/cand_c --test-cmd "pytest -q" --ablate-hunks --json
python ~/.agents/skills/relentless-goal/scripts/cook_audit.py checkpoint-deliverable scratch/staging_out.md --target deliverables/solution.md --json
python ~/.agents/skills/relentless-goal/scripts/cook_audit.py check-backlog work/goals/<slug>/goal.json --require-complete --cook-mode --json
python ~/.agents/skills/relentless-goal/scripts/cook_audit.py stop-gate work/goals/<slug>/goal.json --require-complete --require-cook-mode --require-exhaustion --require-monotonic-scores --json
```

## 2. Topology A: `dag_swarm` task graph schema

Use when `rho_ast < 0.35` and `b_edge >= 1` (`>= 3` disjoint builders, uncapped `N_workstreams * slices` max-swarm scaling, `<= 3` files per writer, and `1` or `>= 3` parallel `L5`/QA verification shards). Place shared barrel files (`__init__.py`, `index.ts`) in `L3+` above leaf builders.

```json
{
  "feature": "codec-pkg",
  "version": "3.10",
  "topology": "dag_swarm",
  "provider_lock": "emulated_antigravity",
  "max_depth": 1,
  "inherit_cook_mode": true,
  "open_workstreams": ["ws-codec", "ws-qa"],
  "max_parallelization": 12,
  "tasks": [
    {
      "id": "TASK-001",
      "workstream_id": "ws-codec",
      "title": "Define telemetry event schemas and contract tests",
      "phase": "foundation",
      "level": 1,
      "depth": 1,
      "dependencies": [],
      "files": {"create": ["src/codec/schema.py", "tests/test_schema.py"], "modify": [], "read": ["pyproject.toml"]},
      "context": "Define immutable TelemetryEvent and BatchEnvelope dataclasses via stub-contract; reject bool-as-int and negative/NaN timestamps.",
      "verification": {"command": "pytest -q tests/test_schema.py", "timeout_seconds": 60},
      "consumers": ["TASK-002", "TASK-003", "TASK-004"],
      "integration_test": "tests/test_codec_integration.py"
    },
    {
      "id": "TASK-002",
      "title": "Implement ring-buffer collector module",
      "phase": "core",
      "level": 2,
      "depth": 1,
      "dependencies": ["TASK-001"],
      "files": {"create": ["src/codec/collector.py", "tests/test_collector.py"], "modify": [], "read": ["src/codec/schema.py"]},
      "context": "Implement bounded O(1) ring-buffer collector with drop-count accounting. Leave __init__.py to L3.",
      "verification": {"command": "pytest -q tests/test_collector.py", "timeout_seconds": 90},
      "consumers": ["TASK-005"],
      "integration_test": "tests/test_codec_integration.py"
    },
    {
      "id": "TASK-003",
      "title": "Implement byte-ceiling batcher module",
      "phase": "core",
      "level": 2,
      "depth": 1,
      "dependencies": ["TASK-001"],
      "files": {"create": ["src/codec/batcher.py", "tests/test_batcher.py"], "modify": [], "read": ["src/codec/schema.py"]},
      "context": "Group events by count and UTF-8 byte ceiling with deterministic flush on empty and boundary batches.",
      "verification": {"command": "pytest -q tests/test_batcher.py", "timeout_seconds": 90},
      "consumers": ["TASK-005"],
      "integration_test": "tests/test_codec_integration.py"
    },
    {
      "id": "TASK-004",
      "title": "Implement CRC32 framing encoder and decoder",
      "phase": "core",
      "level": 2,
      "depth": 1,
      "dependencies": ["TASK-001"],
      "files": {"create": ["src/codec/framing.py", "tests/test_framing.py"], "modify": [], "read": ["src/codec/schema.py"]},
      "context": "Encode and decode length-prefixed BatchEnvelope frames with CRC32 checks and truncated-header rejection.",
      "verification": {"command": "pytest -q tests/test_framing.py", "timeout_seconds": 90},
      "consumers": ["TASK-005"],
      "integration_test": "tests/test_codec_integration.py"
    },
    {
      "id": "TASK-005",
      "title": "Wire barrel exports, CLI entrypoint, and integration suite",
      "phase": "integration",
      "level": 3,
      "depth": 1,
      "dependencies": ["TASK-002", "TASK-003", "TASK-004"],
      "files": {"create": ["src/codec/__init__.py", "src/cli/codec_cmd.py", "tests/test_codec_integration.py"], "modify": [], "read": ["src/codec/schema.py", "src/codec/collector.py", "src/codec/batcher.py", "src/codec/framing.py"]},
      "context": "Export public API in __init__.py, wire CLI entrypoint, and test end-to-end collector -> batcher -> framing flow.",
      "verification": {"command": "pytest -q tests/test_codec_integration.py", "timeout_seconds": 120},
      "consumers": [],
      "integration_test": null
    },
    {
      "id": "TASK-999A",
      "workstream_id": "ws-qa",
      "title": "L5 QA shard A: orphan reachability check",
      "phase": "quality-wiring",
      "level": 5,
      "depth": 1,
      "dependencies": ["TASK-005"],
      "files": {"create": [], "modify": [], "read": ["src/**/*.py"]},
      "context": "Verify zero orphan modules in src/ via zerg_validate.py orphans.",
      "verification": {"command": "python ~/.agents/skills/zerg/scripts/zerg_validate.py orphans --root . --src src --entry src/cli/codec_cmd.py", "timeout_seconds": 120},
      "consumers": [],
      "integration_test": null
    },
    {
      "id": "TASK-999B",
      "workstream_id": "ws-qa",
      "title": "L5 QA shard B: full unit and integration suite",
      "phase": "quality-wiring",
      "level": 5,
      "depth": 1,
      "dependencies": ["TASK-005"],
      "files": {"create": [], "modify": [], "read": ["tests/**/*.py"]},
      "context": "Run full pytest suite across codec and CLI modules.",
      "verification": {"command": "pytest -q", "timeout_seconds": 180},
      "consumers": [],
      "integration_test": null
    },
    {
      "id": "TASK-999C",
      "workstream_id": "ws-qa",
      "title": "L5 QA shard C: blind deliverable-only falsifier",
      "phase": "quality-wiring",
      "level": 5,
      "depth": 1,
      "dependencies": ["TASK-005"],
      "files": {"create": [], "modify": [], "read": ["src/**/*.py", "tests/**/*.py"]},
      "context": "Dispatch blind Depth 1 emulated_antigravity L5 skeptic with >=3 probes.",
      "verification": {"command": "pytest -q tests/test_codec_integration.py", "timeout_seconds": 180},
      "consumers": [],
      "integration_test": null
    }
  ],
  "levels": {
    "1": {"name": "foundation", "tasks": ["TASK-001"], "parallel": true, "depends_on_levels": []},
    "2": {"name": "core", "tasks": ["TASK-002", "TASK-003", "TASK-004"], "parallel": true, "depends_on_levels": [1]},
    "3": {"name": "integration", "tasks": ["TASK-005"], "parallel": false, "depends_on_levels": [2]},
    "5": {"name": "quality-wiring", "tasks": ["TASK-999A", "TASK-999B", "TASK-999C"], "parallel": true, "depends_on_levels": [3]}
  }
}
```

## 3. Topology B: `tournament` task graph schema (coupled bottleneck or proof)

Use after `L0` reference collection (`l0-plan` + `prior_art_refs`) when `immutable_harness_files` is locked on a coupled kernel, state machine, proof, or UI screen. `L2` runs `K >= 3` isolated `worktree` candidates (uncapped `K`, `>= 2` non-Flash models), `L3` runs `score-tournament` + `tournament-fuse`, and `L5` runs `1` or `>= 3` parallel QA shards.

```json
{
  "feature": "parser-100x",
  "version": "3.10",
  "topology": "tournament",
  "provider_lock": "emulated_antigravity",
  "max_depth": 1,
  "inherit_cook_mode": true,
  "immutable_harness_files": ["tests/test_parser_ast_parity.py", "benchmarks/bench_parser_e2e.py"],
  "open_workstreams": ["ws-parser"],
  "max_parallelization": 9,
  "tasks": [
    {
      "id": "TASK-101",
      "title": "Lock immutable FIFO parity oracle and mutation-checked evaluation",
      "phase": "harness-lock",
      "level": 1,
      "depth": 1,
      "dependencies": [],
      "files": {"create": ["tests/test_parser_ast_parity.py", "benchmarks/bench_parser_e2e.py"], "modify": [], "read": ["engine/parser.py"]},
      "context": "Lock exact reference fills, price-time priority edge cases, and baseline mutation-check score before candidate edits.",
      "verification": {"command": "pytest -q tests/test_parser_ast_parity.py && python benchmarks/bench_parser_e2e.py --baseline", "timeout_seconds": 120},
      "consumers": ["CAND-A", "CAND-B", "CAND-C"],
      "integration_test": "tests/test_parser_ast_parity.py"
    },
    {
      "id": "CAND-A",
      "title": "Candidate A: Int-tick indexed array book + deque FIFO queues",
      "phase": "tournament-proposer",
      "level": 2,
      "depth": 1,
      "dependencies": ["TASK-101"],
      "files": {"create": [], "modify": ["engine/parser.py"], "read": ["tests/test_parser_ast_parity.py", "benchmarks/bench_parser_e2e.py"]},
      "context": "Isolated Depth 1 worktree candidate A (gemini-4-neon xhigh). Replace heap book with dense integer-tick array + deque.",
      "verification": {"command": "pytest -q tests/test_parser_ast_parity.py && python benchmarks/bench_parser_e2e.py", "timeout_seconds": 120},
      "consumers": ["TASK-301"],
      "integration_test": "tests/test_parser_ast_parity.py"
    },
    {
      "id": "CAND-B",
      "title": "Candidate B: Flat parallel arrays + monotonic bitmap tracker",
      "phase": "tournament-proposer",
      "level": 2,
      "depth": 1,
      "dependencies": ["TASK-101"],
      "files": {"create": [], "modify": ["engine/parser.py"], "read": ["tests/test_parser_ast_parity.py", "benchmarks/bench_parser_e2e.py"]},
      "context": "Isolated Depth 1 worktree candidate B (gemini-4-hydrogen xhigh). Use pre-allocated array arenas and bitset discovery.",
      "verification": {"command": "pytest -q tests/test_parser_ast_parity.py && python benchmarks/bench_parser_e2e.py", "timeout_seconds": 120},
      "consumers": ["TASK-301"],
      "integration_test": "tests/test_parser_ast_parity.py"
    },
    {
      "id": "CAND-C",
      "title": "Candidate C: Bisect price ladder with lazy tombstones",
      "phase": "tournament-proposer",
      "level": 2,
      "depth": 1,
      "dependencies": ["TASK-101"],
      "files": {"create": [], "modify": ["engine/parser.py"], "read": ["tests/test_parser_ast_parity.py", "benchmarks/bench_parser_e2e.py"]},
      "context": "Isolated Depth 1 worktree candidate C (gemini-4-carbon high). Sparse bisect ladder + O(1) cancel tombstones.",
      "verification": {"command": "pytest -q tests/test_parser_ast_parity.py && python benchmarks/bench_parser_e2e.py", "timeout_seconds": 120},
      "consumers": ["TASK-301"],
      "integration_test": "tests/test_parser_ast_parity.py"
    },
    {
      "id": "TASK-301",
      "title": "Score candidates and apply tournament-fuse base+delta crossover",
      "phase": "synthesis",
      "level": 3,
      "depth": 1,
      "dependencies": ["CAND-A", "CAND-B", "CAND-C"],
      "files": {"create": [], "modify": ["engine/parser.py"], "read": ["tests/test_parser_ast_parity.py", "benchmarks/bench_parser_e2e.py"]},
      "context": "Run score-tournament and tournament-fuse to lock the top-scoring branch and graft verified delta hunks.",
      "verification": {"command": "pytest -q tests/test_parser_ast_parity.py && python benchmarks/bench_parser_e2e.py --held-out", "timeout_seconds": 120},
      "consumers": [],
      "integration_test": null
    },
    {
      "id": "TASK-999",
      "title": "L5 wiring, fixture integrity, and blind two-sided falsifier",
      "phase": "quality-wiring",
      "level": 5,
      "depth": 1,
      "dependencies": ["TASK-301"],
      "files": {"create": [], "modify": [], "read": ["engine/**/*.py", "tests/**/*.py", "benchmarks/**/*.py"]},
      "context": "Run orphan check, fixture-integrity, check-benchmark, and blind Depth 1 L5 skeptic executing >=3 verify-l5-probes checks.",
      "verification": {"command": "pytest -q && python benchmarks/bench_parser_e2e.py --adversarial", "timeout_seconds": 180},
      "consumers": [],
      "integration_test": null
    }
  ],
  "levels": {
    "1": {"name": "harness-lock", "tasks": ["TASK-101"], "parallel": false, "depends_on_levels": []},
    "2": {"name": "tournament-candidates", "tasks": ["CAND-A", "CAND-B", "CAND-C"], "parallel": true, "isolated_candidates": true, "depends_on_levels": [1]},
    "3": {"name": "synthesis", "tasks": ["TASK-301"], "parallel": false, "depends_on_levels": [2]},
    "5": {"name": "quality-wiring", "tasks": ["TASK-999"], "parallel": false, "depends_on_levels": [3]}
  }
}
```

## 4. Topology C: `synthesis_studio` task graph schema (non-coding prompts)

Use for memos, research syntheses, formal proofs, or specs (zero forced `git init`) after inspecting `L0` `prior_art_refs` (`l0-plan` on any `>=1%`-chance external reference). Spawn `K >= 3` parallel proposers across `>= 2` non-Flash models (uncapped `K`), shuffle drafts via `blind-drafts`, render tables via `render-table`, and stop at `0` defects and `<1%` marginal gain.

```json
{
  "feature": "regional-cache-architecture-memo",
  "version": "3.10",
  "topology": "synthesis_studio",
  "provider_lock": "emulated_antigravity",
  "max_depth": 1,
  "inherit_cook_mode": true,
  "open_workstreams": ["ws-memo"],
  "max_parallelization": 9,
  "tasks": [
    {
      "id": "TASK-101",
      "title": "Lock anchored quality rubric, capacity math invariants, and voice rules",
      "phase": "rubric-lock",
      "level": 1,
      "depth": 1,
      "dependencies": [],
      "files": {"create": ["scratch/rubric_and_math_checks.py"], "modify": [], "read": []},
      "context": "Encode deterministic checks: lease math, journal fsync bounds during 72h partition, render-table JSON metrics, and check-prose.",
      "verification": {"command": "python scratch/rubric_and_math_checks.py --self-test", "timeout_seconds": 30},
      "consumers": ["PROP-A", "PROP-B", "PROP-C", "TASK-301"],
      "integration_test": "scratch/rubric_and_math_checks.py"
    },
    {
      "id": "PROP-A",
      "title": "Proposer A (Systems & Failure-Mode Lens - neon xhigh)",
      "phase": "divergent-proposers",
      "level": 2,
      "depth": 1,
      "dependencies": ["TASK-101"],
      "files": {"create": ["scratch/draft_a_systems.md"], "modify": [], "read": ["scratch/rubric_and_math_checks.py"]},
      "context": "Draft complete proposal covering cache topology, epoll limits, jittered backoff math, and journal disk-fill bounds.",
      "verification": {"command": "python scratch/rubric_and_math_checks.py scratch/draft_a_systems.md && python ~/.agents/skills/relentless-goal/scripts/cook_audit.py check-prose scratch/draft_a_systems.md", "timeout_seconds": 45},
      "consumers": ["TASK-301"],
      "integration_test": "scratch/rubric_and_math_checks.py"
    },
    {
      "id": "PROP-B",
      "title": "Proposer B (Security, Operations & Phased Rollout Lens - hydrogen xhigh)",
      "phase": "divergent-proposers",
      "level": 2,
      "depth": 1,
      "dependencies": ["TASK-101"],
      "files": {"create": ["scratch/draft_b_ops.md"], "modify": [], "read": ["scratch/rubric_and_math_checks.py"]},
      "context": "Draft complete proposal covering mTLS rotation across isolated subnets, shadow cutover, canary rollback, and cost math.",
      "verification": {"command": "python scratch/rubric_and_math_checks.py scratch/draft_b_ops.md && python ~/.agents/skills/relentless-goal/scripts/cook_audit.py check-prose scratch/draft_b_ops.md", "timeout_seconds": 45},
      "consumers": ["TASK-301"],
      "integration_test": "scratch/rubric_and_math_checks.py"
    },
    {
      "id": "PROP-C",
      "title": "Proposer C (Skeptical Minimalist & Edge-Hardware Lens - carbon high)",
      "phase": "divergent-proposers",
      "level": 2,
      "depth": 1,
      "dependencies": ["TASK-101"],
      "files": {"create": ["scratch/draft_c_edge.md"], "modify": [], "read": ["scratch/rubric_and_math_checks.py"]},
      "context": "Draft complete proposal stress-testing SSD wear from journal checkpoints, clock skew, and raw sockets vs gRPC.",
      "verification": {"command": "python scratch/rubric_and_math_checks.py scratch/draft_c_edge.md && python ~/.agents/skills/relentless-goal/scripts/cook_audit.py check-prose scratch/draft_c_edge.md", "timeout_seconds": 45},
      "consumers": ["TASK-301"],
      "integration_test": "scratch/rubric_and_math_checks.py"
    },
    {
      "id": "TASK-301",
      "title": "Blind-drafts critique, master synthesis, and Round-1 checkpoint",
      "phase": "master-synthesis",
      "level": 3,
      "depth": 1,
      "dependencies": ["PROP-A", "PROP-B", "PROP-C"],
      "files": {"create": ["deliverables/regional-cache-architecture.md"], "modify": [], "read": ["scratch/draft_a_systems.md", "scratch/draft_b_ops.md", "scratch/draft_c_edge.md", "scratch/rubric_and_math_checks.py"]},
      "context": "Anonymize drafts via blind-drafts, fuse strongest mechanisms into staging, emit tables via render-table, and run checkpoint-deliverable.",
      "verification": {"command": "python scratch/rubric_and_math_checks.py deliverables/regional-cache-architecture.md && python ~/.agents/skills/relentless-goal/scripts/cook_audit.py check-prose deliverables/regional-cache-architecture.md", "timeout_seconds": 60},
      "consumers": [],
      "integration_test": null
    },
    {
      "id": "TASK-999",
      "title": "L5 blind deliverable-only numerical, table-parity, and prose falsifier",
      "phase": "quality-wiring",
      "level": 5,
      "depth": 1,
      "dependencies": ["TASK-301"],
      "files": {"create": [], "modify": [], "read": ["deliverables/regional-cache-architecture.md"]},
      "context": "Blind Depth 1 neon xhigh L5 skeptic recalculates every formula in Python, verifies check-table-parity, and runs >=3 falsification checks.",
      "verification": {"command": "python ~/.agents/skills/relentless-goal/scripts/cook_audit.py check-table-parity deliverables/regional-cache-architecture.md scratch/metrics.json && python ~/.agents/skills/relentless-goal/scripts/cook_audit.py check-prose deliverables/regional-cache-architecture.md", "timeout_seconds": 60},
      "consumers": [],
      "integration_test": null
    }
  ],
  "levels": {
    "1": {"name": "rubric-lock", "tasks": ["TASK-101"], "parallel": false, "depends_on_levels": []},
    "2": {"name": "divergent-proposers", "tasks": ["PROP-A", "PROP-B", "PROP-C"], "parallel": true, "depends_on_levels": [1]},
    "3": {"name": "master-synthesis", "tasks": ["TASK-301"], "parallel": false, "depends_on_levels": [2]},
    "5": {"name": "quality-wiring", "tasks": ["TASK-999"], "parallel": false, "depends_on_levels": [3]}
  }
}
```

## 5. Topology D: `scout_synth` task graph schema (single-writer coupled `2-10` file pipeline)

Use when `2-10` files share coupled schemas, fixtures, rollups, UI, and summary metrics (`rho_ast >= 0.35`, convergent mechanism). Fan out `>= 3` pure read-only scouts validated via `scout-brief`, feeding `1` cohesive writer (`<= 10` files) and `1` or `>= 3` parallel `L5`/QA verification shards.

```json
{
  "feature": "telemetry-pipeline-cohesive",
  "version": "3.10",
  "topology": "scout_synth",
  "provider_lock": "emulated_antigravity",
  "max_depth": 1,
  "inherit_cook_mode": true,
  "open_workstreams": ["ws-telemetry"],
  "max_parallelization": 9,
  "tasks": [
    {
      "id": "SCOUT-A",
      "title": "Scout A: Map ingestion schema and timestamp invariants",
      "phase": "scout",
      "role": "research",
      "level": 1,
      "depth": 1,
      "dependencies": [],
      "files": {"create": [], "modify": [], "read": ["src/telemetry/ingest.py"]},
      "context": "Pure read-only scout (gemini-4-neon xhigh). Lock event keys and bool-as-int guards into scratch/zerg/telemetry/scout_a.json (<600 tokens).",
      "verification": {"command": "python ~/.agents/skills/zerg/scripts/zerg_validate.py scout-brief scratch/zerg/telemetry/scout_a.json", "timeout_seconds": 30},
      "consumers": [],
      "integration_test": null
    },
    {
      "id": "SCOUT-B",
      "title": "Scout B: Map rollup formulas and quantile boundary rules",
      "phase": "scout",
      "role": "research",
      "level": 1,
      "depth": 1,
      "dependencies": [],
      "files": {"create": [], "modify": [], "read": ["src/telemetry/rollup.py"]},
      "context": "Pure read-only scout (gemini-4-neon xhigh). Derive window aggregation formulas into scratch/zerg/telemetry/scout_b.json (<600 tokens).",
      "verification": {"command": "python ~/.agents/skills/zerg/scripts/zerg_validate.py scout-brief scratch/zerg/telemetry/scout_b.json", "timeout_seconds": 30},
      "consumers": [],
      "integration_test": null
    },
    {
      "id": "SCOUT-C",
      "title": "Scout C: Audit HTML/Markdown report keys and WCAG contrast",
      "phase": "scout",
      "role": "research",
      "level": 1,
      "depth": 1,
      "dependencies": [],
      "files": {"create": [], "modify": [], "read": ["src/telemetry/report.py"]},
      "context": "Pure read-only scout (gemini-4-neon xhigh). Map metric keys for render-table parity and >=4.5:1 contrast into scratch/zerg/telemetry/scout_c.json.",
      "verification": {"command": "python ~/.agents/skills/zerg/scripts/zerg_validate.py scout-brief scratch/zerg/telemetry/scout_c.json", "timeout_seconds": 30},
      "consumers": [],
      "integration_test": null
    },
    {
      "id": "TASK-201",
      "title": "Cohesive single-writer synthesis across ingest, rollup, report, and tests",
      "phase": "cohesive-synthesis",
      "level": 2,
      "depth": 1,
      "adaptive_fanout_reason": "read_many_write_one_pipeline",
      "dependencies": ["SCOUT-A", "SCOUT-B", "SCOUT-C"],
      "files": {"create": ["tests/test_telemetry_e2e.py"], "modify": ["src/telemetry/ingest.py", "src/telemetry/rollup.py", "src/telemetry/report.py"], "read": ["src/telemetry/ingest.py", "src/telemetry/rollup.py", "src/telemetry/report.py"]},
      "context": "Single cohesive writer owning the 4-file coupled pipeline end-to-end so schemas, rollups, UI contrast, and render-table metrics match 100%.",
      "verification": {"command": "pytest -q tests/test_telemetry_e2e.py", "timeout_seconds": 120},
      "consumers": [],
      "integration_test": null
    },
    {
      "id": "TASK-999",
      "title": "L5 clean-room verify-deliverable, orphan check, and blind falsifier",
      "phase": "quality-wiring",
      "level": 5,
      "depth": 1,
      "dependencies": ["TASK-201"],
      "files": {"create": [], "modify": [], "read": ["src/telemetry/**/*.py", "tests/**/*.py"]},
      "context": "Run orphans, symbol-contract, check-contrast, and blind Depth 1 emulated_antigravity L5 skeptic executing >=3 verify-l5-probes checks.",
      "verification": {"command": "python ~/.agents/skills/zerg/scripts/zerg_validate.py orphans --root . --src src/telemetry --entry src/telemetry/report.py && pytest -q tests/test_telemetry_e2e.py", "timeout_seconds": 180},
      "consumers": [],
      "integration_test": null
    }
  ],
  "levels": {
    "1": {"name": "scouts", "tasks": ["SCOUT-A", "SCOUT-B", "SCOUT-C"], "parallel": true, "depends_on_levels": []},
    "2": {"name": "cohesive-synthesis", "tasks": ["TASK-201"], "parallel": false, "depends_on_levels": [1]},
    "5": {"name": "quality-wiring", "tasks": ["TASK-999"], "parallel": false, "depends_on_levels": [2]}
  }
}
```

## 6. Topology E: recursive `Depth 0..N` sub-swarm task graph schema (`max_depth >= 3` example)

Use for uncapped `Depth 0..N` sub-swarms (`swarms inside the swarms`, zero hard depth or tree-node caps) when a subsystem splits into sub-coordinators, module leads (`isolation: "shared"`), and leaf workers (`isolation: "shared"`, `W(child) subseteq W(parent)` at every hop, disjoint sibling writes per `sublevel`, and parallel `L5` verification).

```json
{
  "feature": "hierarchical-storage-engine",
  "version": "3.10",
  "topology": "dag_swarm",
  "provider_lock": "emulated_antigravity",
  "max_depth": 3,
  "inherit_cook_mode": true,
  "open_workstreams": ["ws-wal", "ws-buffer", "ws-checkpoint"],
  "max_parallelization": 12,
  "tasks": [
    {
      "id": "TASK-001",
      "title": "Lock storage page header contracts and stub signatures",
      "phase": "foundation",
      "level": 1,
      "depth": 1,
      "sublevel": 1,
      "dependencies": [],
      "files": {"create": ["src/storage/contracts.py", "tests/test_contracts.py"], "modify": [], "read": ["pyproject.toml"]},
      "context": "Freeze PageHeader and WalRecord dataclasses with CRC32C invariants via stub-contract.",
      "verification": {"command": "pytest -q tests/test_contracts.py", "timeout_seconds": 60},
      "consumers": ["D1-COORD-A", "D1-BUILDER-B", "D1-BUILDER-C"],
      "integration_test": "tests/test_storage_e2e.py"
    },
    {
      "id": "D1-COORD-A",
      "title": "Depth-1 Sub-Coordinator: WAL subsystem tree",
      "phase": "core",
      "level": 2,
      "depth": 1,
      "sublevel": 1,
      "subtasks": ["D2-LEAD-WAL", "D2-LEAD-INDEX"],
      "dependencies": ["TASK-001"],
      "files": {"create": ["src/storage/wal_writer.py", "src/storage/wal_reader.py", "src/storage/wal_index.py", "tests/test_wal_tree.py"], "modify": [], "read": ["src/storage/contracts.py"]},
      "context": "Depth-1 sub-coordinator owning the WAL write set; delegates disjoint slices to Depth-2 leads inside the shared worktree.",
      "verification": {"command": "pytest -q tests/test_wal_tree.py", "timeout_seconds": 90},
      "consumers": ["TASK-301"],
      "integration_test": "tests/test_storage_e2e.py"
    },
    {
      "id": "D2-LEAD-WAL",
      "title": "Depth-2 Lead: WAL writer and reader slices",
      "phase": "core",
      "level": 2,
      "depth": 2,
      "sublevel": 1,
      "parent_task_id": "D1-COORD-A",
      "subtasks": ["D3-LEAF-WRITER", "D3-LEAF-READER"],
      "isolation": "shared",
      "dependencies": ["TASK-001"],
      "files": {"create": ["src/storage/wal_writer.py", "src/storage/wal_reader.py"], "modify": [], "read": ["src/storage/contracts.py"]},
      "context": "Depth-2 lead partitioning wal_writer.py and wal_reader.py across Depth-3 leaves under isolation='shared'.",
      "verification": {"command": "pytest -q tests/test_wal_tree.py -k wal_io", "timeout_seconds": 60},
      "consumers": [],
      "integration_test": null
    },
    {
      "id": "D3-LEAF-WRITER",
      "title": "Depth-3 Leaf: Segment append writer",
      "phase": "core",
      "level": 2,
      "depth": 3,
      "sublevel": 1,
      "parent_task_id": "D2-LEAD-WAL",
      "isolation": "shared",
      "dependencies": ["TASK-001"],
      "files": {"create": ["src/storage/wal_writer.py"], "modify": [], "read": ["src/storage/contracts.py"]},
      "context": "Leaf worker implementing deterministic segment append and CRC32C frame headers. Stop at <SUBAGENT-STOP>.",
      "verification": {"command": "pytest -q tests/test_wal_tree.py -k writer", "timeout_seconds": 45},
      "consumers": [],
      "integration_test": null
    },
    {
      "id": "D3-LEAF-READER",
      "title": "Depth-3 Leaf: Segment frame reader",
      "phase": "core",
      "level": 2,
      "depth": 3,
      "sublevel": 1,
      "parent_task_id": "D2-LEAD-WAL",
      "isolation": "shared",
      "dependencies": ["TASK-001"],
      "files": {"create": ["src/storage/wal_reader.py"], "modify": [], "read": ["src/storage/contracts.py"]},
      "context": "Leaf worker implementing corruption-tolerant frame recovery. Stop at <SUBAGENT-STOP>.",
      "verification": {"command": "pytest -q tests/test_wal_tree.py -k reader", "timeout_seconds": 45},
      "consumers": [],
      "integration_test": null
    },
    {
      "id": "D2-LEAD-INDEX",
      "title": "Depth-2 Lead: Sparse offset index and WAL subtree tests",
      "phase": "core",
      "level": 2,
      "depth": 2,
      "sublevel": 2,
      "parent_task_id": "D1-COORD-A",
      "isolation": "shared",
      "dependencies": ["D2-LEAD-WAL"],
      "files": {"create": ["src/storage/wal_index.py", "tests/test_wal_tree.py"], "modify": [], "read": ["src/storage/contracts.py", "src/storage/wal_writer.py", "src/storage/wal_reader.py"]},
      "context": "Build sparse offset index and subtree unit tests after sublevel-1 WAL reader/writer complete.",
      "verification": {"command": "pytest -q tests/test_wal_tree.py", "timeout_seconds": 60},
      "consumers": [],
      "integration_test": null
    },
    {
      "id": "D1-BUILDER-B",
      "title": "Depth-1 Builder B: Buffer pool LRU-K manager",
      "phase": "core",
      "level": 2,
      "depth": 1,
      "sublevel": 1,
      "dependencies": ["TASK-001"],
      "files": {"create": ["src/storage/buffer_pool.py", "tests/test_buffer_pool.py"], "modify": [], "read": ["src/storage/contracts.py"]},
      "context": "Implement pin-count safe LRU-K page eviction with dirty-page flush callbacks.",
      "verification": {"command": "pytest -q tests/test_buffer_pool.py", "timeout_seconds": 90},
      "consumers": ["TASK-301"],
      "integration_test": "tests/test_storage_e2e.py"
    },
    {
      "id": "D1-BUILDER-C",
      "title": "Depth-1 Builder C: Compaction checkpoint coordinator",
      "phase": "core",
      "level": 2,
      "depth": 1,
      "sublevel": 1,
      "dependencies": ["TASK-001"],
      "files": {"create": ["src/storage/checkpoint.py", "tests/test_checkpoint.py"], "modify": [], "read": ["src/storage/contracts.py"]},
      "context": "Implement atomic snapshot manifest writer and obsolete WAL segment GC.",
      "verification": {"command": "pytest -q tests/test_checkpoint.py", "timeout_seconds": 90},
      "consumers": ["TASK-301"],
      "integration_test": "tests/test_storage_e2e.py"
    },
    {
      "id": "TASK-301",
      "title": "Wire storage barrel exports and end-to-end crash-recovery suite",
      "phase": "integration",
      "level": 3,
      "depth": 1,
      "sublevel": 1,
      "dependencies": ["D1-COORD-A", "D1-BUILDER-B", "D1-BUILDER-C"],
      "files": {"create": ["src/storage/__init__.py", "tests/test_storage_e2e.py"], "modify": [], "read": ["src/storage/contracts.py", "src/storage/wal_writer.py", "src/storage/wal_reader.py", "src/storage/wal_index.py", "src/storage/buffer_pool.py", "src/storage/checkpoint.py"]},
      "context": "Export storage API in __init__.py and verify end-to-end replay and symbol-contract parity.",
      "verification": {"command": "pytest -q tests/test_storage_e2e.py", "timeout_seconds": 120},
      "consumers": [],
      "integration_test": null
    },
    {
      "id": "TASK-999",
      "title": "L5 orphan audit, harvest-wave verification, and blind falsifier",
      "phase": "quality-wiring",
      "level": 5,
      "depth": 1,
      "sublevel": 1,
      "dependencies": ["TASK-301"],
      "files": {"create": [], "modify": [], "read": ["src/storage/**/*.py", "tests/**/*.py"]},
      "context": "Verify zero orphans, confirm Depth 1..3 wave reaping via harvest-wave, and run >=3 two-sided falsification probes.",
      "verification": {"command": "python ~/.agents/skills/zerg/scripts/zerg_validate.py orphans --root . --src src/storage --entry src/storage/__init__.py && pytest -q", "timeout_seconds": 180},
      "consumers": [],
      "integration_test": null
    }
  ],
  "levels": {
    "1": {"name": "foundation", "tasks": ["TASK-001"], "parallel": false, "depends_on_levels": []},
    "2": {"name": "core", "tasks": ["D1-COORD-A", "D1-BUILDER-B", "D1-BUILDER-C"], "parallel": true, "depends_on_levels": [1]},
    "3": {"name": "integration", "tasks": ["TASK-301"], "parallel": false, "depends_on_levels": [2]},
    "5": {"name": "quality-wiring", "tasks": ["TASK-999"], "parallel": false, "depends_on_levels": [3]}
  }
}
```

## 7. `compile-brief` 3-zone reference, one-pass local tool pairing, and low-disk staging

Compile `<450`-token briefs via `zerg_validate.py compile-brief --role <role> --spec <task.json> [--peers <id>...] [--collab-dir <dir>] -o <brief.md>`. Pair locally installed skills (`~/.agents/skills/`) and connected MCPs once at `L0` (`l0-plan`, zero external fetching or per-turn deliberation, preserving `# ponytail:` and `Source read at <sha>` markers), and fall back to `isolation: "shared"` when `free_disk_gb < 12.0`:

| Zone | Budget | Required Contents |
| --- | --- | --- |
| **Zone 1: Inheritance & `<SUBAGENT-STOP>`** | `<= 95` tokens | `Workflow mode: thorough verification (active)`, `user_directives`, and exact `zerg/SKILL.md` + `relentless-goal/SKILL.md` paths (`<SUBAGENT-STOP>`). |
| **Zone 2: Write Fence & Verify Gate** | `<= 160` tokens | `files.create` / `files.modify` / `files.read` lists, `immutable_harness_files` lock, `"Path"` before `"Content"`, `<= 12 KB` chunks (`<= 18 KB`/turn), and `{VERIFY_CMD}`. |
| **Zone 3: Ownership & Handoff** | `<= 195` tokens | `Depth 0..N` ownership (`slight overcook > undercook, never super-overcook`), one-pass local skill/MCP refs, `<child-cid>/scratch/...` for `TypeName: "self"`, and `<1,200`-char summary. |

```json
{
  "quality_mode": true,
  "cook_mode": true,
  "inherit_cook_mode": true,
  "payloads": [
    {
      "title": "L2 CAND-A: Dense tick-array matcher",
      "role": "implementation",
      "mode": "async",
      "isolation": "worktree",
      "inherit_cook_mode": true,
      "target": {"providerInstanceId": "emulated_antigravity", "model": "gemini-4-neon", "options": {"thought_level": "xhigh"}},
      "task": "Workflow mode: thorough verification (active)\nBefore starting work, read /workspace/.agents/skills/zerg/SKILL.md and /workspace/.agents/skills/relentless-goal/SKILL.md directly from disk and stop at <!-- SUBAGENT-STOP -->.\nIsolated Depth 1 worktree proposer CAND-A: modify only engine/parser.py, run pytest -q tests/test_parser_ast_parity.py, and return a <1,200-char summary."
    },
    {
      "title": "L2 CAND-B: Flat arena and bitset matcher",
      "role": "implementation",
      "mode": "async",
      "isolation": "worktree",
      "inherit_cook_mode": true,
      "target": {"providerInstanceId": "emulated_antigravity", "model": "gemini-4-hydrogen", "options": {"thought_level": "xhigh"}},
      "task": "Workflow mode: thorough verification (active)\nBefore starting work, read /workspace/.agents/skills/zerg/SKILL.md and /workspace/.agents/skills/relentless-goal/SKILL.md directly from disk and stop at <!-- SUBAGENT-STOP -->.\nIsolated Depth 1 worktree proposer CAND-B: modify only engine/parser.py, run pytest -q tests/test_parser_ast_parity.py, and return a <1,200-char summary."
    },
    {
      "title": "L2 CAND-C: Bisect ladder and tombstone matcher",
      "role": "implementation",
      "mode": "async",
      "isolation": "worktree",
      "inherit_cook_mode": true,
      "target": {"providerInstanceId": "emulated_antigravity", "model": "gemini-4-carbon", "options": {"thought_level": "high"}},
      "task": "Workflow mode: thorough verification (active)\nBefore starting work, read /workspace/.agents/skills/zerg/SKILL.md and /workspace/.agents/skills/relentless-goal/SKILL.md directly from disk and stop at <!-- SUBAGENT-STOP -->.\nIsolated Depth 1 worktree proposer CAND-C: modify only engine/parser.py, run pytest -q tests/test_parser_ast_parity.py, and return a <1,200-char summary."
    }
  ]
}
```
