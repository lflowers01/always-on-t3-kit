# End-to-End Project Workflow (`{{HOST_NAME}}`)

This document defines the canonical lifecycle for every non-trivial project from initial creation to live deployment and handoff. Global rules live in `GEMINI.md`, and executive dispatch rules live in `{{WORKSPACE_ROOT}}/AGENTS.md`.

---

## Stage 0: Project Creation & Kickoff

1. **Clarify ambiguous intent first:** If the goal or scope is unclear, ask concise clarifying questions before creating the project. Once work is underway, never ask `{{OPERATOR_NAME}}` how to unblock an issue or present A/B/C option menus; pick the best sanctioned path and execute directly.
2. **Create workspace & project:** Initialize the project folder/repo and create the T3 project (`t3_project_create`). Assign an unused domain-relevant icon via `python -B {{KIT_ROOT}}/control_plane/boss_ctl.py project-icons pick --name "<title>" --topic "<summary>" --json` and `t3_project_update`.
3. **Launch a dedicated top-level T3 thread:**
   - Use `t3_thread_launch` / `create_threads` so the coordinator thread stays non-blocking (`<5s` dispatch).
   - **Model routing (`emulated_antigravity`, zero `*flash*`):**
     - `gemini-4-neon`: default project lead, research, implementation, and swarm workers.
     - `gemini-4-carbon`: mandatory for all Lean 4 / math proof work, and reserved for Stage 7 verification (L5 Skeptic + `pstack thermos`).
     - `gemini-4-hydrogen`: fast, simple single-item tasks.
   - Explicitly instruct the new thread to read `GEMINI.md`, `{{WORKSPACE_ROOT}}/TOOLS.md`, and this `WORKFLOW.md`, and invoke all stages in strict order.
   - Return the verbatim T3 thread link to `{{OPERATOR_NAME}}`.
4. **Small-Scope Fast Track (contained fixes & small scripts only):** For small, self-contained bugfixes, narrow config/CLI scripts, or targeted single-module changes (never full builds, new services, or major refactors), skip Stages 1-3, implement minimally with `ponytail`, pass Stage 5 (deterministic checks, live black-box smoke test, + `deslop`, plus Stage 6 if UI changed), and run the coordinator-scoped Stage 7 pass count (typically 1-2 focused `L5 Skeptic` passes) on the final clean commit before Stage 8.

---

## Stage 1: External Prior-Art Research (Before Brainstorming)

**Rule: Quality Before Speed Always.** Never instruct prior-art passes to be "fast" or compromise thoroughness for speed. Local repo or SQLite recon does not count as prior art.

1. Fan out as many parallel `gemini-4-neon` subagents as useful (never `gemini-4-carbon` for research).
2. Cover everything relevant that already exists outside the repo:
   - GitHub repositories, open-source and commercial tools
   - Papers, specifications, protocols, and system architectures
   - UX/UI patterns, pitfalls, failure modes, and adjacent ideas
3. Synthesize findings into a structured report saved in the project's `docs/` directory (for example, `docs/prior-art.md`) with concrete references, comparisons, and takeaways.

---

## Stage 2: Planning & Brainstorming (Grounded in Stage 1)

1. **Read the Stage 1 prior-art report in `docs/` first.** Do not brainstorm from a blank page.
2. Load `brainstorming` (`~/.agents/skills/brainstorming/SKILL.md`, if installed; see `{{KIT_ROOT}}/skills/OPTIONAL_UPSTREAM.md`) and use the prior-art report's real examples, architectures, tradeoffs, and inspiration to guide the questions, scope boundaries, and design choices.
3. **Human-input routing:**
   - When scope is clear, spawn a dedicated brainstorming-partner subagent and pass it the Stage 1 prior-art report path so the coordinator thread stays non-blocking.
   - When scope is open-ended or ambiguous, read the prior-art report and clarify with `{{OPERATOR_NAME}}` (or ask whether they want to run ideation directly).
4. **Pre-code architecture & blast radius (conditional):**
   - For multi-module, stateful, or cross-boundary projects, run `architect` (`~/.agents/skills/architect/SKILL.md`, if installed; see `{{KIT_ROOT}}/skills/OPTIONAL_UPSTREAM.md`) at the end of planning to lock in types, signatures, and module/state ownership before Stage 4 parallel workers fan out.
   - For edits to existing shared infrastructure (control-plane scripts, T3 wrappers, shared APIs/schemas), run `blast-radius` (`~/.agents/skills/blast-radius/SKILL.md`, if installed; see `{{KIT_ROOT}}/skills/OPTIONAL_UPSTREAM.md`) to map external callers, schemas, and wire formats before finalizing the spec.
