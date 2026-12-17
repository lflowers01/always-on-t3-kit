---
name: relentless-goal
description: "Use when tackling substantial, multi-deliverable, or high-rigor tasks where quality depends on inspecting, testing, synthesizing, iteratively refining, or proving the result, even if the user does not name this skill, or when the user invokes relentless goal, zerg mega cook mode, full zerg epic mode, epic mode, full cook, full cook mode, mega cook, cook mode, insane mode, full insane mode, beast mode, full beast mode, zerg crazy mode, god mode, deep optimization, quality exhaustion, 100x, or proof of stopping. Skip trivial lookups."
---

# Relentless Goal

Drive deliverables to verified, monotonic gains with `L0` grounding, `request_ledger` tracking, two-sided `L5` falsification, and calibrated stopping.

## Shared Core Invariants

1. **Intent, non-quitting persistence & calibration (`Depth 0..N`):** Infer end-to-end intent, debug blockers systematically until proven best (`slight overcook > undercook`, `>=2x` audit), without super-overcooking: zero bloat, stop at `0` defects and `<1%` marginal gain. Start in normal prose (`check-banner`).
2. **`>=1%` `L0` research gate (`Depth 0..N`):** Before building, designing, proving, or drafting, if web search (`search_web`, `deep-research`, `agent-reach`), papers, prior art, or references have `>=1%` chance of helping, inspect them first and save `prior_art_refs` before `L1`.
3. **Total memory, `P0->P2` triage & zero pivot amnesia (`Depth 0..N`):** Honor `USER.md`, `memory/*.md`, and append-only `user_directives` + `request_ledger` (`backlog-sync`); triage `P0` blockers ahead of `P1`/`P2` without dropping or starving tasks across prompt pivots.
4. **Uncapped scale, Neon default & peer collab (`Depth 0..N`):** Zero caps on agents, depth, nodes, `K`, `L5`, or models (swarm default `gemini-4-neon` `xhigh`; `gemini-4-carbon` `high` for complex/perfection work, never urgent; `gemini-4-hydrogen` `xhigh` for simple/fast tasks; forbid `*flash*`/`flash_lite`; `argon` explicit ask only). Sync peers via `send_message`, `t3_thread_send`, or `<collab_dir>`.
5. **One-pass local skill/MCP pairing (`Depth 0..N`):** Pair local skills and MCP tools in one pass without external fetching or per-turn deliberation waste.
6. **Write fence, `<= 12 KB` chunks & hygiene:** Put `"Path"` first (`"Target"` before `"Replacement"`), keep writes `<= 12 KB` (`<= 18 KB`/turn; `Overwrite: true` chunk 1, `Append: true` `2..N`), edit only assigned paths (never `immutable_harness_files`), use `.py` over `>3`-stmt `python -c`, `sleep`, or raw `blocked/*.txt` reads, and verify before `send_message`.

<!-- SUBAGENT-STOP: Leaf workers (depth >= 1 without child delegation) stop reading here and execute their compiled role brief -->

## 1. `Lane 0`, `L0` Research, Cumulative Backlog & Uncapped Routing

- **`Lane 0` & `L0` research:** Reply to `"non_critical"` Q&A in `1-3` sentences (`0` subagents, `cook_mode.active: true`) and open UIs in `<15s` (`preflight-port`). At `>=1%` research benefit, run `l0-plan`, dispatch `L0` scouts, and save `prior_art_refs` before `L1`.
- **`request_ledger` & `P0->P2` triage:** Track prompts and rules in `goal.json` via `backlog-sync`/`check-backlog` (`--priority`, `--directive`, `--backlog <goal.json>`; `init-goal` merges tasks unless `--allow-reset`; `recite-state` lists open IDs). Unblock `P0` first while running unblocked `P0..P2` in parallel; reopen on bug reports.
- **Uncapped router & disk fallback:** Route via `route-plan` (`scout_synth`, `dag_swarm`, `tournament`, `synthesis_studio`, `run_workflow`) with `>= 3` floor and uncapped `N_workstreams * slices` builders/sub-swarms. Below `12.0 GB` disk (`host-preflight --clean-stale-probes`), use `isolation: "shared"` over disjoint `owned_writes`.
- **Lifecycle & boundary:** Run `init-goal`, `reconcile-ops`, `close-goal`, `stop-gate`. Keep `delegate_task` visible (`TypeName="self"` -> `<child-cid>/scratch/`), pass `check-settle` before `settle`, skip `brainstorming`, apply `ponytail` on project code (keeping complete tests/benchmarks), honor `[MCP-STEER]`, state limits calmly.

## 2. Checkpoints, Domain CLI Gates & `.gate_receipts.json`

- **Yardstick, R1 & fuse:** Freeze `immutable_harness_files` (`stub-contract`), run `fixture-integrity` + `mutation-check`, promote R1 via `checkpoint-deliverable`, and fuse deltas via `score-tournament` + `tournament-fuse` (`>= 1` inspirations).
- **Clean-room & provenance:** Run `verify-deliverable` (`python -I -B`), `code-hygiene`, `render-table` + `check-table-parity`, `verify-notebook-claims`, `check-benchmark`, `check-anchors`, `check-payload`, and `check-prose`.
- **Domain & local tools:** Run domain gates (`check-visual-dom`, `check-contrast`, `check-formal-proof`, `check-ml-quant`, `check-spatial-3d`, `check-uv-pdf`, `check-keybindings`, `orphans --asset-dirs --require-pbr`) and live runtime QA; pass local `SKILL.md`/MCP paths on clear matches (`# ponytail:`, `Source read at <sha>`, `skill-lint`), keeping copyleft skills outside MIT repos.

## 3. Parallel `L5` Falsification & Anti-Super-Overcook `stop-gate`

- **Parallel `L5` & graduation:** Run `1` or `>= 3` `L5`/QA shards with builders and post-`harvest-wave --require-killed` (`neon` `xhigh` default, `carbon` `high` complex), via `verify-l5-probes`/`verify-probe` (`>= 2` clean passes).
- **Thermo `L5` graduation (`v3.11`):** Pass deterministic checks 100% first, then run parallel `gemini-4-carbon` (`high`) security/correctness, code-quality ('code judo', `<1k`-line splits), and falsification passes (`thermo-audit`, `stop-gate --require-thermo-l5 --require-consecutive-clean-passes 2`) until `2` consecutive clean passes (`0` defects) hold.
- **Calibrated `stop-gate`:** Enforce `score_before`/`score_after` chains (`--require-monotonic-scores`), `.gate_receipts.json`, and `check-backlog --require-complete`. Stop at `unresolved_defects == 0` and `remaining_credible_improvements == []` (`stop-gate <goal.json> --require-complete --require-cook-mode --require-exhaustion`) with `<1%` gain cutoff.
- **References:** [CLI Quick Ref](references/cli-quick-reference.md) | [Stop evidence](references/optimization-and-stop-evidence.md) | [Synthesis](references/any-prompt-synthesis-protocol.md) | [State](references/state-and-handoff.md) | [Regressions](references/persistence-regressions.md) | [Research](references/research-basis.md).
