# Any-prompt synthesis protocol (`synthesis_studio`, v3.10)

Use `synthesis_studio` whenever `relentless-goal` and `zerg` run on a non-coding or hybrid prompt: architecture memos, system designs, deep research reports, formal proofs, study guides, product specs, or outward-facing writing.

Skip fake code linters and dummy `git init` merges on pure prose or math, and never settle for a single-pass draft. Across `Depth 0..N`, infer end-to-end user intent up front and verify every claim (`slight overcook > undercook, never super-overcook`), preparing every deliverable for audit by a `>=2x` stronger frontier model and a first-principles MIT professor.

## `<SUBAGENT-STOP>` briefs, local tool pairing, and scratch fences

- **Uncapped `Depth 0..N` briefs and `P0..P2` directives:** Compile `<450`-token 3-zone briefs (`compile-brief`) with `Workflow mode: thorough verification (active)`, `user_directives`, exact `zerg/SKILL.md` and `relentless-goal/SKILL.md` paths, and `<SUBAGENT-STOP>` (`max_recursion_depth: 2` default; uncapped opt-in `>= 3`, zero depth/node/`K` caps).
- **One-pass local skill and MCP pairing:** Scan locally installed skills (`~/.agents/skills/`) and connected MCP servers once during `L0` (`l0-plan`) and bind matching local workflows (`docx`, `pdf`, `pptx`, `xlsx`, `deep-research`, `agent-reach`) to worker briefs in one pass, with zero external skill fetching and zero per-turn deliberation tax.
- **Write fences, normal-case prose, and reaping:** Enforce `W(child) subseteq W(parent)` and disjoint sibling scratch paths, stream `>12 KB` drafts in `<= 12 KB` chunks (`Overwrite: true` chunk 1), keep normal-case prose (`check-banner`, `check-encoding`), and run `harvest-wave --require-killed` + `kill_all` before advancing.

## Six-stage `synthesis_studio` pipeline

1. **Stage `L0` (`>=1%` web, prior-art, and reference gate):** Whenever external web search (`search_web`, `deep-research`, `agent-reach`), papers, prior art, or visual/layout references have even a `>=1%` chance of helping, run `l0-plan` and fan out `>= 3` non-Flash `L0` scouts before `L1`, saving and inspecting `prior_art_refs` on disk.
2. **Stage `L1` (Anchored rubric, math script, and ledger lock):** Sync `user_directives` and `request_ledger` (`backlog-sync --priority P0|P1|P2 --directive`), then lock a behavioral Python rubric script in `scratch/` (`--self-test`) checking failure/capacity math, `render-table` -> `check-table-parity`, `check-contrast --min-ratio 4.5`, and `check-prose`.
3. **Stage `L2` (Uncapped `high`/`xhigh` proposers, `K >= 3`):** Spawn `K >= 3` parallel `emulated_antigravity` proposers (scaling uncapped with `N_workstreams * slices`, zero upper cap on `K`) across `>= 2` non-Flash models (`neon` `xhigh`, `hydrogen` `xhigh`, `carbon` `high`) into disjoint `scratch/draft_*.md` files from orthogonal technical lenses.
4. **Stage `L3` / `L4` (`blind-drafts` critique and Round-1 checkpoint):** Strip model/lens labels into `blind_1..K.md` via `cook_audit.py blind-drafts` for blind `L3` scoring. An `L4` synthesizer fuses proven mechanisms into staging, emits tables via `render-table`, runs the `L1` math script + `check-table-parity` + `check-prose`, and runs `checkpoint-deliverable`.
5. **Stage `L5` (Deliverable-only blind skeptic shards):** After `harvest-wave --require-killed` (`active_operations == []`), dispatch `1` or `>= 3` parallel blind read-only `L5` shards (uncapped) to recalculate every formula in Python, run clean-room `verify-deliverable` (`python -I -B`) and `verify-l5-probes`, and record fresh `.gate_receipts.json` hashes.
6. **Stage `L6` (Calibrated anti-super-overcook cutoff):** Record `score_before`/`score_after` in `exhaustion_audit` and refine only real defects or `>=1%` quality gains. Stop immediately once `unresolved_defects == 0` and marginal gain is `<1%` (`remaining_credible_improvements == []`), passing `check-backlog --require-complete` and `stop-gate`.