5. Save the finalized design spec in `docs/` before writing implementation code.

---

## Stage 3: Upfront Design Language (All UI, Web App, and Website Projects)

*Applies to every project with a visual interface. Skip only for purely headless/CLI/MCP/backend projects.*

1. Before writing UI components or CSS, load `ponytail-ui` (`~/.agents/skills/ponytail-ui/SKILL.md`) and `impeccable` (`~/.agents/skills/impeccable/SKILL.md`) alongside optional `frontend-design` (`~/.agents/skills/frontend-design/SKILL.md`, if installed; see `{{KIT_ROOT}}/skills/OPTIONAL_UPSTREAM.md`) and create an explicit `DESIGN.md` in the project root.
2. Define the visual system up front:
   - Clean, minimal, professional aesthetic (zero generic AI-slop gradients, neon glow, filler cards, or decorative clutter)
   - Typography scale, color palette with strict restraint, spacing rhythm, and information hierarchy
   - Responsive layout rules for desktop, tablet, and mobile viewports
   - Minimal UX subtraction (remove every control, panel, or label that does not earn its place)

---

## Stage 4: Full Cook Implementation

1. Load the core execution skills together:
   - `zerg` (`~/.agents/skills/zerg/SKILL.md`, full zerg mode)
   - `swarm`
   - `relentless-goal` (`~/.agents/skills/relentless-goal/SKILL.md`, Deep Optimize + prove-before-stopping)
   - `ponytail` (`~/.agents/skills/ponytail/SKILL.md`) and `ponytail-review` to prevent overcooking, speculative abstractions, and unnecessary dependencies while still keeping complete tests and benchmarks
2. **Parallel execution:** Decompose parallelizable work across `emulated_antigravity` subagents only (never burn metered Claude/Codex quota on swarm workers). Subagents may recurse freely to any depth. Use `zerg` instead of ad-hoc `dispatching-parallel-agents`.
3. **Formal verification & invariant testing (where warranted):** For non-trivial state machines, concurrency, IPC/leases, parsers, or math invariants, apply formal methods or property-based testing (TLA+/TLC, Lean 4 with `gemini-4-carbon` only, Kani for Rust, or Hypothesis/fast-check). Do not overcook simple CRUD or UI code.
4. **Cross-thread coordination:** When sibling T3 threads share contracts, ports, or files, follow `thread-collab` (`~/.agents/skills/thread-collab/SKILL.md`): run `sibling_digest.py --json`, perform silent read-before-send harvest, and obey the 3-tier contact gate.
5. **Credentials & auth:** Use T3 Code's `request_secret` card (`delivery: "file"` or `secretRef`) when credentials are needed mid-chat. Never store plaintext cookies, passwords, or tokens on disk, and never bypass CAPTCHAs, MFA, or access controls.
6. **Conditional implementation guards (apply when triggered, if installed; see `{{KIT_ROOT}}/skills/OPTIONAL_UPSTREAM.md`):**
   - **TypeScript (`.ts`/`.tsx`):** Load `typescript-best-practices` (`~/.agents/skills/typescript-best-practices/SKILL.md`, if installed; see `{{KIT_ROOT}}/skills/OPTIONAL_UPSTREAM.md`).
   - **Benchmarks / perf claims:** Vet measurements with `benchmark-checklist` (`~/.agents/skills/benchmark-checklist/SKILL.md`, if installed; see `{{KIT_ROOT}}/skills/OPTIONAL_UPSTREAM.md`).
   - **Parallel writers:** Follow `principle-separate-before-serializing-shared-state` (`~/.agents/skills/principle-separate-before-serializing-shared-state/SKILL.md`, if installed; see `{{KIT_ROOT}}/skills/OPTIONAL_UPSTREAM.md`) so concurrent workers write to separate files/keys/branches.
   - **Daemons, Scheduled Tasks & setup scripts:** Follow `principle-make-operations-idempotent` (`~/.agents/skills/principle-make-operations-idempotent/SKILL.md`, if installed; see `{{KIT_ROOT}}/skills/OPTIONAL_UPSTREAM.md`) for crash-safe, re-runnable convergence.
   - **Tests:** Follow `principle-test-behavior-not-implementation` (`~/.agents/skills/principle-test-behavior-not-implementation/SKILL.md`, if installed; see `{{KIT_ROOT}}/skills/OPTIONAL_UPSTREAM.md`) to assert user-observable behavior over brittle mocks.
   - **Retry loops (2+ failed fixes on the same gate/test):** Apply `principle-attack-the-premise` (`~/.agents/skills/principle-attack-the-premise/SKILL.md`, if installed; see `{{KIT_ROOT}}/skills/OPTIONAL_UPSTREAM.md`) to write down and test the shared assumption before fix #3.

