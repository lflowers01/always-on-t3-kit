# Durable state and handoff (`goal.json`, v3.10)

Keep one canonical checkpoint at `work/goals/<goal-slug>/goal.json` (or `<artifactDir>/scratch/goal.json` for zero-footprint runs), paired with `<goalDir>/.gate_receipts.json` and `task_graph_path`. Update `goal.json` at real phase transitions: kickoff (`init-goal`), `L0` grounding (`l0-plan`), `backlog-sync`, Round-1 `checkpoint-deliverable`, wave harvest, and final `L5` `stop-gate`.

## Canonical v3.10 `goal.json` schema (validated by `cook_audit.py stop-gate` and `check-backlog`)

```json
{
  "id": "parser-rfc-compliance-100x",
  "objective": "Achieve 100% RFC parity, zero malformed-input crashes, and >=95% mutation-kill coverage in engine/parser.py with zero added dependencies",
  "revision": 7,
  "status": "complete",
  "task_graph_path": ".gsd/specs/parser-rfc-compliance-100x/task-graph.json",
  "cook_mode": {
    "active": true,
    "sticky_until_explicit_disable": true,
    "inherit_to_subagents": true,
    "max_recursion_depth": 2,
    "deactivated_by_user": false
  },
  "scope_mode": "whole_project",
  "context_mode": "zero_shot_grounded",
  "prior_art_refs": ["scratch/prior-art/rfc-parser-precedents.md"],
  "project_dimensions_audited": [
    "lexer_state_machine_and_utf8_offsets",
    "ast_validator_and_rfc_parity",
    "malformed_input_recovery_and_cli_diagnostics",
    "adversarial_fuzz_and_mutation_suite"
  ],
  "constraints": [
    "Measure output quality, never speed: score strictly on RFC compliance, malformed-input safety, mutation-kill coverage, and zero unresolved defects",
    "Run non-Flash emulated_antigravity workers (carbon high or neon/hydrogen xhigh) across Depth 0..N with >= 3 worker floors and zero hard upper caps on agents, depth, nodes, K, or L5 shards",
    "Calibrate stopping: slight overcook beats undercook, never super-overcook (stop at 0 defects and <1% marginal gain with zero bloat)",
    "Zero new external dependencies"
  ],
  "scope_revisions": [],
  "user_directives": [
    "Infer end-to-end user intent across Depth 0..N and verify every edge case empirically",
    "Collect and inspect prior_art_refs via l0-plan whenever external references have >=1% chance of helping",
    "Use locally installed skills and connected MCPs paired once at L0 with zero external fetching"
  ],
  "ledger_history_ids": ["REQ-001", "REQ-002"],
  "request_ledger": [
    {
      "id": "REQ-001",
      "priority": "P0",
      "added_turn": 1,
      "summary": "Implement RFC-compliant parser and CLI diagnostics",
      "workstream_id": "ws-parser-core",
      "status": "proven",
      "depends_on": [],
      "requires_runtime_verification": false,
      "runtime_verified": false,
      "verified_by_l5": true,
      "open_defects": [],
      "evidence": ["engine/parser.py", "tests/test_parser_rfc_parity.py"]
    },
    {
      "id": "REQ-002",
      "priority": "P1",
      "added_turn": 2,
      "summary": "Add 5,000-input adversarial fuzz suite and AST mutation check",
      "workstream_id": "ws-parser-qa",
      "status": "proven",
      "depends_on": ["REQ-001"],
      "requires_runtime_verification": false,
      "runtime_verified": false,
      "verified_by_l5": true,
      "open_defects": [],
      "evidence": ["benchmarks/results/cand_a_r2_quality.json"]
    }
  ],
  "criteria": [
    {
      "id": "C1",
      "acceptance": "Immutable RFC parity oracle, AST mutation-check suite, and realistic corpus locked before candidate edits",
      "status": "proven",
      "evidence": ["tests/test_parser_rfc_parity.py", "benchmarks/eval_parser_quality.py"]
    },
    {
      "id": "C2",
      "acceptance": "100% pass rate across 5,000 held-out adversarial inputs, >=95% mutation-kill score, zero orphan modules, and fresh SHA-256 gate receipts",
      "status": "proven",
      "evidence": ["benchmarks/results/cand_a_r2_quality.json", "scratch/skeptic_r2_report.md"]
    }
  ],
  "attempts": [
    {
      "hypothesis": "Explicit state-machine tokenizer + base-plus-delta tournament crossover eliminates silent truncation and malformed recovery bugs",
      "action": "Scored 3 isolated worktree candidates via score-tournament in Round 1, checkpointed engine/parser.py, and closed 4-byte UTF-8 column offsets in Round 2",
      "result": "Round 1 reached 0.984 adversarial parity; Round 2 reached 1.000 parity (up from 0.614 baseline) and 0.975 mutation-kill score",
      "evidence": "benchmarks/results/cand_a_r2_quality.json"
    }
  ],
  "deep_optimize": {
    "metric": "Adversarial RFC quality & parity pass rate (maximize, 0.0 to 1.0)",
    "baseline": {"value": 0.614, "verified": true},
    "best_verified": {"value": 1.0, "candidate_id": "CAND-A-R2"},
    "end_to_end_verified": true,
    "candidates": [
      {"id": "CAND-A", "mechanism": "Explicit state-machine + strict AST validator", "disposition": "tested"},
      {"id": "CAND-B", "mechanism": "Pratt parser + recovery table", "disposition": "tested"},
      {"id": "CAND-C", "mechanism": "Table-driven lexer + stack grammar", "disposition": "tested"}
    ],
    "skeptic_pass": {
      "independent": true,
      "provider": "emulated_antigravity",
      "model": "gemini-4-neon",
      "thought_level": "xhigh",
      "executed_commands": [
        "pytest -q tests/test_parser_rfc_parity.py",
        "python benchmarks/eval_parser_quality.py --adversarial --mutation-check",
        "python ~/.agents/skills/zerg/scripts/zerg_validate.py orphans --root . --src engine --entry engine/parser.py"
      ],
      "unresolved_defects": 0
    },
    "exhaustion_audit": {
      "rounds_completed": 2,
      "monotonic_score_check": true,
      "rounds": [
        {
          "round": 1,
          "question": "What specific flaw, unhandled edge case, weaker section, missing visual/runtime check, or architectural improvement can still make this output better?",
          "findings": ["Truncated 4-byte UTF-8 sequence inside quoted literal reported column off by 1"],
          "action": "Checkpointed Round-1 output, then ran targeted lexer byte-index fix and property fuzz tests",
          "verified_delta": "Adversarial pass rate rose from 0.984 to 1.000; mutation-kill rose from 0.925 to 0.975",
          "score_before": 0.984,
          "score_after": 1.0
        },
        {
          "round": 2,
          "question": "What specific flaw, unhandled edge case, weaker section, missing visual/runtime check, or architectural improvement can still make this output better?",
          "findings": [],
          "action": "Re-ran 5,000-input adversarial suite, verify-l5-probes two-sided oracle, orphan check, and blind neon xhigh L5 skeptic pass",
          "verified_delta": "1.000 parity held across all boundary classes; 0 defects and <1% marginal gain remain",
          "score_before": 1.0,
          "score_after": 1.0
        }
      ],
      "remaining_credible_improvements": []
    },
    "stop_outcome": "target_verified"
  },
  "active_operations": [],
  "pending_input": null,
  "resume_when": "Completed; sticky cook_mode remains armed for follow-up turns",
  "next_action": ""
}
```

