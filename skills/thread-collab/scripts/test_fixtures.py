#!/usr/bin/env python3
"""Shared SQLite v2 schema and fixture seeding for sibling_digest tests."""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import json
import sqlite3
from pathlib import Path
from typing import Any

ISOLATED_SUBAGENT_UUID = "8b5c2d90-4a1f-4e6b-9c3d-1f2e3a4b5c6d"

_FTS_ELIGIBLE_PREDICATE = """
NEW.streaming = 0
  AND (
      NEW.search_text IS NOT NULL
      OR json_extract(NEW.payload_json, '$.text') IS NOT NULL
  )
  AND (
      NEW.role != 'user'
      OR coalesce(json_extract(NEW.payload_json, '$.createdBy'), 'user') = 'user'
  )
  AND EXISTS (
      SELECT 1
      FROM orchestration_v2_projection_threads t
      WHERE t.thread_id = NEW.thread_id
        AND t.archived_at IS NULL
        AND t.deleted_at IS NULL
        AND t.thread_id NOT LIKE 'thread:subagent:%'
        AND t.thread_id NOT LIKE 'thread:delegated-task:%'
        AND coalesce(json_extract(t.payload_json, '$.relationshipToParent'), '') != 'subagent'
        AND coalesce(json_extract(t.payload_json, '$.lineage.relationshipToParent'), '') != 'subagent'
        AND coalesce(json_extract(t.payload_json, '$.sideChat'), 0) = 0
        AND coalesce(json_extract(t.payload_json, '$.lineage.sideChat'), 0) = 0
        AND coalesce(json_extract(t.payload_json, '$.workflowStep'), '') = ''
        AND coalesce(json_extract(t.payload_json, '$.lineage.workflowStep'), '') = ''
        AND json_extract(t.payload_json, '$.delegatedFrom') IS NULL
        AND json_extract(t.payload_json, '$.lineage.delegatedFrom') IS NULL
        AND lower(coalesce(json_extract(t.payload_json, '$.handoff.state'), '')) != 'departed'
  )
""".strip()


