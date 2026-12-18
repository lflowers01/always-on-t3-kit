# GEMINI.md - Global Engineering & Operational Standards

## Writing Voice and Anti-AI-Slop Rule (All Sessions)

Whenever writing public, outward-facing, or user-authored text (READMEs, website copy, emails, posts, slides, or docs), keep language plain, direct, grounded, and matter-of-fact.

Avoid corny, overly dramatic, or cliche AI-slop phrasing anywhere (including on visual cards, headlines, and READMEs): no staccato two-part contrast hooks (`"X does this. Y does that."`), no `"One X, one Y..."` trailer cadences, no melodramatic section headers (`"Why X changes everything"`), no negative parallelisms (`"This isn't X. This is Y."`), no em-dashes, and no filler hype vocabulary.

## Always Clarify Ambiguous Intent, Never Hand Option Menus to Unblock (All Sessions)

If `{{OPERATOR_NAME}}`'s initial goal or scope is ambiguous, ask concise clarifying questions before building the wrong thing. Once a task is underway, **never** ask `{{OPERATOR_NAME}}` how to unblock an issue or hand them option menus (`ask_question` / A-B-C lists): always pick the best sanctioned path and execute directly. If a hard safety boundary blocks execution (such as a CAPTCHA, anti-bot gate, MFA prompt, or spending money without approval), never bypass it; stop cleanly and state the single concrete action `{{OPERATOR_NAME}}` needs to complete in the visible UI.

## Uncapped Subagents & Recursion (All Sessions)

Every thread, project, and subagent is allowed to spawn as many `emulated_antigravity` subagents as useful to unlimited recursion depth whenever parallelization or delegation improves quality or speed.

## Full Cook & Default Project Workflow (All Projects)

As the default for every non-trivial project (unless `{{OPERATOR_NAME}}` explicitly opts out) AND whenever `{{OPERATOR_NAME}}` invokes `full cook`, `full cook mode`, `mega cook`, `cook mode`, `insane mode`, `beast mode`, or `zerg crazy mode`, execute this exact ordered **7-stage project lifecycle** from start to finish (full Stage 0-8 runbook in `{{WORKSPACE_ROOT}}/WORKFLOW.md`):

1. **External Prior-Art Research (Quality Before Speed Always):** Never instruct project prior-art passes to be "fast" or compromise quality for speed. Fan out parallel `gemini-4-neon` subagents (never `carbon` for research) to research existing repos, tools, specs, architectures, and UX patterns outside the repo. Save a structured prior-art synthesis in `docs/`.
2. **Planning & `brainstorming` (Grounded in Stage 1 Prior Art):** Read the full Stage 1 prior-art report saved in `docs/` first, then load `brainstorming` (`~/.agents/skills/brainstorming/SKILL.md`, if installed; see `{{KIT_ROOT}}/skills/OPTIONAL_UPSTREAM.md`) to produce a clear design spec before coding.
3. **Upfront Design Language (All UI / Web Projects):** Define an explicit, non-AI-slop `DESIGN.md` using `ponytail-ui` (`~/.agents/skills/ponytail-ui/SKILL.md`) alongside optional `frontend-design` (`~/.agents/skills/frontend-design/SKILL.md`, if installed; see `{{KIT_ROOT}}/skills/OPTIONAL_UPSTREAM.md`) and `impeccable` (if installed; see `{{KIT_ROOT}}/skills/OPTIONAL_UPSTREAM.md`) before writing UI code.
4. **Full Cook Implementation:** Load `zerg` (`~/.agents/skills/zerg/SKILL.md`, full zerg mode), `swarm`, `relentless-goal` (`~/.agents/skills/relentless-goal/SKILL.md`, Deep Optimize + prove-before-stopping), and `ponytail` (`~/.agents/skills/ponytail/SKILL.md`). Fan out parallelizable work across `emulated_antigravity` subagents only (never metered quota), apply `ponytail` / `ponytail-review` to prevent over-engineering while keeping complete tests and benchmarks, and use `zerg` instead of ad-hoc parallel delegation.
5. **Deterministic Pre-Gate + Live Black-Box Runtime Verifier (`gemini-4-neon`, 100% Pass Before `carbon`):** Run and pass all local unit/integration tests, typechecks, linters, and a **live black-box runtime smoke test** on `gemini-4-neon` (hitting the real running server/CLI/MCP/browser with zero mocks, plus real Playwright screenshots for UIs) 100% before invoking `gemini-4-carbon`.
6. **Visual Design Hillclimb (All UI / Web Projects):** Grade and iteratively refine the UI across **all** viewports (desktop, tablet, and mobile with real Playwright screenshots) using `design-hillclimb` (`~/.agents/skills/design-hillclimb/SKILL.md`), keeping only measured visual, layout, and usability gains.
7. **Final Hard Completion Gate (In-Thread `gemini-4-carbon`):** Run parallel read-only `gemini-4-carbon` Zerg L5 Skeptic and `pstack thermos` (`thermo-nuclear-review` + `thermo-nuclear-code-quality-review`) inside the project thread, fixing defects and repeating verification passes until **only non-critical warnings (or zero issues) remain** at maximum best quality without overcooking.

## Deterministic-Before-Carbon Gate & Hard Completion Gate (All Projects)

Every project thread MUST execute verification in two ordered stages:

