# Stop evidence, quality-exhaustion loops, and CLI audit reference (v3.11)

Drive real end-to-end deliverable quality while holding user constraints fixed. Measure output quality rather than speed: score candidates strictly on correctness parity, boundary completeness, defect elimination, AST mutation-kill rate, rendered runtime legibility, `0.0%` table and operator parity, and mathematical precision.

Across `Depth 0..N`, infer end-to-end user intent up front and verify every edge case empirically (`slight overcook > undercook, never super-overcook`): add zero speculative bloat and stop once `0` unresolved defects and `<1%` marginal gain remain.

## 1. Lock the yardstick, ground `L0`, and checkpoint Round 1

1. **`Lane 0` fast-paths and mandatory `>=1%` `L0` gate:** Answer `non_critical` Q&A inline in `1-3` sentences (`0` subagents) and serve urgent local UIs in `<15s` (`preflight-port`). Whenever web search, papers, prior art, or visual/code references have a `>=1%` chance of helping, run `l0-plan` and inspect `prior_art_refs` on disk before `L1`.
2. **One-pass local skill and MCP pairing:** Scan locally installed skills (`~/.agents/skills/`) and connected MCP servers once at `L0` (`l0-plan`, `host-preflight`), binding relevant local tools in a single pass with zero external skill fetching, zero hardcoded shopping lists, and zero per-turn deliberation overhead.
3. **Immutable test oracles, fixtures, and `mutation-check`:** Freeze parity tests and graders in `immutable_harness_files` (`stub-contract`), verify corpora via `fixture-integrity <path> --max-duplicate-ratio 0.20 --min-lines 200`, and run `mutation-check` so tests fail on real AST mutants.
4. **Atomic Round-1 `checkpoint-deliverable` and `whole_project` scope:** Stream `>12 KB` outputs in `<= 12 KB` chunks to staging and promote Round 1 via `checkpoint-deliverable` (`os.replace`) before Round 2+. Audit `project_dimensions_audited` across web (`>= 4.5:1` contrast, `0` console errors), 3D (`0` Z-fighting), code/data, and docs unless `user_bounded`.

## 2. Uncapped 5-way routing, base+delta crossover, and `<SUBAGENT-STOP>` briefs

- **Uncapped `dag_swarm` and `scout_synth` routing (`route-plan`):** Route disjoint slices (`rho_ast < 0.35`, `b_edge >= 1`) to uncapped `N_workstreams * slices` `dag_swarm` builders (`>= 3` floor, `<= 3` files/writer), and coupled `2-10` file pipelines (`rho_ast >= 0.35`) to single-writer `scout_synth`.
- **Uncapped `tournament` crossover:** When `immutable_harness_files` is locked on coupled bottleneck files, run `K >= 3` isolated `worktree` proposers (`>= 2` non-Flash models at `high`/`xhigh`, zero upper cap on `K`) and fuse verified AST deltas via `score-tournament` + `tournament-fuse`.
- **`<450`-token briefs and uncapped `Depth 0..N` sub-swarms:** Compile briefs (`compile-brief`) with `Workflow mode: thorough verification (active)`, `user_directives`, exact `SKILL.md` paths, and `<SUBAGENT-STOP>` (`max_depth: 2` default; uncapped opt-in `>= 3` under `W(child) subseteq W(parent)` and `isolation: "shared"` on `Depth >= 2`, zero depth or node caps), reaped via `harvest-wave --require-killed`.

## 3. Two-sided `L5` falsification and `.gate_receipts.json` CLI suite

Every finished deliverable is built to survive review by a `>=2x` stronger frontier model and a first-principles MIT professor. Confirm `active_operations == []`, then run `1` or `>= 3` parallel blind `L5` verification shards (`neon`/`hydrogen` `xhigh` or `carbon` `high`, uncapped) executing `>= 3` probes on the shipped deliverable:

1. **Two-sided probe calibration (`verify-l5-probes` / `verify-probe`):** Every probe must exit `0` on the clean baseline (pruning `[BROKEN_PROBE_SELF_ORACLE_FAIL]` scratch bugs) and exit `!= 0` on the defect or mutant (`[VACUOUS_PROBE_MISSED_MUTANT]` rejected).
2. **Thermo `L5` 3-pillar graduation (`v3.11`):** Keep project code lean (`ponytail`, preserving complete tests and benchmarks) and pass all local deterministic checks 100% first; then run parallel `gemini-4-carbon` (`high`) `L5` passes compiled with `compile-brief --thermo-l5` across security/correctness (diff bugs, cross-module breaks, devex regressions, feature-gate leaks, zero unfinished research), code quality ('code judo' structural simplification, `<1k`-line decomposition, zero spaghetti growth), and empirical falsification (`thermo-audit`). Fix every defect found until `2` consecutive clean passes (`0` defects) hold.
3. **Clean-room extraction and hygiene:** Run `code-hygiene`, clean-room `verify-deliverable` (`python -I -B`), `symbol-contract`, `orphans --asset-dirs --require-pbr`, and visual `read_file` PNG checks (`check-visual-dom`, `check-spatial-3d`, `check-uv-pdf`).
4. **Receipt-emitting `cook_audit.py` gates (`<goalDir>/.gate_receipts.json`):**
   - `render-table <metrics.json> -o <table.md>` + `check-table-parity <deliverable.md> <metrics.json>`: Enforce `0.0%` numeric and `<`/`>` operator parity.
   - `check-contrast <html_or_css> --min-ratio 4.5`: Verify WCAG `>= 4.5:1` alpha-composited luminance contrast.
   - `check-prose <path> --forbid <term>` + `check-banner <reply>` + `check-encoding <path>`: Enforce plain prose rules, zero local path leaks, normal-case prose, and clean UTF-8 bytes.
   - `check-backlog <goal.json> --require-complete --cook-mode` + `stop-gate <goal.json> --require-complete --require-cook-mode --require-exhaustion --require-monotonic-scores --require-thermo-l5 --require-consecutive-clean-passes 2`: Verify ledger closure, thermo `L5` graduation, and live SHA-256 digests.

## 4. Calibrated anti-super-overcook cutoff and `Gotchas`

Log each round in `deep_optimize.exhaustion_audit` with continuous `score_before`/`score_after` chains (`>= 1` accepted round, reverting regressions). Refine only concrete defects or `>=1%` quality gains; stop immediately once `unresolved_defects == 0` and marginal gain is `<1%` (`remaining_credible_improvements == []`).

| Gotcha | Prevention and deterministic fix |
| --- | --- |
| **Skipping `L0` references or spinning on per-turn skill checks** | Run `l0-plan` whenever external references have `>=1%` upside, inspect `prior_art_refs` before `L1`, and pair local skills/MCPs once at `L0`. |
| **Round 2+ timeout leaving `0B` target output** | Stream `<= 12 KB` chunks to staging and promote Round 1 atomically via `checkpoint-deliverable` before Round 2+. |
| **Super-overcooking or broken scratch probes spinning** | Validate probes with `verify-l5-probes`, add zero speculative bloat, and stop at `0` defects and `<1%` marginal gain. |
| **Prompt-pivot amnesia or premature `L3` wakeup** | Sync asks via `backlog-sync --priority P0\|P1\|P2`, pass `check-backlog`, and run `harvest-wave --require-killed` before merging. |
| **Self-attested `goal.json` without gate execution** | Execute the real CLI gates so fresh SHA-256 digests populate `.gate_receipts.json` before `close-goal` and `stop-gate`. |