def _build_live_v2_schema_sql() -> str:
    pred = _FTS_ELIGIBLE_PREDICATE
    return f"""
CREATE TABLE projection_projects (
    project_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    workspace_root TEXT NOT NULL,
    scripts_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL DEFAULT '2026-12-01T00:00:00Z',
    updated_at TEXT NOT NULL DEFAULT '2026-12-15T00:00:00Z',
    deleted_at TEXT,
    pinned_at TEXT,
    archived_at TEXT
);
CREATE TABLE projection_threads (
    thread_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    title TEXT NOT NULL,
    branch TEXT,
    worktree_path TEXT,
    latest_turn_id TEXT,
    created_at TEXT NOT NULL DEFAULT '2026-12-01T00:00:00Z',
    updated_at TEXT NOT NULL,
    deleted_at TEXT,
    runtime_mode TEXT NOT NULL DEFAULT 'full-access',
    interaction_mode TEXT NOT NULL DEFAULT 'default',
    archived_at TEXT,
    pending_approval_count INTEGER NOT NULL DEFAULT 0,
    pending_user_input_count INTEGER NOT NULL DEFAULT 0,
    has_actionable_proposed_plan INTEGER NOT NULL DEFAULT 0,
    settled_override TEXT,
    settled_at TEXT,
    snoozed_until TEXT,
    snoozed_at TEXT,
    pinned_at TEXT,
    unsettled_at TEXT,
    auto_settle_disabled_at TEXT
);
CREATE TABLE orchestration_v2_projection_threads (
    thread_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    title TEXT NOT NULL,
    default_provider TEXT NOT NULL DEFAULT 'emulated_antigravity',
    runtime_mode TEXT NOT NULL DEFAULT 'full-access',
    interaction_mode TEXT NOT NULL DEFAULT 'default',
    active_provider_thread_id TEXT,
    created_at TEXT NOT NULL DEFAULT '2026-12-01T00:00:00Z',
    updated_at TEXT NOT NULL,
    archived_at TEXT,
    deleted_at TEXT,
    payload_json TEXT NOT NULL
);
CREATE TABLE orchestration_v2_projection_runs (
    run_id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL,
    provider TEXT NOT NULL DEFAULT 'emulated_antigravity',
    provider_thread_id TEXT,
    status TEXT NOT NULL,
    requested_at TEXT NOT NULL DEFAULT '2026-12-16T01:00:00Z',
    completed_at TEXT,
    payload_json TEXT NOT NULL DEFAULT '{{}}'
);
CREATE TABLE orchestration_v2_projection_subagents (
    subagent_id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL,
    run_id TEXT,
    parent_node_id TEXT NOT NULL DEFAULT 'node-1',
    provider TEXT NOT NULL DEFAULT 'emulated_antigravity',
    provider_thread_id TEXT,
    child_thread_id TEXT,
    origin TEXT NOT NULL DEFAULT 'delegate_task',
    status TEXT NOT NULL,
    started_at TEXT,
    completed_at TEXT,
    updated_at TEXT NOT NULL DEFAULT '2026-12-16T01:05:00Z',
    payload_json TEXT NOT NULL DEFAULT '{{}}'
);
CREATE TABLE orchestration_v2_projection_runtime_requests (
    runtime_request_id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL,
    node_id TEXT NOT NULL DEFAULT 'node-1',
    provider_turn_id TEXT,
    kind TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT '2026-12-16T01:05:00Z',
    resolved_at TEXT,
    payload_json TEXT NOT NULL DEFAULT '{{}}'
);
CREATE TABLE orchestration_v2_projection_provider_threads (
    provider_thread_id TEXT PRIMARY KEY,
    thread_id TEXT,
    owner_node_id TEXT,
    provider TEXT NOT NULL DEFAULT 'emulated_antigravity',
    provider_session_id TEXT,
    status TEXT NOT NULL DEFAULT 'ready',
    first_run_ordinal INTEGER,
    last_run_ordinal INTEGER,
    updated_at TEXT NOT NULL DEFAULT '2026-12-16T01:05:00Z',
    payload_json TEXT NOT NULL DEFAULT '{{}}'
);
CREATE TABLE orchestration_v2_projection_turn_items (
    item_id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL,
    type TEXT NOT NULL,
    status TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{{}}',
    updated_at TEXT NOT NULL DEFAULT '2026-12-16T01:05:00Z'
);
CREATE TABLE orchestration_v2_projection_messages (
    message_id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL,
    run_id TEXT,
    node_id TEXT,
    role TEXT NOT NULL,
    streaming INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    search_text TEXT
);
CREATE INDEX orchestration_v2_projection_messages_thread_created_idx
    ON orchestration_v2_projection_messages(thread_id, created_at, message_id);
CREATE VIRTUAL TABLE orchestration_v2_message_search USING fts5(
    text,
    content = '',
    contentless_delete = 1,
    tokenize = 'trigram remove_diacritics 1'
);
CREATE TRIGGER orchestration_v2_messages_fts_ai
AFTER INSERT ON orchestration_v2_projection_messages
WHEN {pred}
BEGIN
    INSERT INTO orchestration_v2_message_search(rowid, text)
    VALUES (NEW.rowid, coalesce(NEW.search_text, json_extract(NEW.payload_json, '$.text')));
END;
CREATE TRIGGER orchestration_v2_messages_fts_au
AFTER UPDATE ON orchestration_v2_projection_messages
BEGIN
    DELETE FROM orchestration_v2_message_search WHERE rowid = OLD.rowid;
    INSERT INTO orchestration_v2_message_search(rowid, text)
    SELECT NEW.rowid, coalesce(NEW.search_text, json_extract(NEW.payload_json, '$.text'))
    WHERE {pred};
END;
"""


LIVE_V2_SCHEMA_SQL = _build_live_v2_schema_sql()