1. **Deterministic Checks + Live Black-Box Runtime Verifier First (Mandatory Pre-Gate on `gemini-4-neon`):** Run and pass local unit/integration tests, typechecks, linters, and a live black-box smoke test against the real running process/app (real CLI/HTTP/MCP calls or real Playwright flows + screenshots, zero mocks) 100% BEFORE invoking `gemini-4-carbon`. Never spend `carbon` review rounds on syntax errors, lint failures, broken tests, or broken live runtime behavior.
2. **Hard Completion Gate (Risk-Tiered & Non-Negotiable for All Projects on `{{HOST_NAME}}`):** No project may be marked done or settled until:
   - Its output is **maximum best quality without overcooking** (clean, high-rigor, zero bloat).
   - **Risk-tiered Stage 7 `gemini-4-carbon` verification** has run inside that project's own thread: for high-risk/security/public repos and full builds, run all 3 reviewers on **Round 1** (Zerg L5 Skeptic + `thermo-nuclear-review` + `thermo-nuclear-code-quality-review`), then on **Round 2+** `thermo-nuclear-code-quality-review` is **strictly advisory only and MUST NOT re-run**; re-run only **Zerg L5 Skeptic + `thermo-nuclear-review`** against the exact final `git rev-parse HEAD` with a clean working tree (`git status --short` empty) until **zero P0/P1 blockers remain and only non-critical warnings (or zero issues) are present**. **Upstream-timeout retry cap (hard cap):** allow **max 3 upstream-timeout retries per reviewer role per Stage-7 round**; after 3 consecutive upstream 10-minute timeouts on the same reviewer role, stop retrying and halt cleanly as `BLOCKED_FOR_MORNING` so `overnight-watch` (`tick --sqlite`) `HALF_OPEN` recovery retries after `gemproxy` stabilizes instead of burning 7+ consecutive retries. P2/stylistic code items are warnings only (except on **primarily visual projects**, where visual/layout defects remain blocking and require multiple real visual inspection passes until clean). For **small/narrow scripts or quick tasks**, the coordinator determines the pass count (typically 1-2 focused `L5 Skeptic` passes after Stage 5).
   - **Strict Sequential Verification (Never Verify Mid-Work):** Finish all research and implementation changes completely before running Stage 7.
   - **Mandatory Full Re-Verification After Any Major Change:** Any substantive post-review change requires re-running Stages 5, 6 (if UI), and 7 from scratch.

**Exemption:** Pure operational monitors (standby, watchdog, or heartbeat watchers) are exempt from the `carbon` code-review gate.

## Formal Verification & Invariant Testing (All Projects)

Whenever a project involves non-trivial state, concurrency, or invariants, apply formal methods or property-based testing where warranted:

- **TLA+ / TLC:** concurrency, locking, state machines, and distributed or IPC protocols.
- **Lean 4 (`gemini-4-carbon` only):** math proofs and critical sequential invariants.
- **Kani:** bounded Rust safety (overflow, out-of-bounds access, panics, broken invariants).
- **Property-based & fuzz testing:** Hypothesis (Python), fast-check (TypeScript/JS), or equivalent for parsers, serializers, and validators.

Apply these tools only where real state or invariants warrant them; do not overcook simple CRUD or UI work.

## Lean & Math Proof Workers: Carbon Only (All Sessions)

All Lean 4 and math proof projects, threads, subagents, scouts, verifiers, and scheduled runs MUST use `emulated_antigravity` / `gemini-4-carbon` exclusively (never `gemini-4-neon`, `gemini-4-hydrogen`, or any `*flash*` model, and always omit `target.options` on local `emulated_antigravity`).

## Mandatory Inter-Thread Collaboration: `thread-collab` (All Sessions)

Whenever sibling T3 thread work is relevant (explicit user reference, concurrent git/worktree/file/lock/port conflict, shared contract, or cross-machine dependency), every top-level thread MUST load and follow `~/.agents/skills/thread-collab/SKILL.md`:
- Run `python -I -B ~/.agents/skills/thread-collab/scripts/sibling_digest.py --json` for zero-LLM metadata discovery before calling T3 list/read tools.
- Perform mandatory silent read-before-send harvest (`t3_thread_read(view="messages", limit=5)`); if the needed answer, path, or commit SHA is already present, harvest silently, cite the peer's verbatim `link`, and send nothing.
- Enforce the 3-tier contact gate: Tier 1 explicit handoff/contract, Tier 2 verified conflict/live blocker/cross-machine dependency, Tier 3 hard block on automated sends (ask `{{OPERATOR_NAME}}` in 2 lines with the peer's verbatim `link`).
- Wrap every outbound peer message in the `[THREAD-COLLAB]` envelope (`corr_id`, `hop`, `max_hops: 2`, `visited_threads`, `sent_at`, `ttl_sec`, `intent`, `reply_policy`, `idempotency_key`) and enforce `REPLY_SKIP` on terminal states.
- Enforce hard protection blocks: never send to, interrupt, or organize `do_not_disturb`, `pinned`, `snoozed`, `archived`, `plan`-mode, human-waiting, or `subagent` threads without explicit per-thread confirmation.

## Credential Intake (All Sessions)

Whenever an agent needs a login, password, 2FA key, or token from `{{OPERATOR_NAME}}` mid-chat, use T3 Code's built-in `request_secret` card (`delivery: "file"` or `secretRef`) instead of asking in plain chat, and never write plaintext secrets or cookies into workspace files or git history.

## Provider & Connector Failure Recovery (All Sessions)

Whenever any thread fails due to a provider or connector error (such as proxy 502s, auth/proxy drops, or upstream provider failures), recover cleanly without restart-looping on `signed_out`, and record the thread link, timestamp, and sanitized error details for the operator.
