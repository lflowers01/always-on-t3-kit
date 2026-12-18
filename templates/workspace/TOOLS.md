# TOOLS.md - Active Skills, MCP Servers & Local CLIs (`{{HOST_NAME}}`)

Canonical skills path: `~/.agents/skills/<name>/SKILL.md` (installed from `{{KIT_ROOT}}/skills/`). Optional upstream skill packs (`pstack` / `principle-*`, `superpowers`, Anthropic official skills, and `formal-verify`) are listed in `{{KIT_ROOT}}/skills/OPTIONAL_UPSTREAM.md`.

## Bundled Core Skills Pack (22)

### Always-On Orchestration & Multi-Thread Control (8)
- `zerg` - Parallel multi-worker orchestration, tournaments, and quality waves (`emulated_antigravity`).
- `relentless-goal` - Deep optimization and prove-before-stopping.
- `overnight-watch` - Unattended multi-thread overnight supervision with deterministic `tick --sqlite` state tracking.
- `thread-collab` - Peer-to-peer T3 thread collaboration with silent read-before-send harvest.
- `swarm` - Fan out N parallel workers and aggregate one report.
- `in-your-own-words`, `sharpen`, `reframe` - User-invoked slash skills (`disable-model-invocation: true`, zero passive token cost) for restating messy brain-dumps, sharpening goals, and reframing problems before acting.

### Architecture, Code Quality, Review & Anti-Slop (8)
- `codebase-design` - Ousterhout deep modules, narrow interfaces, and mechanically enforced module-boundary seams.
- `domain-modeling` - Ubiquitous domain language in `GLOSSARY.md` and strict 3-part ADRs.
- `writing-for-agents` - Concise, high-adherence agent instructions, `SKILL.md`, and `AGENTS.md` authoring.
- `thermos` - Launch both thermo-nuclear review subagents in parallel and synthesize findings.
- `thermo-nuclear-review` - Deep security, bug, and regression diff audit.
- `thermo-nuclear-code-quality-review` - Maintainability and abstraction quality audit (Round 1 only; advisory on Round 2+).
- `deslop` - Strip mechanical AI-generated code slop before final review.
- `unslop` - Cut AI tells from outward-facing prose and docs.

### Minimalism, UI/UX & Media Analysis (6)
- `ponytail` - YAGNI minimal coding discipline.
- `ponytail-review` - Diff review focused exclusively on over-engineering.
- `ponytail-ui` - Minimal UX/UI subtraction floor (`lite`/`full`/`ultra`).
- `impeccable` - Frontend design, critique, audit, polish, and animation playbooks (pairs with `design-hillclimb`).
- `design-hillclimb` - Measured multi-viewport UI/UX hillclimb with vision grading.
- `reel-analyst` - Deterministic short-form video ingestion and 3-mode workflow/project/vault analysis.

## MCP Servers
- `t3-code` - Orchestration (`orchestrator_capabilities`, `delegate_task`, `task_status`, `tool_search`, `tool_call`, `t3_thread_*`, `t3_environment_links`).
- Add your own project or team MCP servers here as you register them via `t3_mcp_server_update`.

## Local CLIs & Runtime Modules
- `{{KIT_ROOT}}/control_plane/boss_ctl.py` (`python -B`): Host/fleet control (`status`, `threads`, `fleet`, `schedules`, `check-settle`, `memory`, `goal`, `briefing`, `heartbeat`, `checkpoint`, `notify`, `project-icons`, `sync-to-peer`).
- `{{KIT_ROOT}}/control_plane/engine/boss_engine.py` (`python -B`): Control-plane engine for `GOALS.md`, `HEARTBEAT.md`, memory, and supervision.
- `~/.agents/skills/overnight-watch/scripts/t3_watch_ledger.py` (`python -B`, `tick --sqlite --json`): Deterministic overnight supervision tick, `HALF_OPEN` upstream-timeout recovery, and Stage-7 churn detection.
- **Agent Tree Visualizer (`AlwaysOnT3-Visualizer`, optional):** Read-only web app bound to `http://127.0.0.1:8448` streaming live SSE diffs (`/api/events`) of local (and optional remote peer) T3 SQLite state across Tree, Graph, and Office views.
- **Memory Cap Guard (`.agents/check_memory_cap.py`):** Pre-tool hook enforcing hard character caps on `MEMORY.md` (4,500 chars) and `NOW.md` (2,000 chars).