def seed_fixture_db(db_path: Path) -> None:
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(LIVE_V2_SCHEMA_SQL)
        conn.executemany(
            "INSERT INTO projection_projects (project_id, title, workspace_root, pinned_at, archived_at, deleted_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            [
                ("p-work", "api-service", "/workspace/api-service", None, None, None),
                ("p-study", "CHEM 101 Exam Prep", "/workspace/study/chem", None, None, None),
                ("p-boss", "coordinator-hub", "/workspace/coordinator-hub", "2026-12-15T00:00:00Z", None, None),
                ("p-pinned-title", "[pinned] Ops Core", "/workspace/ops-core", None, None, None),
                ("p-drag", "drag-ui", "/workspace/drag-ui", None, None, None),
            ],
        )

        # Legacy v1 rows for v1+v2 merge, tombstone suppression, and pinned/settled/snoozed fallback checks.
        conn.executemany(
            "INSERT INTO projection_threads "
            "(thread_id, project_id, title, branch, interaction_mode, settled_at, snoozed_until, pinned_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                ("t-v2-reopened-null", "p-work", "Reopened v1+v2 merged thread", "feat/v1-branch", "default", "2026-12-14T00:00:00Z", None, None, "2026-12-14T00:00:00Z"),
                ("t-v2-archived", "p-work", "Archived in v2 tombstone", None, "default", None, None, None, "2026-12-14T00:00:00Z"),
                ("t-v2-deleted", "p-work", "Deleted in v2 tombstone", None, "default", None, None, None, "2026-12-14T00:00:00Z"),
                ("t-v1-pinned-omitted", "p-work", "V1 pinned omitted in v2", None, "default", None, None, "2026-12-14T00:00:00Z", "2026-12-14T00:00:00Z"),
                ("t-v1-pinned-cleared", "p-work", "V1 pinned cleared in v2", None, "default", None, None, "2026-12-14T00:00:00Z", "2026-12-14T00:00:00Z"),
                ("t-v1-settled-omitted", "p-work", "V1 settled omitted in v2", None, "default", "2026-12-14T00:00:00Z", None, None, "2026-12-14T00:00:00Z"),
                ("t-v1-snoozed-omitted", "p-work", "V1 snoozed omitted in v2", None, "default", None, "9999-12-31T23:59:59.000Z", None, "2026-12-14T00:00:00Z"),
            ],
        )

        threads: list[tuple[str, str, str, str, str | None, str | None, str, dict[str, Any]]] = [
            ("t-peer-active", "p-work", "Refactor auth schema", "default", None, None, "2026-12-16T01:20:00z", {"branch": "feat/auth-schema", "worktreePath": "C:/wt/auth"}),
            ("t-chem", "p-study", "Practice stoichiometry", "default", None, None, "2026-12-16T01:19:00Z", {}),
            ("t-dnd-title", "p-work", "Prod incident do_not_disturb notes", "default", None, None, "2026-12-16T01:18:00Z", {}),
            ("t-dnd-tag", "p-work", "Quiet architecture notes", "default", None, None, "2026-12-16T01:17:00Z", {"tags": ["do_not_disturb"]}),
            ("t-boss", "p-boss", "Master Boss Control", "default", None, None, "2026-12-16T01:16:00Z", {"pinnedAt": "2026-12-15T00:00:00Z"}),
            ("t-plan", "p-work", "Migration plan review", "plan", None, None, "2026-12-16T01:15:00Z", {}),
            ("t-swarm-active", "p-work", "Swarm feature build", "default", None, None, "2026-12-16T01:14:00Z", {}),
            ("t-req-wait", "p-work", "Deploy approval check", "default", None, None, "2026-12-16T01:13:00Z", {}),
            ("t-bg-wait", "p-work", "Background build watcher", "default", None, None, "2026-12-16T01:12:00Z", {}),
            ("t-thread-wait", "p-work", "Waiting on sibling reply", "default", None, None, "2026-12-16T01:11:00Z", {}),
            ("t-v2-reopened-null", "p-work", "Reopened v1+v2 merged thread", "default", None, None, "2026-12-16T01:10:00Z", {"settledAt": None, "branch": "feat/v2-branch"}),
            ("t-reopened-override", "p-work", "Override active thread", "default", None, None, "2026-12-16T01:09:00Z", {"settledAt": "2026-12-15T00:00:00Z", "settledOverride": "active"}),
            ("t-reopened-unsettled", "p-work", "Unsettled after settle", "default", None, None, "2026-12-16T01:08:00Z", {"settledAt": "2026-12-15T00:00:00Z", "unsettledAt": "2026-12-16T00:00:00Z"}),
            ("t-snooze-expired", "p-work", "Expired snooze thread", "default", None, None, "2026-12-16T01:07:00z", {"snoozedAt": "2026-12-10T00:00:00Z", "snoozedUntil": "2026-12-11T00:00:00z"}),
            ("t-snooze-boundary", "p-work", "Snooze boundary thread", "default", None, None, "2026-12-16T01:06:30Z", {"snoozedUntil": "2026-12-16T02:00:00Z"}),
            # University course code variations
            ("t-course-lab", "p-work", "CS 101L shell lab", "default", None, None, "2026-12-16T01:06:00Z", {}),
            ("t-course-honors", "p-work", "MATH 201H linear algebra", "default", None, None, "2026-12-16T01:05:00Z", {}),
            ("t-course-chem", "p-work", "CHEM 101 titration notes", "default", None, None, "2026-12-16T01:04:00Z", {}),
            ("t-course-eng", "p-work", "ENG 202 essay outline", "default", None, None, "2026-12-16T01:03:00Z", {}),
            # Per-field protection & DEV_TOOL_EXCLUSION_RE positives
            ("t-study-lms-lec", "p-work", "Watch Canvas course lecture 5", "default", None, None, "2026-12-16T01:02:50Z", {}),
            ("t-study-moodle", "p-work", "Check Moodle submissions", "default", None, None, "2026-12-16T01:02:40Z", {}),
            ("t-study-phys-lec", "p-work", "Physics lecture notes", "default", None, None, "2026-12-16T01:02:30Z", {}),
            ("t-study-rest-lec", "p-work", "Lecture 6: REST API design", "default", None, None, "2026-12-16T01:02:20Z", {}),
            ("t-dnd-in-drag", "p-drag", "DND focus session", "default", None, None, "2026-12-16T01:02:10Z", {}),
            # Engineering false-positive negatives
            ("t-fp-lms", "p-work", "Canvas LMS Auto-Login Userscript & CLI", "default", None, None, "2026-12-16T01:02:00Z", {}),
            ("t-fp-stat200", "p-work", "Fix stat200 collector", "default", None, None, "2026-12-16T01:01:00Z", {}),
            ("t-fp-cs256", "p-work", "Verify cs256 digest", "default", None, None, "2026-12-16T01:00:00Z", {}),
            ("t-fp-canvas-html5", "p-work", "Fix HTML5 canvas rendering bug", "default", None, None, "2026-12-16T00:59:50Z", {}),
            ("t-fp-canvas-pan", "p-work", "Infinite canvas pan and zoom", "default", None, None, "2026-12-16T00:59:45Z", {}),
            ("t-fp-dndkit", "p-work", "Add dnd-kit sortable list", "default", None, None, "2026-12-16T00:59:40Z", {}),
            ("t-fp-dnd-handler", "p-work", "Fix DND drag and drop handler", "default", None, None, "2026-12-16T00:59:35Z", {}),
            ("t-fp-hw-counters", "p-work", "Read cpu hw counters", "default", None, None, "2026-12-16T00:59:30Z", {}),
            ("t-fp-lecture-cli", "p-work", "Lecture video transcoder CLI", "default", None, None, "2026-12-16T00:59:25Z", {}),
            # Terminal run states & $.startedAt look-behind cases
            ("t-term-failed", "p-work", "Failed build thread", "default", None, None, "2026-12-16T00:59:20Z", {}),
            ("t-term-cancelled", "p-work", "Cancelled deploy thread", "default", None, None, "2026-12-16T00:59:19Z", {}),
            ("t-term-interrupted", "p-work", "Interrupted test thread", "default", None, None, "2026-12-16T00:59:18Z", {}),
            ("t-term-rolled-back", "p-work", "Rolled back migration", "default", None, None, "2026-12-16T00:59:17Z", {}),
            ("t-run-healthy-cancel", "p-work", "Completed then unstarted cancel", "default", None, None, "2026-12-16T00:59:16Z", {}),
            ("t-run-stale-cancel", "p-work", "Running then started cancel", "default", None, None, "2026-12-16T00:59:16Z", {}),
            ("t-run-done-queued", "p-work", "Completed then queued", "default", None, None, "2026-12-16T00:59:16Z", {}),
            ("t-run-fail-queued", "p-work", "Failed then queued", "default", None, None, "2026-12-16T00:59:16Z", {}),
            ("t-run-only-cancel", "p-work", "Single unstarted cancel", "default", None, None, "2026-12-16T00:59:16Z", {}),
            # Idle -> waiting promotion & turn_items / provider_thread scoping
            ("t-idle-wait-sub", "p-work", "Idle thread with active subagent", "default", None, None, "2026-12-16T00:59:16Z", {}),
            ("t-idle-wait-req", "p-work", "Idle thread with pending request", "default", None, None, "2026-12-16T00:59:15Z", {}),
            ("t-stale-pt", "p-work", "Stale superseded provider thread", "default", None, None, "2026-12-16T00:59:14Z", {}),
            ("t-bg-subagent", "p-work", "Subagent kind pending bg task", "default", None, None, "2026-12-16T00:59:13Z", {}),
            ("t-bg-subagent-done", "p-work", "Completed with subagent bg task", "default", None, None, "2026-12-16T00:59:13Z", {}),
            ("t-turn-item-wait", "p-work", "Turn item link request wait", "default", None, None, "2026-12-16T00:59:12Z", {}),
            ("t-auto-settle-off", "p-work", "Keep alive worker", "default", None, None, "2026-12-16T00:59:11Z", {"autoSettleDisabledAt": "2026-12-15T00:00:00Z"}),
            ("t-proj-pinned-title", "p-pinned-title", "Ops deploy helper", "default", None, None, "2026-12-16T00:59:10Z", {}),
            # v1+v2 tombstones and optional pinned/settled/snoozed fallback vs explicit null
            ("t-v2-archived", "p-work", "Archived in v2 tombstone", "default", "2026-12-15T00:00:00Z", None, "2026-12-16T00:59:09Z", {}),
            ("t-v2-deleted", "p-work", "Deleted in v2 tombstone", "default", None, "2026-12-15T00:00:00Z", "2026-12-16T00:59:08Z", {}),
            ("t-v1-pinned-omitted", "p-work", "V1 pinned omitted in v2", "default", None, None, "2026-12-16T00:59:07Z", {}),
            ("t-v1-pinned-cleared", "p-work", "V1 pinned cleared in v2", "default", None, None, "2026-12-16T00:59:06Z", {"pinnedAt": None}),
            ("t-v1-settled-omitted", "p-work", "V1 settled omitted in v2", "default", None, None, "2026-12-16T00:59:05Z", {}),
            ("t-v1-snoozed-omitted", "p-work", "V1 snoozed omitted in v2", "default", None, None, "2026-12-16T00:59:05Z", {}),
            # Content fallback, zero-width fallthrough, FTS5 Unicode, and empty/whitespace search_text rows
            ("t-agent-user-msg", "p-work", "Agent injected user message", "default", None, None, "2026-12-16T00:59:05Z", {}),
            ("t-content-null", "p-work", "Null search text worker", "default", None, None, "2026-12-16T00:59:00Z", {}),
            ("t-content-empty", "p-work", "Empty search text worker", "default", None, None, "2026-12-16T00:58:00Z", {}),
            ("t-fts-unicode", "p-work", "FTS5 unicode indexed worker", "default", None, None, "2026-12-16T00:57:50Z", {}),
            ("t-empty-search-text", "p-work", "Empty search text trigger worker", "default", None, None, "2026-12-16T00:57:40Z", {}),
            ("t-zw-fallthrough", "p-work", "Zero width fallthrough worker", "default", None, None, "2026-12-16T00:57:30Z", {}),
            ("t-ws-search-text", "p-work", "Whitespace search text worker", "default", None, None, "2026-12-16T00:57:25Z", {}),
            ("t-ws-text-content", "p-work", "Whitespace text content worker", "default", None, None, "2026-12-16T00:57:20Z", {}),
            ("t-md-link-target", "p-work", "Markdown link target worker", "default", None, None, "2026-12-16T00:57:15Z", {}),
            # Hidden by default: settled, snoozed, archived, departed handoff
            ("t-settled", "p-work", "Old completed fix", "default", None, None, "2026-12-16T00:57:00Z", {"settledAt": "2026-12-16T00:57:00Z"}),
            ("t-settled-override", "p-work", "Force settled override", "default", None, None, "2026-12-16T00:56:00Z", {"settledOverride": "settled"}),
            ("t-snoozed", "p-work", "Standing cron watcher", "default", None, None, "2026-12-16T00:55:00Z", {"snoozedUntil": "9999-12-31T23:59:59.000Z"}),
            ("t-snoozed-num", "p-work", "Numeric snooze watcher", "default", None, None, "2026-12-16T00:54:00Z", {"snoozedUntil": 4102444800000}),
            ("t-archived", "p-work", "Archived experiment", "default", "2026-12-15T00:00:00Z", None, "2026-12-16T00:53:00Z", {}),
            ("t-departed", "p-work", "Departed handoff thread", "default", None, None, "2026-12-16T00:52:00Z", {"handoff": {"state": "departed", "targetEnvironmentId": "remote-1"}}),
            # Subagent & child lineage variants (hidden by default)
            ("thread:delegated-task:sub-1", "p-work", "Subagent worker", "default", None, None, "2026-12-16T01:21:00Z", {"relationshipToParent": "subagent"}),
            ("t-nested-sub", "p-work", "Nested lineage worker", "default", None, None, "2026-12-16T01:22:00Z", {"lineage": {"relationshipToParent": "subagent"}}),
            ("t-sidechat", "p-work", "Side chat helper", "default", None, None, "2026-12-16T01:23:00Z", {"lineage": {"sideChat": True}}),
            ("t-workflow-step", "p-work", "Workflow step worker", "default", None, None, "2026-12-16T01:24:00Z", {"lineage": {"workflowStep": "step-1"}}),
            ("t-top-sidechat", "p-work", "Top-level side chat", "default", None, None, "2026-12-16T01:24:30Z", {"sideChat": True}),
            ("t-top-workflow", "p-work", "Top-level workflow step", "default", None, None, "2026-12-16T01:24:45Z", {"workflowStep": True}),
            ("t-delegated-from", "p-work", "Delegated child thread", "default", None, None, "2026-12-16T01:25:00Z", {"delegatedFrom": "t-peer-active"}),
            (ISOLATED_SUBAGENT_UUID, "p-work", "Isolated child subagent UUID", "default", None, None, "2026-12-16T01:25:30Z", {}),
        ]
        active_pt_map = {
            "t-bg-wait": "pt-bg",
            "t-thread-wait": "pt-wait",
            "t-stale-pt": "pt-current",
            "t-bg-subagent": "pt-bg-sub",
            "t-bg-subagent-done": "pt-bg-sub-done",
        }
        for tid, pid, title, imode, arch, deleted, updated, payload in threads:
            conn.execute(
                "INSERT INTO orchestration_v2_projection_threads "
                "(thread_id, project_id, title, interaction_mode, active_provider_thread_id, "
                "archived_at, deleted_at, updated_at, payload_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (tid, pid, title, imode, active_pt_map.get(tid), arch, deleted, updated, json.dumps(payload)),
            )

        # Runs: includes $.startedAt inside payload_json for unstarted vs started cancelled look-behind.
        conn.executemany(
            "INSERT INTO orchestration_v2_projection_runs "
            "(run_id, thread_id, ordinal, status, completed_at, payload_json) VALUES (?, ?, ?, ?, ?, ?)",
            [
                ("r1", "t-peer-active", 1, "completed", "2026-12-16T01:00:00Z", "{}"),
                ("r2", "t-peer-active", 2, "running", None, "{}"),
                ("r3", "t-peer-active", 3, "queued", None, "{}"),
                ("r4", "t-plan", 1, "idle", "2026-12-16T01:01:00Z", "{}"),
                ("r5", "t-swarm-active", 1, "completed", "2026-12-16T01:13:00Z", "{}"),
                ("r6", "t-term-failed", 1, "failed", "2026-12-16T01:02:00Z", "{}"),
                ("r7", "t-term-cancelled", 1, "cancelled", "2026-12-16T01:02:00Z", json.dumps({"startedAt": "2026-12-16T01:01:00Z"})),
                ("r8", "t-term-interrupted", 1, "interrupted", "2026-12-16T01:02:00Z", "{}"),
                ("r9", "t-term-rolled-back", 1, "rolled_back", "2026-12-16T01:02:00Z", "{}"),
                ("r10", "t-idle-wait-sub", 1, "idle", "2026-12-16T01:02:00Z", "{}"),
                ("r11", "t-idle-wait-req", 1, "idle", "2026-12-16T01:02:00Z", "{}"),
                ("r12", "t-run-healthy-cancel", 1, "completed", "2026-12-16T01:00:00Z", json.dumps({"startedAt": "2026-12-16T00:55:00Z"})),
                ("r13", "t-run-healthy-cancel", 2, "cancelled", "2026-12-16T01:01:00Z", json.dumps({"startedAt": None})),
                ("r14", "t-run-stale-cancel", 1, "running", None, json.dumps({"startedAt": "2026-12-16T01:00:00Z"})),
                ("r15", "t-run-stale-cancel", 2, "cancelled", "2026-12-16T01:06:00Z", json.dumps({"startedAt": "2026-12-16T01:05:00Z"})),
                ("r16", "t-bg-subagent", 1, "waiting", None, "{}"),
                ("r17", "t-bg-subagent-done", 1, "completed", "2026-12-16T01:02:00Z", "{}"),
                ("r18", "t-run-done-queued", 1, "completed", "2026-12-16T01:00:00Z", "{}"),
                ("r19", "t-run-done-queued", 2, "queued", None, "{}"),
                ("r20", "t-run-fail-queued", 1, "failed", "2026-12-16T01:00:00Z", "{}"),
                ("r21", "t-run-fail-queued", 2, "queued", None, "{}"),
                ("r22", "t-run-only-cancel", 1, "cancelled", "2026-12-16T01:01:00Z", json.dumps({"startedAt": None})),
            ],
        )

        # Subagents: 1 active + 4 terminal on t-swarm-active (including isolated UUID child), 1 active on t-idle-wait-sub.
        conn.executemany(
            "INSERT INTO orchestration_v2_projection_subagents "
            "(subagent_id, thread_id, child_thread_id, status, completed_at) VALUES (?, ?, ?, ?, ?)",
            [
                ("sa-active", "t-swarm-active", "thread:delegated-task:sub-1", "running", None),
                ("sa-int", "t-swarm-active", None, "interrupted", None),
                ("sa-idle", "t-swarm-active", None, "idle", None),
                ("sa-rb", "t-swarm-active", None, "rolled_back", None),
                ("sa-uuid", "t-swarm-active", ISOLATED_SUBAGENT_UUID, "completed", "2026-12-16T01:04:00Z"),
                ("sa-idle-wait", "t-idle-wait-sub", None, "running", None),
            ],
        )

        conn.executemany(
            "INSERT INTO orchestration_v2_projection_runtime_requests "
            "(runtime_request_id, thread_id, kind, status, resolved_at, payload_json) VALUES (?, ?, ?, ?, ?, ?)",
            [
                ("rr-1", "t-req-wait", "approval", "pending", None, "{}"),
                ("rr-2", "t-idle-wait-req", "approval", "pending", None, "{}"),
            ],
        )

        conn.execute(
            "INSERT INTO orchestration_v2_projection_turn_items "
            "(item_id, thread_id, type, status, payload_json) VALUES (?, ?, ?, ?, ?)",
            ("ti-1", "t-turn-item-wait", "link_request", "waiting", "{}"),
        )

        conn.executemany(
            "INSERT INTO orchestration_v2_projection_provider_threads "
            "(provider_thread_id, thread_id, status, payload_json) VALUES (?, ?, ?, ?)",
            [
                ("pt-bg", "t-bg-wait", "ready", json.dumps({"pendingBackgroundTasks": [{"id": "bg-1", "label": "cargo test"}]})),
                ("pt-wait", "t-thread-wait", "ready", json.dumps({"blockedOnThreadWait": True})),
                ("pt-stale", "t-stale-pt", "ready", json.dumps({"pendingBackgroundTasks": [{"id": "bg-old", "label": "stale task"}], "blockedOnThreadWait": True})),
                ("pt-current", "t-stale-pt", "ready", json.dumps({})),
                ("pt-bg-sub", "t-bg-subagent", "ready", json.dumps({"pendingBackgroundTasks": [{"id": "1", "kind": "subagent"}]})),
                ("pt-bg-sub-done", "t-bg-subagent-done", "ready", json.dumps({"pendingBackgroundTasks": [{"id": "1", "kind": "subagent"}]})),
            ],
        )

        msgs = [
            (1, "m1", "t-peer-active", "assistant", 0, "2026-12-16T01:20:00Z", "Editing src/api/schema.ts with token Bearer supersecrettoken1234567890", "{}"),
            (2, "m2", "t-boss", "assistant", 0, "2026-12-16T01:16:00Z", None, json.dumps({"padding": "x" * 950, "text": "Supervising fleet health and control_plane pipe"})),
            (3, "m3", "t-boss", "user", 0, "2026-12-16T01:16:05Z", None, json.dumps({"text": "   "})),
            (4, "m4", "t-chem", "assistant", 0, "2026-12-16T01:19:00Z", "STUDY_SECRET_BODY_TOKEN molar mass notes", "{}"),
            (5, "m5", "thread:delegated-task:sub-1", "assistant", 0, "2026-12-16T01:21:00Z", "SUBAGENT_SECRET_BODY_TOKEN internal scratch", "{}"),
            (6, "m6", "t-content-null", "assistant", 0, "2026-12-16T00:59:00Z", None, json.dumps({"content": "Checking \u00dcBER_TOKEN and content_only_null_marker"})),
            (7, "m7", "t-content-empty", "assistant", 0, "2026-12-16T00:58:00Z", "", json.dumps({"content": "Inspecting content_only_empty_marker payload"})),
            (8, "m8", "t-archived", "assistant", 0, "2026-12-16T00:53:00Z", "ARCHIVED_DOCSIZE_MARKER legacy experiment notes", "{}"),
            (9, "m9", "t-agent-user-msg", "user", 0, "2026-12-16T00:59:05Z", "AGENT_CREATED_USER_MSG_TOKEN automated handoff", json.dumps({"createdBy": "agent"})),
            (10, "m10", "t-fts-unicode", "assistant", 0, "2026-12-16T00:57:50Z", None, json.dumps({"text": "Indexed \u00dfeta_module and u\u0308x_token in FTS5"})),
            (11, "m11", "t-empty-search-text", "assistant", 0, "2026-12-16T00:57:40Z", "", json.dumps({"text": "EMPTY_SEARCH_TEXT_LIVE_TRIGGER_NEEDLE"})),
            (12, "m12", "t-zw-fallthrough", "assistant", 0, "2026-12-16T00:57:35Z", None, json.dumps({"text": "\n\n\u200b"})),
            (13, "m13", "t-zw-fallthrough", "assistant", 0, "2026-12-16T00:57:30Z", None, json.dumps({"text": "Real fallback summary after zero-width message"})),
            (14, "m14", "t-departed", "assistant", 0, "2026-12-16T00:52:00Z", "DEPARTED_SECRET_BODY_TOKEN handoff notes", "{}"),
            (15, "m15", "t-ws-search-text", "assistant", 0, "2026-12-16T00:57:25Z", "   ", json.dumps({"text": "WS_SEARCH_TEXT_FALLBACK_NEEDLE"})),
            (16, "m16", "t-ws-text-content", "assistant", 0, "2026-12-16T00:57:20Z", None, json.dumps({"text": "   ", "content": "WS_TEXT_CONTENT_FALLBACK_NEEDLE"})),
            (17, "m17", "t-md-link-target", "assistant", 0, "2026-12-16T00:57:15Z", "See Peer Thread for details", json.dumps({"text": "See [Peer Thread](t3-thread://v2/env-1/md-link-target-99) and [file](file:///C:/repo/md_target.py) for details"})),
        ]
        for rowid, mid, tid, role, streaming, ts, stext, pjson in msgs:
            conn.execute(
                "INSERT INTO orchestration_v2_projection_messages "
                "(rowid, message_id, thread_id, role, streaming, created_at, updated_at, payload_json, search_text) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (rowid, mid, tid, role, streaming, ts, ts, pjson, stext),
            )

        conn.commit()
    finally:
        conn.close()
