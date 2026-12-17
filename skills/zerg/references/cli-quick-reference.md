# Validator CLI Quick Reference (v3.11)

All subcommands support `--json`.

## 1. `zerg_validate.py` (`~/.agents/skills/zerg/scripts/zerg_validate.py`)

| Subcommand | Args & Flags | Purpose |
|---|---|---|
| `route-plan` (`coupling-audit`) | `<spec> [--repo] [--cook-mode] [--strict] [--fast] [--latency-critical] [--free-disk-gb] [--min-disk-gb] [--backlog]` | Neon router; `<12G`. |
| `l0-plan` | `[<plan>] [--repo] [--skills-dir] [--mcp-dir] [--task]` | `>=1%` `L0` & local tools. |
| `graph` / `delegation` | `<graph> [--cook-mode] [--min-fanout] [--strict] [--backlog]` / `<wave> [--cook-mode] [--quality-mode] [--max-depth] [--fast] [--latency-critical] [--allow-argon] [--free-disk-gb] [--backlog]` | `D1..N`, models. |
| `backlog-sync` (`sync-backlog`) / `check-backlog` | `<goal> [--add] [--priority] [--directive] [--reopen] [--prove] [--cancel] [--cancel-evidence] [--evidence] [--depends-on] [--requires-runtime] [--runtime-verified] [--l5-verified] [--turn] [--baseline-goal]` / `<goal> [--baseline-goal] [--task-graph] [--wave] [--require-complete] [--require-verification-lane] [--require-runtime-verification] [--check-evidence-paths] [--cook-mode]` | Ledger. |
| `compile-brief` (`render-brief`) | `[<spec>] [--spec] [--role] [--write] [--read] [--peers] [--collab-dir] [--thermo-l5] [-o <out>]` | `<450`-tok briefs. |
| `scout-brief` / `stub-contract` | `<scout> [--max-tokens 600]` / `[<t>] --task-graph <g> --contract-manifest <m> --phase {pre-l2,post-l2} [--root] [--lock-manifest]` | Scouts & stubs. |
| `score-tournament` / `harvest-wave` | `<cands> [--baseline-dir] [--run-tests]` / `<wave> --brain-root [--require-outputs] [--require-killed] [--recursive-tree]` | Score; reap. |
| `worktree-plan` / `symbol-contract` | `--repo --feature [--workers] [--fail-on-dirty] [--free-disk-gb]` / `[--target] <p> (--contract \| --baseline)` | Worktrees; symbols. |
| `orphans` | `--root --src [--entry] [--asset-dirs] [--require-pbr] [--cook-mode]` | Orphans, PBR. |
| `mcp-audit` / `lattice-check` | `<log> [--mcp-root]` (`audit-mcp-transcript`) / `<spec> [--max-depth] [--hard-cap-depth] [--max-tree-nodes]` (`recursive-hierarchy`) | MCP; `D0..N` lattices. |
| `check-settle` / `audit-settled` | `<tid>... [--state-db] [--health-json] [--cid] [--shim-tag] [--quiescence-s 5]` / `[<db>] [--state-db] [--health-json]` | Live settle. |
| `code-hygiene` / `skill-lint` | `<target> [--include-tests] [--no-fail-on-todo]` / `<dir> [--skill] [--strict-ecosystem] [--mit-public-stage] [--require-openai-yaml]` | Hygiene, lint. |
| `thermo-audit` | `[<target>] [--repo] [--base-ref] [--max-file-lines] [--strict]` | Thermo `L5`. |

## 2. `cook_audit.py` (`~/.agents/skills/relentless-goal/scripts/cook_audit.py`)

| Subcommand | Args & Flags | Purpose |
|---|---|---|
| `init-goal` / `close-goal` | `<goal> --id --objective [--max-recursion-depth] [--allow-reset]` / `<goal> [--skeptic-cmd] [--require-monotonic-scores]` | Init; close. |
| `l0-plan` | `<goal> [--refs] [--query] [--required] [--no-research-rationale]` | `L0` `prior_art_refs` gate. |
| `backlog-sync` (`sync-backlog`) / `check-backlog` | `<goal> [--add] [--priority] [--directive] [--reopen] [--prove] [--cancel] [--evidence] [--runtime-verified] [--l5-verified]` / `<goal> [--baseline-goal] [--task-graph] [--wave] [--require-complete] [--cook-mode]` | Ledger. |
| `reconcile-ops` / `stop-gate` | `<goal> [--fix-in-place]` / `<goal> --require-complete --require-cook-mode --require-exhaustion [--require-monotonic-scores] [--require-thermo-l5] [--require-consecutive-clean-passes]` | Ops; stop gate. |
| `thermo-audit` | `[<target>] [--repo] [--base-ref] [--max-file-lines] [--strict]` | Security, code judo, `L5`. |
| `check-settle` / `audit-settled` | `<tid>... [--state-db] [--health-json] [--quiescence-s 5]` / `[<db>] [--state-db]` | SQLite settle. |
| `checkpoint-deliverable` | `<staging> --target <final> [--immutable-manifest]` | R1 checkpoint. |
| `host-preflight` / `preflight-port` | `<dir> [--min-disk-gb] [--check-port] [--clean-stale-probes] [--probe-connector]` / `<port> [--host] [--fallback-port-range]` | Disk & ports. |
| `mutation-check` / `verify-l5-probes` / `verify-probe` | `<target> --test-cmd [--seed-dir]` / `<probes> [--baseline-dir]` / `<dir> --probe-cmd` | Mutants & `L5`. |
| `tournament-fuse` / `diff-discriminate` / `blind-drafts` | `<primary> --inspirations --test-cmd [--ablate-hunks]` / `<c>... --target-module` / `<drafts>... -o` | Fuse; drafts. |
| `recite-state` / `log-decision` | `<goal> [--max-tokens]` / `<dir> --phase --decision --rationale --evidence-path --outcome` | State; TSV. |
| `verify-deliverable` / `fixture-integrity` | `<md> [--seed-dir] [--test-cmd] [--single-file-name]` / `<file> [--min-lines]` | Clean-room; fixtures. |
| `render-table` / `check-table-parity` | `<json> -o <table.md>` / `<md> <json>` | Table parity. |
| `verify-notebook-claims` / `check-benchmark` | `<script.py> <json> [--deliverable]` / `<bench.json> [--min-trials]` | Benchmarks. |
| `check-visual-dom` / `check-contrast` | `<target> [--min-mean-y] [--min-p95-y]` / `<target> [--min-ratio]` | DOM, WCAG. |
| `check-formal-proof` / `check-ml-quant` | `<target> [--build-cmd]` / `<target> [--metrics-json] [--require-friction]` | Proofs; ML. |
| `check-spatial-3d` / `check-uv-pdf` | `<target> [--render-sheet]` / `[--texture] [--contact-sheet] [--page-png]` | 3D; UV/PDF. |
| `check-keybindings` / `check-anchors` | `<root> [--src-dir] [--asset-dir]` (`check-assets`) / `<spec> <repo> [--require-anchors]` | Keys & SHAs. |
| `check-payload` / `check-patch-id` / `check-marker-comments` | `<path> [--max-chunk-bytes] [--max-turn-write-bytes]` / `<a> <b>` / `<before> <after>` | Chunks, order. |
| `code-hygiene` / `check-encoding` / `check-prose` / `check-banner` / `check-command` | `<t> [--include-tests]` (`silent-hazard`) / `<t> [--check-empty-turn]` / `<t> [--forbid]` / `<reply>` / `<cmd>` | Hazards, slop. |
