# TOOLS.md - Active Skills, MCP Servers & Local CLIs (`{{HOST_NAME}}`)

Canonical skills path: `~/.agents/skills/<name>/SKILL.md` (installed from `{{KIT_ROOT}}/skills/`). Optional upstream skill packs (`pstack` / `principle-*`, `superpowers`, `impeccable`, Anthropic official skills, and `formal-verify`) are listed in `{{KIT_ROOT}}/skills/OPTIONAL_UPSTREAM.md`.

## Bundled Core Skills Pack (14)

### Always-On Orchestration & Multi-Thread Control (5)
- `zerg` - Parallel multi-worker orchestration, tournaments, and quality waves (`emulated_antigravity`).
- `relentless-goal` - Deep optimization and prove-before-stopping.
- `overnight-watch` - Unattended multi-thread overnight supervision.
- `thread-collab` - Peer-to-peer T3 thread collaboration with silent read-before-send harvest.
- `swarm` - Fan out N parallel workers and aggregate one report.

### Code Quality, Review & Anti-Slop (5)
- `thermos` - Launch both thermo-nuclear review subagents in parallel and synthesize findings.
- `thermo-nuclear-review` - Deep security, bug, and regression diff audit.
- `thermo-nuclear-code-quality-review` - Maintainability and abstraction quality audit.
- `deslop` - Strip mechanical AI-generated code slop before final review.
- `unslop` - Cut AI tells from outward-facing prose and docs.

### Minimalism & UI/UX Polish (4)
- `ponytail` - YAGNI minimal coding discipline.
- `ponytail-review` - Diff review focused exclusively on over-engineering.
- `ponytail-ui` - Minimal UX/UI subtraction floor (`lite`/`full`/`ultra`).
- `design-hillclimb` - Measured multi-viewport UI/UX hillclimb with vision grading.

## MCP Servers
- `t3-code` - Orchestration (`orchestrator_capabilities`, `delegate_task`, `task_status`, `tool_search`, `tool_call`, `t3_thread_*`, `t3_environment_links`).
- Add your own project or team MCP servers here as you register them via `t3_mcp_server_update`.

## Local CLIs & Runtime Modules
- `{{KIT_ROOT}}/control_plane/boss_ctl.py` (`python -B`): Host/fleet control (`status`, `threads`, `fleet`, `schedules`, `check-settle`, `memory`, `goal`, `briefing`, `heartbeat`, `checkpoint`, `notify`, `project-icons`, `sync-to-peer`).
- `{{KIT_ROOT}}/control_plane/engine/boss_engine.py` (`python -B`): Control-plane engine for `GOALS.md`, `HEARTBEAT.md`, memory, and supervision.
- **Agent Tree Visualizer (`AlwaysOnT3-Visualizer`, optional):** Read-only web app bound to `http://127.0.0.1:8448` streaming live SSE diffs (`/api/events`) of local (and optional remote peer) T3 SQLite state across Tree, Graph, and Office views.
- **Memory Cap Guard (`.agents/check_memory_cap.py`):** Pre-tool hook enforcing hard character caps on `MEMORY.md` (4,500 chars) and `NOW.md` (2,000 chars).
