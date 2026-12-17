# USER.md - Operator Profile & Static Machine Topology

## Operator
- **Name:** {{OPERATOR_NAME}} (`{{OPERATOR_HANDLE}}`)
- **Style:** Plain Standard Technical English, direct, casual, non-corporate, zero AI slop.

## Machines & Ports
- **Primary Always-On Host (`{{HOST_NAME}}`):** Configure hardware details and OS version here. Keep system drive free space >= 10 GB.
- **Optional Peer Machine:** Configure `[peer]` in `~/.always-on-t3/config.toml` if linking a secondary workstation over Tailscale SSH.
- **Local Endpoints (`{{HOST_NAME}}`):**
  - T3 Code Server: `http://127.0.0.1:3773`
  - Connector Proxy (`gemproxy`): `{{GEMPROXY_URL}}`
  - Agent Tree Visualizer (optional): `http://127.0.0.1:8448`
  - Headless CDP Browser (optional): `http://127.0.0.1:9222`
  - Notifications (`ntfy`, optional): configured via `[notifications].ntfy_url` in `~/.always-on-t3/config.toml`
- **Canonical Directories:**
  - Master Workspace: `{{WORKSPACE_ROOT}}`
  - Control Plane Kit: `{{KIT_ROOT}}` (`control_plane/boss_ctl.py`, `control_plane/engine/boss_engine.py`, `GOALS.md`, `HEARTBEAT.md`)
  - Runtime Config: `~/.always-on-t3/config.toml`
