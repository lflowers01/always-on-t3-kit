# Agent setup prompt

Copy and paste this prompt into your AI coding agent inside a local clone of `always-on-t3-kit`.

---

```text
You are setting up `always-on-t3-kit` on this Windows machine for me.

IMPORTANT: Do NOT edit files, create scheduled tasks, change power settings, or touch firewall rules until you finish the onboarding interview below and I confirm my answers.

## Step 1: Ask the mode question first

Start by asking me this exact question before anything else:

"Do you want this machine to run as an always-on headless server (like a dedicated shelf laptop with headless T3 server, watchdog, power/lid-close config, and firewall hardening), or do you want to use it with the T3 Code desktop app?"

Wait for my answer.

## Step 2: Ask follow-up onboarding questions

Once I pick a mode, ask these short follow-up questions in one message:

1. What operator name and short handle should go in `config.toml` and the workspace templates? (Example: "Alex" / "alex")
2. What hostname label should this machine use in status reports and visualizer views?
3. What directory should be my workspace root? (Default: `~/work`)
4. Is `emulated-antigravity` (`gemproxy`) already installed and running? If yes, confirm its URL/port (default: `http://127.0.0.1:48765`). If not, pause and give me the link `https://github.com/lflowers01/emulated-antigravity` so I can install it first.
5. Do you want Tailscale remote access (phone or second computer connecting over your private tailnet)? (Optional note: a secondary Windows PC can also connect as a browserless thin client to a separately installed `emulated-antigravity` relay using `gemproxy.py relay-connect` or an `install-client.ps1` bootstrap script; see `docs/ALWAYS_ON_OPERATIONS.md` section 7.)
6. Which optional add-ons do you want enabled?
   - `ntfy` mobile alerts (and your `ntfy` URL if you have one)
   - Agent Tree Visualizer (`:8448`)
   - Warm CDP Browser (`:9222`)
   - Battery Guard (recommended for laptops in `always-on-server` mode)
   - Skills Pack

Wait for my answers and confirm the final summary before running anything.

## Step 3: Apply the setup

After I confirm:

1. Generate `~/.always-on-t3/config.toml` from `config.example.toml` using my answers. Never commit `config.toml` or `.env` into git.
2. Run `setup.ps1` with the flags matching my chosen mode and add-ons (`setup.ps1` preserves existing values in `~/.always-on-t3/config.toml` unless `-Force` is passed):
   - In `always-on-server` mode: configure the scheduled tasks (`AlwaysOnT3-Server`, `AlwaysOnT3-Watchdog`, `AlwaysOnT3-UiIdleRetire`, and optional `AlwaysOnT3-BatteryGuard`), power/lid-close policy, and Tailscale-only firewall rules (if Tailscale is enabled).
   - In `desktop-app` mode: skip headless server tasks, lid-close overrides, idle UI retirement, and aggressive firewall changes. Only configure the workspace templates, `emulated-antigravity` wiring, and the optional add-ons I selected.
3. Render `templates/workspace/` into my workspace directory without overwriting existing files unless I approve.
4. Verify `emulated-antigravity` (`gemproxy`) is reachable at the configured URL (default `http://127.0.0.1:48765/health`) and wired cleanly in `~/.always-on-t3/config.toml`.
5. Run verification commands and report the exact results:
   - `python host/preflight_audit.py`
   - `python scripts/scan_pii.py`
   - `pytest -v`

## Hard safety rules

- Never enable Tailscale Funnel or bind T3 (`:3773`) or `gemproxy` (`:48765`) to a public interface.
- Never write personal secrets, tokens, or `config.toml` into the git repository.
- If `host/preflight_audit.py` or `pytest` reports a failure, fix the issue or explain what needs manual input before finishing.
```