---

## Stage 5: Deterministic Pre-Gate (100% Local Pass Before Carbon)

Before invoking any `gemini-4-carbon` reviewer, run and pass 100% of local deterministic checks:

- Unit and integration test suites
- Typechecks (`tsc`, `mypy`, etc.), linters, and build scripts
- Property-based / formal checks (if applicable)
- **Live Black-Box Runtime Verifier (`gemini-4-neon`, mandatory pre-Carbon gate):** Before invoking `gemini-4-carbon`, run a real, unmocked black-box smoke test against the live running process/app as an outside user:
  - *Services / CLIs / MCPs:* execute real commands, HTTP requests, or MCP tool calls against the live running process and verify exit codes, payloads, state persistence, error handling, and logs.
  - *UIs / web apps:* open the live running server in Playwright, click through real user flows, confirm zero console/network errors, and capture real screenshots to verify rendered behavior against requirements.
  - Fix any runtime or visual failures on `gemini-4-neon` and re-verify before spending `gemini-4-carbon` rounds.
- **Always-on `deslop` diff sweep:** Run `deslop` (`~/.agents/skills/deslop/SKILL.md`) on the branch diff right before invoking `gemini-4-carbon` to strip mechanical AI code slop and avoid wasting Stage 7 rounds
- **Conditional pre-Carbon checks:** Run `blast-radius` (`~/.agents/skills/blast-radius/SKILL.md`, if installed; see `{{KIT_ROOT}}/skills/OPTIONAL_UPSTREAM.md`) with a real runtime proof when changing shared infrastructure, and `benchmark-checklist` (`~/.agents/skills/benchmark-checklist/SKILL.md`, if installed; see `{{KIT_ROOT}}/skills/OPTIONAL_UPSTREAM.md`) before reporting any performance numbers

Never spend `gemini-4-carbon` review rounds on syntax errors, broken builds, lint failures, or failing tests.

---

## Stage 6: Visual Design Hillclimb (All UI, Web App, and Website Projects)

*Applies to every project with a visual interface. Run after Stage 5 passes.*

1. Run `ponytail-ui` + `impeccable` (`~/.agents/skills/impeccable/SKILL.md`) + `design-hillclimb` (`~/.agents/skills/design-hillclimb/SKILL.md`) against the running app.
2. Capture real Playwright screenshots across **all** viewports:
   - Desktop
   - Tablet
   - Mobile
3. Grade layout, typography, spacing, responsiveness, accessibility, and usability; iterate on defects and keep only measured improvements.
4. Re-run Stage 5 deterministic checks after UI fixes so nothing regresses.

---

## Stage 7: Strict Sequential Final Hard Completion Gate

**Rule: Never Verify Mid-Work.** Do not run `gemini-4-carbon` verification concurrently with prior-art research, brainstorming, or active code changes. If new work starts, cancel stale reviewers and run Stage 7 strictly at the end once everything is finalized.

