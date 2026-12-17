---
name: design-hillclimb
description: Run a measured UI/UX hillclimb on any app or website (Android, iOS, web, desktop). Screenshots fixed screens, grades them with a vision LLM judge (optional local vision proxy such as gemproxy, with Claude/Codex fallback) on industry-grade criteria (Nielsen heuristics, Material/HIG/WCAG, impeccable's AI-slop list), then improves the design in rounds and keeps only real gains. Use when the user says "run a hillclimb on the design", "hillclimb the UI/UX", "grade and improve the design", or asks to make an app look clean and not AI-made with measurable scores.
---

# Design hillclimb

The loop: **fixed screens → judge scores → fix the worst, most common problems → re-shoot → re-score → keep or revert**, until the held-back screens stop improving. Every number comes from the same screens with the same fake data, so a change in score means a change in the design.

Helpers live next to this file: `grade.mjs` (the judge), `rubric.md` (its system prompt), `compare.mjs` (round tables and noise), `sheet.mjs` (a contact sheet of the screens). Run them with `node <this-folder>/<script>`.

## Optional: impeccable

This skill pairs well with the **impeccable** skill (`pbakaus/impeccable`, optional; see `../OPTIONAL_UPSTREAM.md`), which provides design-fix playbooks while this skill measures.
- Check for it in `<this-folder>/../impeccable`, `~/.agents/skills/impeccable`, `~/.gemini/config/skills/impeccable`, the project's `.claude/skills/impeccable`, `~/.claude/skills/impeccable`, or `~/.codex/skills/impeccable`. If installed, ensure `.impeccable/config.json` in the project root has `"telemetry": false` (merging into any existing keys rather than overwriting them). If not installed, either install it (`npx skills add pbakaus/impeccable` or see `../OPTIONAL_UPSTREAM.md`) or apply the rubric fixes directly without it.
- During set-up, run `<impeccable-dir>/scripts/impeccable context` (`impeccable.cmd` on Windows PowerShell/CMD) so its commands know the brand (`PRODUCT.md`/`DESIGN.md`). Reuse what the codebase already says; ask the user only for what's missing.
- Each round, map the most common failed checks to impeccable commands and follow that reference file:
  - c_no_slop, c_platform → `polish` (plus the platform reference: `android.md`, `ios.md`, or `adapt.md` / `operate.md` for web)
  - c_spacing, c_alignment, c_hierarchy, c_density → `layout`
  - c_targets → `adapt` / `layout` / `audit`
  - c_type → `typeset`
  - c_copy → `clarify`
  - c_states, c_one_primary → `harden`
  - c_contrast → `colorize` / `audit`
  - Re-read `reference/craft-floor.md` before editing.
- After the last round, run impeccable's `critique` (or `audit`) on the final screens and include its top notes in the report.

Works with an optional local vision proxy (such as `gemproxy` at `http://127.0.0.1:48765`), Claude Code, and Codex. `grade.mjs --judge auto` picks the local vision proxy automatically whenever `http://127.0.0.1:48765/health` responds `200` `ready`, falling back to `claude` or `codex` if unavailable; force one with `--judge auto|claude|codex|gemproxy` and optional `--model <id>`.

## 0. Set up (once per project)

1. **Find the app and how to run it**: web dev server, Android emulator (`adb -e`; never a real phone unless the user says so), iOS simulator, Electron. Ask only if it truly can't be found.
2. **Make a flow folder**: `.claude/hillclimb/<flow>/` in the project. It holds:
   - `context.txt`: 2–4 sentences: what the product is, who uses it, and the **deliberate brand choices** the judge must not penalize (theme, colors, mascot, fonts). Read the codebase/README/AGENTS.md for these; don't invent them.
   - `cases.json`: `[{ "id", "split": "train"|"test", "purpose" }]`. 12–20 screens covering the main flows, empty/error/edge states, dialogs, and one or two "bad day" states. Hold back about a third as `test`, spread across flows. `purpose` = one sentence on what the screen is for.
3. **Write a capture script** in the project (e.g. `<app>/eval/capture.*`) that puts the app into each case's state with **fixed fake data** and saves `vN/shots/<id>.png` at a real device size. Recipes are below. Make the dates relative to "now", so a case looks the same on any day.
4. **Show the user** the screens (`node sheet.mjs <flowDir> v0`, then render the HTML) and the plan: judge = local vision proxy (`--judge auto`, falling back to `claude -p` or `codex`), 2 reps per screen, max 8 rounds, stop after 2 flat rounds on test. **Get a yes before the first graded run** in interactive mode; **skip this approval pause** when invoked as part of a Full Cook verification gate or when the user already told you to run it.

## 1. Baseline

`node grade.mjs <flowDir> v0 --reps 2`. It writes `results.jsonl` and `summary.json`. Run it in the background (it takes ~8 min for 36 gradings with 4 jobs). Then run `node compare.mjs <flowDir>`. Report train and test UX scores, the **noise floor** (test split mean noise and per-screen `mean |rep A − rep B|`), and the most common failed checks.

## 2. Each round

1. Read **only train** results: `compare.mjs` prints the top issues per train screen and the failure counts per check. Never read the test explanations; test is scored, not studied.
2. Pick fixes that are **systemic** (a shared component, a nav bar, an icon system, a copy pattern) and appear on several screens. Fix them at the shared component. Functional and state problems come before cosmetic ones (impeccable's polish triage). Make every fix through the impeccable command mapped above.
3. **Don't overrule the user**: anything the user explicitly asked for stays, even if the judge keeps flagging it. Mention it in the report instead.
4. Build. Run the project's tests. Capture `vN/shots`. **Look at a few screenshots yourself** (splash screens, dialogs that didn't open, and clipped states make a round meaningless). Grade `vN`. Run `compare.mjs`.
5. **Keep or revert**: a round counts as better when the test score rises by more than the noise floor. If a screen drops a lot, look at why, then fix it in the next round or revert that change.
6. Post one short line to the user per round: train/test scores and what changed.

## 3. Stop and report

Stop after 8 rounds, after 2 rounds in a row with flat test scores, at the budget cap, or when the user says so. The final report gives:
- the score table per round (train and test)
- the per-screen before/after
- what changed
- what the judge still flags
- anything left unchanged on purpose (the user's own choices)

Commit only when asked.

## Capture recipes

- **Web**: Playwright (`npx playwright@1 screenshot --viewport-size=390,844 <url> <png>`, or a small script that seeds fake data through localStorage/API mocks, then clicks). For responsive apps, capture separate cases across desktop (`1440×900`), tablet (`768×1024`), and mobile (`390×844`) viewports so layout breaks at any breakpoint show up in the scores.
- **Android emulator**:
  - Write the app's state file with `adb push` to `/data/local/tmp`, then `run-as <pkg> cp`.
  - `am force-stop`, then `am start --es <extra>` for deep links into each screen.
  - `adb exec-out screencap -p`.
  - Pitfalls:
    - Cold starts vary in length. Poll the screenshot until it stops being the splash screen (the splash PNG is far smaller).
    - Continuous animations stop `uiautomator dump` from going idle, so tap by coordinates.
    - Grant permissions with `pm grant` / `appops`.
- **iOS simulator**: `xcrun simctl launch`, `xcrun simctl io booted screenshot`, deep links through `simctl openurl`.
- **Desktop/Electron**: Playwright's `_electron`, or the app's own test hooks.

## Notes

- When a local vision proxy is running at `http://127.0.0.1:48765`, `grade.mjs --judge auto` sends inline base64 PNGs to it (`--judge gemproxy`). If no local proxy is available, `--judge auto` falls back to `claude -p` (no tools, hooks, MCP, or session persistence) or `codex exec`.
- The rubric is fixed during a climb. Changing it, or the cases, invalidates the comparisons. Start a new flow instead.
- `--split train` grades only train, to save usage while you iterate. Always grade the full set for a round that counts.
