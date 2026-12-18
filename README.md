# always-on-t3-kit

An MIT-licensed starter kit for running T3 Code on Windows, either 24/7 on a dedicated headless machine or alongside the T3 Code desktop app.

It gives you a control plane, workspace templates, host setup scripts, a live agent tree visualizer, an optional warm CDP browser, and a PII/secret leak scanner.

## Set up with an AI agent

The fastest way to install this kit is to let your AI coding agent handle it.

1. Clone this repo on the target Windows machine.
2. Open the repo in your AI agent (T3 Code, Claude Code, Codex, Cursor, or similar).
3. Paste this prompt:

```text
Read docs/AGENT_SETUP_PROMPT.md and follow it step by step.
Ask me the onboarding questions first before changing any files or system settings.
```

The first thing your agent will ask is whether you want **always-on headless server mode** (dedicated shelf laptop or mini-PC with headless T3 server, watchdog, power/lid-close config, and firewall rules) or **T3 Code desktop app mode** (normal desktop usage without touching power settings or running headless retirement).

Read the full agent prompt in [docs/AGENT_SETUP_PROMPT.md](docs/AGENT_SETUP_PROMPT.md).

## Prerequisites

- Windows 10 or 11 with PowerShell 7+ (`pwsh`) and Python 3.11+.
- T3 Code installed.
- An existing [`emulated-antigravity`](https://github.com/lflowers01/emulated-antigravity) (`gemproxy`) installation running locally on `http://127.0.0.1:48765` (or another local port you configure). This kit wires up to it and does not bundle it.
- Optional: Tailscale if you want private remote access from a phone or second computer.
- For running the test suite locally: `pytest>=8.0` (`pip install -e ".[dev]"` or `uv run --with pytest pytest -v`).

## What is included

- `config.example.toml` and `control_plane/kit_config.py`: shared TOML + `T3_KIT_*` environment configuration.
- `control_plane/`: T3 control plane (`boss_ctl.py`, `engine/boss_engine.py`, `fleet_ctl.py`), shadow-git checkpoints, battery guard, weekly updater, SSH peer sync, and isolated runner wrappers.
- `templates/workspace/`: starter `AGENTS.md`, `GEMINI.md`, `GOALS.md`, `HEARTBEAT.md`, `MEMORY.md`, `NOW.md`, `SOUL.md`, `TOOLS.md`, `USER.md`, and `WORKFLOW.md` templates, plus the `.agents/` memory-cap hook.
- `skills/`: pack of 22 core workflow, orchestration, architecture, review, minimalism, UI/UX design, and media-analysis skills (`zerg`, `relentless-goal`, `overnight-watch`, `thread-collab`, `swarm`, `in-your-own-words`, `sharpen`, `reframe`, `codebase-design`, `domain-modeling`, `writing-for-agents`, `thermos*`, `deslop`, `unslop`, `ponytail*`, `impeccable`, `design-hillclimb`, `reel-analyst`), with links to optional upstream packs in `skills/OPTIONAL_UPSTREAM.md`.
- `visualizer/`: optional local Agent Tree Visualizer web UI (default port `8448`).
- `browser/`: optional warm Chrome/Edge CDP launcher and controller (default port `9222`).
- `setup.ps1` and `host/`: mode-aware Windows setup script, host bootstrap, headless T3 server task, watchdog, Tailscale health guard, idle UI retirement, and preflight audit.
- `scripts/scan_pii.py` and `tests/test_sanitization.py`: two-layer PII, secret, and forbidden-file scanner.

## What is excluded

This repo stays intentionally generic and safe to fork:

- **No Account Vault or credential store.** Bring your own secrets manager.
- **No personal mail or calendar connectors.**
- **No bundled `emulated-antigravity` / `gemproxy`.** Install [`emulated-antigravity`](https://github.com/lflowers01/emulated-antigravity) separately and point `[connector]` in your local `config.toml` at it.

## Manual setup

If you prefer to configure things by hand:

```powershell
# 1. Copy the config template to your user directory (never commit config.toml)
New-Item -ItemType Directory -Force "$HOME\.always-on-t3" | Out-Null
Copy-Item config.example.toml "$HOME\.always-on-t3\config.toml"

# 2. Edit ~/.always-on-t3/config.toml (set mode to "always-on-server" or "desktop-app")

# 3. Run the setup script (preserves existing values in ~/.always-on-t3/config.toml)
pwsh -File .\setup.ps1

# 4. Verify host health, PII hygiene, and tests
python host/preflight_audit.py
python scripts/scan_pii.py
pytest -v
```

## Operations and security

- Day-to-day operations for both modes: [docs/ALWAYS_ON_OPERATIONS.md](docs/ALWAYS_ON_OPERATIONS.md).
- **Secondary PC / laptop over Tailscale (thin client):** You can connect another machine over your private tailnet either as a T3 Saved Environment (`https://<your-host>.tailnet.ts.net` or `http://<your-tailscale-ip>:3773`) or as a browserless thin client against your separately installed `emulated-antigravity` relay (`gemproxy.py relay-connect`, or a thin-client bootstrap script like `install-client.ps1` if you run a Remote Connector Relay). See section 7 of [docs/ALWAYS_ON_OPERATIONS.md](docs/ALWAYS_ON_OPERATIONS.md).
- Keep remote access inside a private Tailscale tailnet. Leave Tailscale Funnel disabled and never expose T3 (`:3773`) or `gemproxy` (`:48765`) on public interfaces.
- Run `python scripts/scan_pii.py` before pushing changes. CI runs it on every push and pull request.

## License

MIT. See [LICENSE](LICENSE).
