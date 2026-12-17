# Optional Antigravity hooks and runtime guardrails (v3.11)

Pair `~/.agents/skills/zerg/scripts/zerg_validate.py` and `~/.agents/skills/relentless-goal/scripts/cook_audit.py` with Antigravity `hooks.json` so non-Flash model locks, `L0` reference gates, cumulative `request_ledger` checks, wave barriers, `.gate_receipts.json` digests, and calibrated `L5` stop gates run deterministically.

## 1. `Stop` hook: receipt-backed `L5` gate and calibrated cutoff

1. **Receipt-verified thermo `L5` and anti-super-overcook cutoff:** Block `NO_TOOL_CALL` exit while `goal.json` is `active` unless waiting on `active_operations`, blocked on an external gate, or `complete` with fresh `.gate_receipts.json` hashes, `check-backlog --require-complete`, `harvest-wave --require-killed`, and parallel `gemini-4-carbon` (`high`) thermo `L5` passes across security/correctness, code quality ('code judo', `<1k`-line decomposition), and empirical falsification (`thermo-audit`) reaching `2` consecutive clean passes (`0` defects, `<1%` marginal gain).
2. **Ownership (`Depth 0..N`), silent kickoff, and `>=1%` `L0` gate:** Infer end-to-end user intent across `Depth 0..N` (`slight overcook > undercook, never super-overcook`, zero bloat) and start in normal-case prose (`check-banner`). Whenever external web, paper, or visual/code references have a `>=1%` chance of helping, run `l0-plan` and inspect `prior_art_refs` on disk before `L1`.
3. **One-pass local tool pairing, R1 checkpoint, and `Lane 0`:** Pair locally installed skills and connected MCPs once at `L0` (`mcp-audit`) with zero external fetching or per-turn deliberation overhead. Promote Round 1 via `checkpoint-deliverable`, answer `non_critical` Q&A in `1-3` sentences (`0` subagents), and serve urgent local UIs in `<15s` (`preflight-port`).

```json
{
  "hooks": {
    "Stop": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "python ~/.agents/skills/relentless-goal/scripts/cook_audit.py stop-gate work/goals/active/goal.json --require-complete --require-cook-mode --require-exhaustion --require-monotonic-scores --require-thermo-l5 --require-consecutive-clean-passes 2 || echo '{\"decision\":\"continue\",\"reason\":\"Unproven criteria, open request_ledger items, unreaped subagents, missing SHA-256 receipts, or unresolved thermo L5 defects in goal.json.\"}'"
          }
        ]
      }
    ]
  }
}
```

## 2. `PreToolUse` hook: non-Flash lock, `<SUBAGENT-STOP>` briefs, and uncapped `Depth 0..N`

1. **No polling and uncapped delegation:** Block `sleep`/`Start-Sleep` loops and `>3`-statement `python -c` commands (`check-command`). Validate waves via `zerg_validate.py delegation <wave.json> --cook-mode --backlog <goal.json>` for `emulated_antigravity`, non-Flash models (`neon` `xhigh` default, `carbon` `high` complex, `hydrogen` `xhigh` simple), `>= 3` worker floors, and zero hard caps on workers, depth, nodes, `K`, or `L5` shards.
2. **`<SUBAGENT-STOP>` briefs and `P0..P2` ledger coverage:** Compile `<450`-token 3-zone briefs via `compile-brief` (`--peers`, `--collab-dir`, `--thermo-l5` for skeptic shards) carrying `Workflow mode: thorough verification (active)`, `user_directives`, exact `SKILL.md` paths, and `<SUBAGENT-STOP>`. Unblock `P0` items first while advancing all open unblocked `P0..P2` `request_ledger` workstreams in parallel without pivot starvation.
3. **`<appDataDir>` `TypeName: "self"` and uncapped sub-swarm reaping:** Use `TypeName: "self"` (`Model: "inherit"`, `<= 4` reads/turn) for `<appDataDir>` reads on Windows. Default recursion is `max_depth: 2`, with uncapped opt-in `max_depth >= 3` across `Depth 0..N` (`isolation: "shared"` on `Depth >= 2`, `W(child) subseteq W(parent)`), reaped via `harvest-wave --require-killed` and `kill_all`.

```json
{
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "delegate_task",
        "hooks": [
          {
            "type": "command",
            "command": "python ~/.agents/skills/zerg/scripts/zerg_validate.py delegation $TOOL_INPUT_FILE --cook-mode"
          }
        ]
      }
    ]
  }
}
```