## Cumulative `user_directives`, `request_ledger` (`P0..P2`), and `stop-gate` rules

1. **Append-only `request_ledger` and `user_directives`:** Sync asks and rules via `backlog-sync <goal.json> --add <ID:Summary> --priority P0|P1|P2 --directive "<rule>"` (`init-goal` merges prior items unless `--allow-reset`). Unblock `P0` first while running all unblocked `P0..P2` items in parallel; reopen bugs via `--reopen` and require `--cancel-evidence`.
2. **Sticky `cook_mode` and uncapped `Depth 0..N`:** Keep `cook_mode.active: true` latched in normal-case prose (`check-banner`) until explicit user disable. Default `max_recursion_depth` is `2` with uncapped opt-in `>= 3` across `Depth 0..N` (`isolation: "shared"` on `Depth >= 2`, `W(child) subseteq W(parent)`), and zero hard caps on agents, depth, nodes, `K`, or `L5` shards.
3. **Mandatory `>=1%` `L0` gate and one-pass local tools:** Whenever web search, papers, prior art, or visual/code references have a `>=1%` chance of helping, run `l0-plan` and inspect `prior_art_refs` on disk before `L1`. Pair locally installed skills and connected MCPs once at `L0` with zero external fetching or per-turn deliberation overhead.
4. **R1 checkpoint, `check-backlog`, and calibrated cutoff:** Promote Round 1 via `checkpoint-deliverable` and record SHA-256 `.gate_receipts.json` hashes. Reap children (`harvest-wave --require-killed`), pass `check-backlog --require-complete --cook-mode`, and stop at `0` defects and `<1%` marginal gain (`slight overcook > undercook, never super-overcook`) via `stop-gate`.

## Allowed statuses and resume checklist

- **Goal `status`:** `active`, `waiting` (`>= 1` live handle in `active_operations`), `needs_input`, `paused` (user-instructed only), `complete`.
- **Ledger `status` (`--priority P0|P1|P2`):** `pending`, `in_progress`, `reopened`, `blocked`, `proven` (`evidence` + `verified_by_l5: true`), `cancelled` (`cancel_evidence`).
- **Criterion `status`:** `proven` (on-disk `evidence` with `size_bytes > 0`), `in_progress`, `partial`, `unverified`, `contradicted`.
- **On resume:** Run `recite-state`, preserve active `cook_mode` and `user_directives`, inspect `.checkpoint_r1.json` and `active_operations`, and continue from `next_action`.
