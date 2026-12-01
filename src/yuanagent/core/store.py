from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import aiosqlite

from yuanagent.schemas import ResearchSession, TraceRecord, utc_now_iso


class StateStore:
    """Async SQLite store for session state (resume/HITL) and full execution traces."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path

    async def init(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self.db_path) as db:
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
            await db.commit()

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
        async with aiosqlite.connect(self.db_path) as db, db.execute(
            "SELECT payload_json FROM sessions WHERE session_id = ?", (session_id,)
        ) as cursor:
            row = await cursor.fetchone()
            if not row:
                return None
            return ResearchSession.model_validate_json(row[0])

    async def list_sessions(self, limit: int = 20) -> list[dict[str, Any]]:
        async with aiosqlite.connect(self.db_path) as db, db.execute(
            """
                SELECT session_id, topic, status, created_at, updated_at
                FROM sessions ORDER BY updated_at DESC LIMIT ?
                """,
            (limit,),
        ) as cursor:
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
        async with aiosqlite.connect(self.db_path) as db, db.execute(
            """
                SELECT session_id, agent_name, step_type, model, detail_json,
                       prompt_tokens, completion_tokens, latency_ms, estimated_cost_usd,
                       status, created_at
                FROM traces WHERE session_id = ? ORDER BY id ASC
                """,
            (session_id,),
        ) as cursor:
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
