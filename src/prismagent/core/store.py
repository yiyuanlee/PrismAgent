from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import aiosqlite

from prismagent.schemas import (
    AgentEvent,
    AgentSession,
    ApprovalRule,
    ArenaRun,
    CheckpointRecord,
    ResearchSession,
    TraceRecord,
    utc_now_iso,
)


class StateStore:
    """
    Async SQLite store (WAL mode) for:
      - v1 Deep Research sessions & traces
      - v2 AgentRuntime sessions, persisted event log (SSE replay), and workspace checkpoints
    """

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path

    async def init(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("PRAGMA journal_mode=WAL")
            # v1 tables
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    session_id TEXT PRIMARY KEY,
                    topic TEXT NOT NULL,
                    status TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS traces (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    agent_name TEXT NOT NULL,
                    step_type TEXT NOT NULL,
                    model TEXT,
                    detail_json TEXT NOT NULL,
                    prompt_tokens INTEGER DEFAULT 0,
                    completion_tokens INTEGER DEFAULT 0,
                    latency_ms REAL DEFAULT 0.0,
                    estimated_cost_usd REAL DEFAULT 0.0,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            await db.execute(
                "CREATE INDEX IF NOT EXISTS idx_traces_session ON traces(session_id)"
            )

            # v2 tables
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS agent_sessions (
                    session_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    workspace_root TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    approval_mode TEXT NOT NULL,
                    status TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS session_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    data_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            await db.execute(
                "CREATE INDEX IF NOT EXISTS idx_events_session ON session_events(session_id, id)"
            )
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS checkpoints (
                    checkpoint_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    workspace_root TEXT NOT NULL,
                    backend TEXT NOT NULL,
                    ref_value TEXT NOT NULL,
                    label TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            await db.execute(
                "CREATE INDEX IF NOT EXISTS idx_checkpoints_session ON checkpoints(session_id)"
            )
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS workspaces (
                    path TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    last_used_at TEXT NOT NULL
                )
                """
            )
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS approval_rules (
                    rule_id TEXT PRIMARY KEY,
                    pattern TEXT NOT NULL,
                    effect TEXT NOT NULL,
                    scope TEXT NOT NULL,
                    workspace_root TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS arena_runs (
                    arena_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    workspace_root TEXT NOT NULL,
                    status TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            await db.commit()

    # =====================================================================
    # v1 Research Session & Trace Methods
    # =====================================================================

    async def save_session(self, session: ResearchSession) -> None:
        session.updated_at = utc_now_iso()
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT INTO sessions (session_id, topic, status, payload_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    status = excluded.status,
                    payload_json = excluded.payload_json,
                    updated_at = excluded.updated_at
                """,
                (
                    session.session_id,
                    session.topic,
                    session.status,
                    session.model_dump_json(),
                    session.created_at,
                    session.updated_at,
                ),
            )
            await db.commit()

    async def get_session(self, session_id: str) -> ResearchSession | None:
        async with (
            aiosqlite.connect(self.db_path) as db,
            db.execute(
                "SELECT payload_json FROM sessions WHERE session_id = ?", (session_id,)
            ) as cursor,
        ):
            row = await cursor.fetchone()
            if not row:
                return None
            return ResearchSession.model_validate_json(row[0])

    async def list_sessions(self, limit: int = 20) -> list[dict[str, Any]]:
        async with (
            aiosqlite.connect(self.db_path) as db,
            db.execute(
                """
                SELECT session_id, topic, status, created_at, updated_at
                FROM sessions ORDER BY updated_at DESC LIMIT ?
                """,
                (limit,),
            ) as cursor,
        ):
            rows = await cursor.fetchall()
            return [
                {
                    "session_id": r[0],
                    "topic": r[1],
                    "status": r[2],
                    "created_at": r[3],
                    "updated_at": r[4],
                }
                for r in rows
            ]

    async def add_trace(self, trace: TraceRecord) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT INTO traces (
                    session_id, agent_name, step_type, model, detail_json,
                    prompt_tokens, completion_tokens, latency_ms, estimated_cost_usd,
                    status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    trace.session_id,
                    trace.agent_name,
                    trace.step_type,
                    trace.model,
                    json.dumps(trace.detail, ensure_ascii=False),
                    trace.prompt_tokens,
                    trace.completion_tokens,
                    trace.latency_ms,
                    trace.estimated_cost_usd,
                    trace.status,
                    trace.created_at,
                ),
            )
            await db.commit()

    async def get_traces(self, session_id: str) -> list[TraceRecord]:
        async with (
            aiosqlite.connect(self.db_path) as db,
            db.execute(
                """
                SELECT session_id, agent_name, step_type, model, detail_json,
                       prompt_tokens, completion_tokens, latency_ms, estimated_cost_usd,
                       status, created_at
                FROM traces WHERE session_id = ? ORDER BY id ASC
                """,
                (session_id,),
            ) as cursor,
        ):
            rows = await cursor.fetchall()
            return [
                TraceRecord(
                    session_id=r[0],
                    agent_name=r[1],
                    step_type=r[2],
                    model=r[3],
                    detail=json.loads(r[4]),
                    prompt_tokens=r[5],
                    completion_tokens=r[6],
                    latency_ms=r[7],
                    estimated_cost_usd=r[8],
                    status=r[9],
                    created_at=r[10],
                )
                for r in rows
            ]

    # =====================================================================
    # v2 AgentSession, Event Sourcing & Checkpoints
    # =====================================================================

    async def save_agent_session(self, session: AgentSession) -> None:
        session.updated_at = utc_now_iso()
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT INTO agent_sessions (
                    session_id, title, workspace_root, mode, approval_mode,
                    status, payload_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    title = excluded.title,
                    mode = excluded.mode,
                    approval_mode = excluded.approval_mode,
                    status = excluded.status,
                    payload_json = excluded.payload_json,
                    updated_at = excluded.updated_at
                """,
                (
                    session.session_id,
                    session.title,
                    session.workspace_root,
                    session.mode,
                    session.approval_mode,
                    session.status,
                    session.model_dump_json(),
                    session.created_at,
                    session.updated_at,
                ),
            )
            await db.commit()

    async def get_agent_session(self, session_id: str) -> AgentSession | None:
        async with (
            aiosqlite.connect(self.db_path) as db,
            db.execute(
                "SELECT payload_json FROM agent_sessions WHERE session_id = ?", (session_id,)
            ) as cursor,
        ):
            row = await cursor.fetchone()
            if not row:
                return None
            return AgentSession.model_validate_json(row[0])

    async def list_agent_sessions(
        self, limit: int = 20, workspace_root: str | None = None
    ) -> list[dict[str, Any]]:
        async with aiosqlite.connect(self.db_path) as db:
            if workspace_root:
                norm = str(Path(workspace_root).resolve())
                wt_prefix = f"{norm}/.prism/worktrees/%"
                cursor = await db.execute(
                    """
                    SELECT session_id, title, workspace_root, mode, approval_mode,
                           status, payload_json, created_at, updated_at
                    FROM agent_sessions
                    WHERE workspace_root = ? OR workspace_root LIKE ?
                    ORDER BY updated_at DESC LIMIT ?
                    """,
                    (norm, wt_prefix, limit),
                )
            else:
                cursor = await db.execute(
                    """
                    SELECT session_id, title, workspace_root, mode, approval_mode,
                           status, payload_json, created_at, updated_at
                    FROM agent_sessions ORDER BY updated_at DESC LIMIT ?
                    """,
                    (limit,),
                )
            rows = await cursor.fetchall()
            await cursor.close()
            out: list[dict[str, Any]] = []
            for r in rows:
                wt_branch = None
                source_res = None
                try:
                    p = json.loads(r[6])
                    wt_branch = p.get("worktree_branch")
                    source_res = p.get("source_research_id")
                except json.JSONDecodeError:
                    pass
                out.append(
                    {
                        "session_id": r[0],
                        "title": r[1],
                        "workspace_root": r[2],
                        "mode": r[3],
                        "approval_mode": r[4],
                        "status": r[5],
                        "worktree_branch": wt_branch,
                        "source_research_id": source_res,
                        "created_at": r[7],
                        "updated_at": r[8],
                    }
                )
            return out

    async def delete_agent_session(self, session_id: str) -> bool:
        async with aiosqlite.connect(self.db_path) as db:
            cur = await db.execute(
                "DELETE FROM agent_sessions WHERE session_id = ?", (session_id,)
            )
            deleted = cur.rowcount > 0
            await db.execute("DELETE FROM session_events WHERE session_id = ?", (session_id,))
            await db.execute("DELETE FROM checkpoints WHERE session_id = ?", (session_id,))
            await db.execute("DELETE FROM traces WHERE session_id = ?", (session_id,))
            await db.commit()
            return deleted

    async def record_workspace(self, path: Path) -> None:
        resolved = path.resolve()
        now = utc_now_iso()
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT INTO workspaces (path, name, last_used_at)
                VALUES (?, ?, ?)
                ON CONFLICT(path) DO UPDATE SET
                    name = excluded.name,
                    last_used_at = excluded.last_used_at
                """,
                (str(resolved), resolved.name or str(resolved), now),
            )
            await db.commit()

    async def list_workspaces(self, limit: int = 20) -> list[dict[str, Any]]:
        async with (
            aiosqlite.connect(self.db_path) as db,
            db.execute(
                "SELECT path, name, last_used_at FROM workspaces ORDER BY last_used_at DESC LIMIT ?",
                (limit,),
            ) as cursor,
        ):
            rows = await cursor.fetchall()
            return [
                {
                    "path": r[0],
                    "name": r[1],
                    "last_used_at": r[2],
                    "exists": Path(r[0]).is_dir(),
                    "is_git": (Path(r[0]) / ".git").exists(),
                }
                for r in rows
            ]

    async def append_event(
        self, session_id: str, event_type: str, data: dict[str, Any]
    ) -> AgentEvent:
        now = utc_now_iso()
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                """
                INSERT INTO session_events (session_id, event_type, data_json, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (session_id, event_type, json.dumps(data, ensure_ascii=False), now),
            )
            event_id = int(cursor.lastrowid or 0)
            await db.commit()
        return AgentEvent(
            id=event_id,
            event=event_type,
            session_id=session_id,
            data=data,
            timestamp=now,
        )

    async def get_events_after(
        self, session_id: str, last_event_id: int = 0, limit: int = 500
    ) -> list[AgentEvent]:
        async with (
            aiosqlite.connect(self.db_path) as db,
            db.execute(
                """
                SELECT id, session_id, event_type, data_json, created_at
                FROM session_events
                WHERE session_id = ? AND id > ?
                ORDER BY id ASC LIMIT ?
                """,
                (session_id, last_event_id, limit),
            ) as cursor,
        ):
            rows = await cursor.fetchall()
            return [
                AgentEvent(
                    id=int(r[0]),
                    session_id=r[1],
                    event=r[2],
                    data=json.loads(r[3]),
                    timestamp=r[4],
                )
                for r in rows
            ]

    async def save_checkpoint(self, ckpt: CheckpointRecord) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT INTO checkpoints (
                    checkpoint_id, session_id, workspace_root, backend, ref_value, label, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ckpt.checkpoint_id,
                    ckpt.session_id,
                    ckpt.workspace_root,
                    ckpt.backend,
                    ckpt.ref_value,
                    ckpt.label,
                    ckpt.created_at,
                ),
            )
            await db.commit()

    async def get_checkpoint(self, checkpoint_id: str) -> CheckpointRecord | None:
        async with (
            aiosqlite.connect(self.db_path) as db,
            db.execute(
                """
                SELECT checkpoint_id, session_id, workspace_root, backend, ref_value, label, created_at
                FROM checkpoints WHERE checkpoint_id = ?
                """,
                (checkpoint_id,),
            ) as cursor,
        ):
            row = await cursor.fetchone()
            if not row:
                return None
            return CheckpointRecord(
                checkpoint_id=row[0],
                session_id=row[1],
                workspace_root=row[2],
                backend=row[3],
                ref_value=row[4],
                label=row[5],
                created_at=row[6],
            )

    async def list_checkpoints(self, session_id: str) -> list[CheckpointRecord]:
        async with (
            aiosqlite.connect(self.db_path) as db,
            db.execute(
                """
                SELECT checkpoint_id, session_id, workspace_root, backend, ref_value, label, created_at
                FROM checkpoints WHERE session_id = ? ORDER BY created_at DESC
                """,
                (session_id,),
            ) as cursor,
        ):
            rows = await cursor.fetchall()
            return [
                CheckpointRecord(
                    checkpoint_id=r[0],
                    session_id=r[1],
                    workspace_root=r[2],
                    backend=r[3],
                    ref_value=r[4],
                    label=r[5],
                    created_at=r[6],
                )
                for r in rows
            ]

    async def save_approval_rule(self, rule: ApprovalRule) -> ApprovalRule:
        async with aiosqlite.connect(self.db_path) as db:
            # Avoid duplicate pattern + scope + workspace entries by replacing existing match
            await db.execute(
                """
                DELETE FROM approval_rules
                WHERE pattern = ? AND scope = ? AND workspace_root = ?
                """,
                (rule.pattern, rule.scope, rule.workspace_root),
            )
            await db.execute(
                """
                INSERT INTO approval_rules (
                    rule_id, pattern, effect, scope, workspace_root, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    rule.rule_id,
                    rule.pattern,
                    rule.effect,
                    rule.scope,
                    rule.workspace_root,
                    rule.created_at,
                ),
            )
            await db.commit()
        return rule

    async def list_approval_rules(
        self, workspace_root: str | None = None
    ) -> list[ApprovalRule]:
        async with aiosqlite.connect(self.db_path) as db:
            if workspace_root:
                norm = str(Path(workspace_root).resolve())
                cursor = await db.execute(
                    """
                    SELECT rule_id, pattern, effect, scope, workspace_root, created_at
                    FROM approval_rules
                    WHERE scope = 'global' OR workspace_root = ?
                    ORDER BY created_at DESC
                    """,
                    (norm,),
                )
            else:
                cursor = await db.execute(
                    """
                    SELECT rule_id, pattern, effect, scope, workspace_root, created_at
                    FROM approval_rules
                    ORDER BY created_at DESC
                    """
                )
            rows = await cursor.fetchall()
            await cursor.close()
            return [
                ApprovalRule(
                    rule_id=r[0],
                    pattern=r[1],
                    effect=r[2],
                    scope=r[3],
                    workspace_root=r[4],
                    created_at=r[5],
                )
                for r in rows
            ]

    async def delete_approval_rule(self, rule_id: str) -> bool:
        async with aiosqlite.connect(self.db_path) as db:
            cur = await db.execute(
                "DELETE FROM approval_rules WHERE rule_id = ?", (rule_id,)
            )
            await db.commit()
            return cur.rowcount > 0

    async def save_arena_run(self, arena: ArenaRun) -> None:
        arena.updated_at = utc_now_iso()
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT INTO arena_runs (
                    arena_id, title, workspace_root, status, payload_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(arena_id) DO UPDATE SET
                    title = excluded.title,
                    status = excluded.status,
                    payload_json = excluded.payload_json,
                    updated_at = excluded.updated_at
                """,
                (
                    arena.arena_id,
                    arena.title,
                    arena.workspace_root,
                    arena.status,
                    arena.model_dump_json(),
                    arena.created_at,
                    arena.updated_at,
                ),
            )
            await db.commit()

    async def get_arena_run(self, arena_id: str) -> ArenaRun | None:
        async with (
            aiosqlite.connect(self.db_path) as db,
            db.execute(
                "SELECT payload_json FROM arena_runs WHERE arena_id = ?", (arena_id,)
            ) as cursor,
        ):
            row = await cursor.fetchone()
            if not row:
                return None
            return ArenaRun.model_validate_json(row[0])

    async def list_arena_runs(
        self, workspace_root: str | None = None, limit: int = 20
    ) -> list[ArenaRun]:
        async with aiosqlite.connect(self.db_path) as db:
            if workspace_root:
                norm = str(Path(workspace_root).resolve())
                cursor = await db.execute(
                    """
                    SELECT payload_json FROM arena_runs
                    WHERE workspace_root = ?
                    ORDER BY updated_at DESC LIMIT ?
                    """,
                    (norm, limit),
                )
            else:
                cursor = await db.execute(
                    """
                    SELECT payload_json FROM arena_runs
                    ORDER BY updated_at DESC LIMIT ?
                    """,
                    (limit,),
                )
            rows = await cursor.fetchall()
            await cursor.close()
            return [ArenaRun.model_validate_json(r[0]) for r in rows]

    async def delete_arena_run(self, arena_id: str) -> bool:
        async with aiosqlite.connect(self.db_path) as db:
            cur = await db.execute("DELETE FROM arena_runs WHERE arena_id = ?", (arena_id,))
            await db.commit()
            return cur.rowcount > 0
