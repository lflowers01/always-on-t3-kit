# GOALS.md - Standing Operational Goals

Synced automatically from the control-plane SQLite state. Keep entries plain and direct.

## Active and Queued

| ID | Pri | Status | Title | Thread | Next Check-in (UTC) | Acceptance Check |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | P0 | active | Keep core services on {{HOST_NAME}} (T3 server, connector proxy, watchdog) healthy 24/7 | none | none | heartbeat probes return UP and connector ready |
| 2 | P1 | active | Maintain system drive free space above 10 GB on {{HOST_NAME}} | none | none | AlwaysOnT3-Watchdog reports free_disk_gb >= 10.0 |

## Completed and Closed

No completed goals yet.
