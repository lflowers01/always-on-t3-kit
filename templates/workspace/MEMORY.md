# MEMORY.md - Volatile Quirks & Recent Corrections (Hard Cap: 4,500 chars | Compact at 3,800)

> Canonical rule homes: global project/engineering standards live in `GEMINI.md`; dispatch, routing, and ops rules live in `AGENTS.md`; identity and voice live in `SOUL.md`. Keep only short volatile quirks and active corrections here.

## Active Preferences & Recent Corrections
- **Quality over premature shortcuts:** Prioritize correctness, clarity, and reliability over cutting corners.
- **Real assets only:** Do not use image generation to fabricate real logos or icons; fetch real assets cleanly when needed.
- **Night Shift reporting:** Daytime supervision stays silent (no noisy daily briefs), while Night Shift runs `overnight-watch` for a single morning report.
- **Deterministic-before-Carbon gate:** Local unit/integration tests, typechecks, linters, and smoke checks must pass 100% before `gemini-4-carbon` L5 Skeptic or `pstack thermos`; pure operational monitors (standby/heartbeat watchers) are exempt from the code-review gate.
- **Batch small edits & flag friction:** Batch trivial 1-file edits inline or into one worker instead of spawning micro-workers, and proactively share concrete workflow improvement ideas when real friction or gaps appear.
- **Skip prior art for local packaging:** When packaging, migrating, or sanitizing existing local setup/code, skip Stage 1 external prior-art research and start packaging immediately.

## Environment & Tooling Quirks
- Local `emulated_antigravity` may reject `options: { thought_level }` on `delegate_task` (`supported options: none`); omit `target.options` when invoking local `emulated_antigravity`.
- T3 `archive` can interrupt `schedule_task` runs and `settle` can pop back into Active; use indefinite `snooze` (`9999-12-31T23:59:59.000Z`) to hide bound scheduled/utility threads.
- Windows Scheduled Tasks terminate long-running daemons at 72 hours unless registered with `-ExecutionTimeLimit ([TimeSpan]::Zero)`.
- Run control-plane scripts with `python -B` (avoid `python -I` if local package imports from `{{KIT_ROOT}}` are required).