1. **Risk-tiered reviewer setup** (inside the project's own thread, never from the coordinator thread, using read-only `gemini-4-carbon` on `emulated_antigravity`):
   - **High-risk / security / public repos & full builds:** Run all 3 reviewers in parallel on **Round 1**: **Zerg L5 Skeptic** (falsification, spec/contract, edge-case probing), **`thermo-nuclear-review`** (bugs, security, regressions, breaking changes), and **`thermo-nuclear-code-quality-review`** (maintainability, bloat, abstraction quality). On **Round 2+**, `thermo-nuclear-code-quality-review` is **strictly advisory only and MUST NOT re-run**; only re-run **Zerg L5 Skeptic** + **`thermo-nuclear-review`** against the new `HEAD` so maintainability refactors cannot trap threads in endless loops.
   - **Upstream-timeout retry cap (hard cap):** Enforce a hard cap of **max 3 upstream-timeout retries per reviewer role per Stage-7 round**. After 3 consecutive upstream 10-minute timeouts on the same reviewer role, stop retrying immediately and halt cleanly as `BLOCKED_FOR_MORNING` (preserving the clean commit `HEAD` and recording the reviewer role + timestamps) so `overnight-watch` (`t3_watch_ledger.py tick --sqlite --json`) `HALF_OPEN` recovery retries after `gemproxy` stabilizes instead of burning 7+ consecutive retries.
   - **Small / narrow scripts & quick tasks (Stage 0 Fast Track):** The coordinator determines the pass count (typically 1-2 focused `L5 Skeptic` passes after Stage 5 deterministic checks and live black-box smoke test).
2. **Quality bar:** Output must be **maximum best quality without overcooking** (clean, high-rigor, zero bloat). If it is not there yet or is overcooked, keep refining.
3. **Exit condition (final-HEAD lock, P0/P1 re-loop bar, no round cap for full builds):**
   - Only real **P0/P1 blockers** (security vulnerabilities, data loss, crashes, broken user requirements, or failing live behavior) trigger another verification loop. **P2 and stylistic code items** are reported as non-critical warnings and do not block shipping.
   - **Primarily visual projects exception:** For visual-first projects (canvas or UI-heavy apps), visual, layout, and art-direction defects remain blocking and require multiple real visual inspection passes (Stage 6 Playwright screenshots + live black-box visual checks) until visually clean.
   - Commit fixes cleanly, re-run Stage 5 (including the `gemini-4-neon` live black-box smoke test, plus Stage 6 for UI), and loop until **zero P0/P1 defects remain** and **only non-critical warnings (or zero issues) are left** against the exact final `git rev-parse HEAD` with a clean working tree (`git status --short` empty). Never stop after fixing review findings without re-verifying the new final `HEAD`. Once only non-critical warnings remain on the final `HEAD`, move on to Stage 8 and list those exact warnings for `{{OPERATOR_NAME}}`.
4. **Mandatory full re-verification after any major change:** If any substantive post-review change is made later (new features, refactors, prior-art upgrades), re-run Stages 5, 6 (if UI), and 7 from scratch.
5. **Exemption:** Pure operational monitors (standby, watchdog, or heartbeat watchers) are exempt from the `carbon` code-review gate.

---

## Stage 8: Deployment, Registration & Handoff

1. **Git hygiene & outward-facing prose:** Verify `git status`, ensure zero secrets/cookies/temp files are tracked, run `unslop` (`~/.agents/skills/unslop/SKILL.md`) on any public READMEs, docs, release notes, or user-facing copy, commit cleanly with a clear message, and push if the repo has a configured remote.
2. **Live deployment & wiring (as applicable):**
   - **Always-on services:** Register Windows Scheduled Tasks with `-ExecutionTimeLimit ([TimeSpan]::Zero)` so Windows does not terminate daemons at 72 hours.
   - **Web apps / dashboards:** Bind cleanly on loopback or your configured Tailscale IP (never `0.0.0.0` unintentionally), and confirm live HTTP `200` responses without disturbing existing services.
   - **MCP servers:** Register globally via `t3_mcp_server_update` (never edit `settings.json` or restart `AlwaysOnT3-Server` mid-swarm).
   - **Disk & health check:** Confirm the system drive has >= 10 GB free and the deployed service passes a live post-deploy smoke test.
3. **Receipts & handoff:** Report back with:
   - Verbatim T3 thread link
   - Commit SHA and clickable `file://` links to key files/docs
   - Test counts, Stage 6 viewport results (if UI), Stage 7 `carbon` pass receipts, and any remaining minor non-critical findings for `{{OPERATOR_NAME}}` to approve or send back for fixes
   - Live URL, port, service name, or CLI invocation command
4. **Cleanup & sidebar hygiene:**
   - Immediately indefinitely snooze (`9999-12-31T23:59:59.000Z`) any utility, timer, or scheduled background threads created during the project.
   - Run `check-settle` and safely settle completed, harvested non-actionable worker threads.
   - Never touch protected threads (`pinned`, `do_not_disturb`, `snoozed`, `archived`, or threads matching `[guards].protected_title_patterns`).
