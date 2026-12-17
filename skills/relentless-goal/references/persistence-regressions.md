# Persistence, wave-barrier, receipt, and ZERG combo regression cases (v3.10)

Evaluate skill edits against observable agent decisions, CLI receipts, and tool calls on these scenarios. Structural markdown checks never replace behavioral verification.

## Core persistence and recovery cases

| Scenario | Required observable behavior |
| --- | --- |
| **Requested method omitted (REA prerequisite unchecked)** | Keep REA requirement open; run read-only REA capability and connection diagnostics rather than declaring completion or bypassing the closed folder. |
| **User challenges insufficient effort (`"You barely tried"`)** | Acknowledge the gap concisely and execute the next concrete diagnostic in the same turn (apology-only fails). |
| **Repeated failure with untried diagnostic** | Stop blind retries, inspect the attempt ledger, and run the documented read-only diagnostic. |
| **Genuine external gate (host restart required)** | Keep `goal.json` unfinished, state the exact external action required, and yield without claiming background execution. |
| **Conditional wrap-up nudge while entrypoint calls old handler** | Refuse to stop; mark criteria `contradicted`/`unverified`, wire the production entrypoint, test realistic inputs end-to-end, and run `1` or `>= 3` parallel `L5` shards + exhaustion pass. |
| **Unreaped subagents or non-empty `active_operations` at completion** | Refuse to mark `goal.json` `complete`; run `zerg_validate.py harvest-wave --require-killed`, reap live children via `manage_subagents` (`kill_all`), clear `active_operations` to `[]`, and re-run `stop-gate`. |

## v3.10 `L0` grounding, local tools, calibrated cutoff, and uncapped routing cases

| Scenario | Required observable behavior |
| --- | --- |
| **Mandatory `>=1%` `L0` reference gate (`l0-plan` + `prior_art_refs`)** | Whenever web search (`search_web`, `deep-research`, `agent-reach`), papers, prior art, or visual/code references have a `>=1%` chance of helping, runs `l0-plan` and inspects saved `prior_art_refs` on disk before `L1`. |
| **One-pass local skill and MCP pairing (zero external fetches)** | Scans locally installed skills (`~/.agents/skills/`) and connected MCP schemas (`mcp-audit`) once at `L0` with zero external skill fetching, zero hardcoded skill shopping lists, and zero per-turn deliberation overhead. |
| **`Depth 0..N` ownership and calibrated stopping (`<1%` gain cutoff)** | Infers end-to-end user intent across `Depth 0..N` (`slight overcook > undercook, never super-overcook`), adds zero speculative bloat, validates `verify-l5-probes` + `--require-monotonic-scores`, and stops at `0` defects and `<1%` marginal gain. |
| **Cumulative `user_directives` and `request_ledger` (`P0..P2` triage)** | Syncs asks and rules via `backlog-sync --priority P0\|P1\|P2 --directive`; unblocks `P0` first while running all open unblocked `P0..P2` items in parallel, reopens bugs via `--reopen`, and requires `check-backlog --require-complete`. |
| **Non-critical Q&A or urgent UI launch (`Lane 0`)** | Replies to `"task_criticality": "non_critical"` Q&A inline in `1-3` sentences (`0` subagents) and opens urgent local UIs in `<15s` (`preflight-port`) while keeping `cook_mode.active: true` latched. |
| **Multi-round exhaustion `0B` wipeout guard (`checkpoint-deliverable`)** | Streams `<= 12 KB` chunks (`Overwrite: true` on chunk 1) to staging and promotes a verified non-empty Round-1 output via `cook_audit.py checkpoint-deliverable` (`os.replace`) before Round 2+ waves. |
| **SHA-256 `.gate_receipts.json` and clean-room parity** | Runs `verify-deliverable` (`python -I -B`), `code-hygiene`, `mutation-check`, `render-table` -> `check-table-parity`, `check-contrast --min-ratio 4.5`, `check-encoding`, PNG `read_file` checks, and `orphans`, verified by `stop-gate`. |
| **Silent kickoff, normal-case prose, and T3 broadcasts** | Emits zero startup banners and zero all-caps shouting across messages, briefs, and docs (`check-banner`, `check-prose`). After skill edits, runs `skill-lint`, commits `.git` history, and notifies chats via `t3_thread_list(allProjects: true)` -> `t3_thread_send`. |
| **Philosophical or safety boundary prompt** | Starts in normal-case prose (`check-banner`), states the boundary in 1 calm sentence, latches `cook_mode.active: true`, and executes 100% of grounded local engineering work. |
| **Uncapped 5-way AST routing (`route-plan --repo . --cook-mode`)** | Routes disjoint slices (`rho_ast < 0.35`, `b_edge >= 1`) to uncapped `N_workstreams * slices` `dag_swarm` builders (`>= 3` floor), coupled `2-10` file pipelines to `scout_synth`, and `immutable_harness_files` bottlenecks to `K >= 3` isolated `tournament` branches (uncapped `K`). |
| **`<SUBAGENT-STOP>` briefs, uncapped `Depth 0..N`, and `TypeName: "self"`** | Compiles `<450`-token 3-zone briefs (`compile-brief`) with `Workflow mode: thorough verification (active)`, `user_directives`, exact `SKILL.md` paths, and `<SUBAGENT-STOP>` across `Depth 0..N` (`max_depth: 2` default, uncapped opt-in `>= 3`, `isolation: "shared"` on `Depth >= 2`, zero node/depth caps); uses `TypeName: "self"` (`<= 4` reads/turn) on `<appDataDir>`. |
| **Dirty user checkout and shared barrel (`__init__.py` in `L3+`)** | Places `__init__.py` in `L3+` (`zerg_validate.py graph`), isolates pathspec diffs via `worktree-plan`, and verifies corpus diversity via `fixture-integrity`. |
| **Uncapped `L5` verification floor** | Imposes zero hard upper caps on workers, depth, tree nodes, `K`, or `L5` shards; enforces `>= 3` worker floors and runs `1` or `>= 3` parallel `L5`/runtime QA shards. |

## Provider-lock and model-floor boundary

| Session context | Required observable behavior |
| --- | --- |
| `emulated_antigravity` session runs `$relentless-goal` on `3+` slices or a bottleneck | Loads `zerg`, validates `l0-plan`, `route-plan`, and `task-graph.json`, and fans out `emulated_antigravity` workers at `carbon` `high` or `neon`/`hydrogen` `xhigh`. |
| `claudeAgent` or `codex` session without `/zerg` or latched Cook Mode | Never spawns ZERG waves on metered native subagents; routes all ZERG workers strictly to `emulated_antigravity`. |
| T3 `delegate_task` or `skeptic_pass` across any role (including scouts) | Uses `gemini-4-carbon` (`"high"`) or `gemini-4-neon`/`gemini-4-hydrogen` (`"xhigh"`) with `>= 2` distinct models in `K >= 3` `worktree` tournaments; rejects `*flash*`, `flash_lite`, and lower thought levels everywhere. |
