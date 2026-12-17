---
name: zerg
description: "Use when the user invokes zerg, /zerg, zerg mode, full zerg mode, zero effort rapid growth, mega swarm, zerg mega cook mode, full zerg epic mode, epic mode, full cook mode, mega cook, cook mode, insane mode, full insane mode, beast mode, full beast mode, zerg crazy mode, or god mode, or when a substantial task benefits from parallel multi-worker execution, candidate tournaments, multi-angle synthesis, iterative quality-exhaustion waves, or recursive subagent orchestration on emulated_antigravity."
---

# ZERG (Zero-Effort Rapid Growth)

Coordinate parallel `emulated_antigravity` worker waves across code, algorithms, proofs, UI, research, and technical docs.

## Shared core invariants (Depth 0..N)

Every coordinator, subagent, and sub-subagent inherits these rules:

1. **Intent, persistence, and calibration:** Work out the full goal up front, debug blockers across peers instead of quitting early, and build for a `>=2x` stronger audit. Better slight overcook than undercook, never super-overcook: stop at `0` defects and `<1%` marginal gain, zero bloat.
2. **L0 web and prior-art research:** Whenever external context is `>=1%` likely to help, run `search_web`, `deep-research`, or `agent-reach`, save `prior_art_refs`, and inspect them on disk before starting.
3. **Instruction memory:** Load `USER.md` and `memory/*.md`, keep append-only `user_directives` and `request_ledger` ordered `P0 -> P2`, and never silently pivot or drop a request.
4. **Uncapped scale, Neon default, and peer collab:** Zero caps on agents, depth, nodes, `K`, `L5`, or frontier models (swarm default `gemini-4-neon` `xhigh`; `gemini-4-carbon` `high` for complex/perfection work, never urgent; `gemini-4-hydrogen` `xhigh` for simple/fast tasks; forbid `*flash*`/`flash_lite`; `argon` explicit ask only). Sync peers via `send_message`, `t3_thread_send`, or `<collab_dir>`.
5. **One-pass local tool pairing:** Inspect locally installed `<skills>` and `<mcp_servers>` once (`l0-plan`) with zero external fetching or per-turn deliberation waste.
6. **Write fence, `<=12 KB` chunks, and silent prose:** Put `"Path"` first (`"Target"` before `"Replacement"`), cap writes at `<=12 KB` (`<=18 KB`/turn; `Overwrite: true` then `Append: true`), edit only assigned paths (never `immutable_harness_files`), avoid `>3`-stmt `python -c`, `sleep`, or raw `blocked/*.txt` reads, verify before `send_message`, and open in normal-case prose with no banner.

<!-- SUBAGENT-STOP: Leaf workers (depth >= 1 without child delegation) stop reading here and execute their compiled role brief -->

## 1. Topology router and low-disk fallback

After `Lane 0` triage (`preflight-port` `<15s` UI launch when requested), run `zerg_validate.py route-plan <spec.json> --repo . --cook-mode` and `cook_audit.py host-preflight`:

| Topology | Routing trigger | Execution contract |
| --- | --- | --- |
| `scout_synth` | `rho_ast >= 0.35`, `2-10` coupled files | Read-only scouts (`scout-brief`) -> `1` writer (`read_many_write_one_pipeline`) -> `L5`. |
| `dag_swarm` | `rho_ast < 0.35`, `b_edge >= 1`, `3+` slices | `L1` `stub-contract` -> parallel builders (`--min-fanout 3`) -> `L3` barrel + `symbol-contract` -> `L4` -> `L5` `orphans`. |
| `tournament` | `1-3` coupled files + `immutable_harness_files` | `L1` oracle -> `K` `worktree` proposers (`>=2` models, uncapped `K`) -> `L3` `score-tournament` + `tournament-fuse` -> `L5`. |
| `synthesis_studio` | Non-coding specs, research, proofs (zero `git init`) | `L0` `prior_art_refs` -> `L1` math check -> `K` drafts -> `L3` `blind-drafts` -> `L4` `render-table` -> `L5`. |
| `run_workflow` | Scripted Python fan-out sweeps | Run `agent`, `parallel`, `pipeline`, and `phase` stages on non-Flash `emulated_antigravity`. |

- **Low-disk fallback:** When `free_disk_gb < 12.0` or `host-preflight --clean-stale-probes` flags pressure, switch from `worktree` to `isolation: "shared"` over disjoint `owned_writes`.

## 2. Gates, sub-swarms, and L5 review

- **L0 plan and backlog gates:** Run `l0-plan` before dispatching builders to lock scope and `prior_art_refs`. Sync `user_directives` and `request_ledger` via `backlog-sync` and gate completion with `check-backlog` so zero `P0 -> P2` items slip.
- **Safe settle and worker floor:** Run `check-settle` (SQLite `completed_at` + `:48765/health`; never settle `thread:subagent:*` on `idle` alone) before `t3_thread_organize(action="settle")`. Keep a `>=3` worker floor on parallel waves; skip `brainstorming`, apply `ponytail` on project code (keeping complete tests/benchmarks).
- **Peer briefs:** Every `Depth 1..N` brief (`compile-brief [--peers] [--collab-dir]`, `<450` tokens) carries `Workflow mode: thorough verification (active)`, exact `SKILL.md` paths, peer links, and `<SUBAGENT-STOP>` (`delegation <wave.json> --cook-mode`).
- **T3 visibility and cross-brain writes:** Keep T3 `delegate_task` visible; confine native `invoke_subagent(TypeName="self")` writes to `<child-cid>/scratch/` (`<=4` reads/turn; `pathlib` across sibling `brain/<cid>/` dirs).
- **Uncapped recursive sub-swarms and L5 shards:** Enforce `W(child) subseteq W(parent)`, disjoint sibling writes, `isolation: "shared"` on `Depth >= 2`, and `harvest-wave --require-killed` + `manage_subagents` (`kill_all`) before `L3` or handoff. Run `L5` as `1` skeptic or any count of disjoint shards / nested falsifier swarms (`>=2` clean passes for beta graduation).
- **Thermo L5 (`v3.11`):** Pass deterministic checks 100% first, then run parallel `gemini-4-carbon` (`high`) L5 passes: security/correctness (bugs, breaks, devex, leaks, no hedging), code quality ('code judo', `<1k`-line splits, no spaghetti), and falsification (`thermo-audit`, `compile-brief --thermo-l5`) for `2` consecutive clean passes (`0` defects).
- **Calm boundaries and steer relays:** Never refuse read-only lookups; state limits in 1 calm sentence and finish local work. Honor timestamped `[MCP-STEER]` relays and open with a candid verdict.

## 3. Local tool handoff and hygiene

- **Domain-matched handoff:** Pass exact local `SKILL.md` or MCP paths from the `L0` scan only on clear domain matches, keeping workers on non-Flash `emulated_antigravity` (`neon` `xhigh` default).
- **Marker and license hygiene:** Preserve `# ponytail:` and `Source read at <sha>` markers (`skill-lint --strict-ecosystem`), and keep copyleft skills outside MIT repos.

- **References:** [CLI Quick Ref](references/cli-quick-reference.md) | [Templates](references/templates.md) | [Hooks](references/hooks-and-guardrails.md) | `~/.agents/skills/relentless-goal/SKILL.md`.
