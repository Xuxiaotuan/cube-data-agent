"""SQLite-backed user-turn memory for AgentScope sessions."""

import json
import sqlite3
from pathlib import Path

from app.agent.agentscope_messages import SessionContext, UserTurn


class SessionStore:
    def __init__(self, path: str | Path = "data/agentscope_sessions.sqlite"):
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _initialize(self) -> None:
        with sqlite3.connect(self.path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    thread_id TEXT PRIMARY KEY,
                    messages_json TEXT NOT NULL,
                    structured_json TEXT NOT NULL
                )
                """
            )

    def load(self, thread_id: str) -> SessionContext:
        with sqlite3.connect(self.path) as conn:
            row = conn.execute(
                "SELECT messages_json, structured_json FROM sessions WHERE thread_id = ?",
                (thread_id,),
            ).fetchone()

        if row is None:
            return SessionContext(messages=[], structured={})

        return SessionContext(messages=json.loads(row[0]), structured=json.loads(row[1]))

    def append_user_turn(self, thread_id: str, turn: UserTurn) -> SessionContext:
        with sqlite3.connect(self.path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT messages_json, structured_json FROM sessions WHERE thread_id = ?",
                (thread_id,),
            ).fetchone()
            if row is None:
                session = SessionContext(messages=[], structured={})
            else:
                session = SessionContext(messages=json.loads(row[0]), structured=json.loads(row[1]))

            session.messages.append(turn.question)
            session.structured["request_principal"] = turn.principal
            conn.execute(
                """
                INSERT INTO sessions (thread_id, messages_json, structured_json)
                VALUES (?, ?, ?)
                ON CONFLICT(thread_id) DO UPDATE SET
                    messages_json = excluded.messages_json,
                    structured_json = excluded.structured_json
                """,
                (thread_id, json.dumps(session.messages), json.dumps(session.structured)),
            )

        return session

    def merge_structured(self, thread_id: str, updates: dict[str, object]) -> SessionContext:
        """Merge reusable structured context without adding assistant output."""
        with sqlite3.connect(self.path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT messages_json, structured_json FROM sessions WHERE thread_id = ?",
                (thread_id,),
            ).fetchone()
            if row is None:
                session = SessionContext(messages=[], structured={})
            else:
                session = SessionContext(messages=json.loads(row[0]), structured=json.loads(row[1]))
            session.structured.update(updates)
            conn.execute(
                """
                INSERT INTO sessions (thread_id, messages_json, structured_json)
                VALUES (?, ?, ?)
                ON CONFLICT(thread_id) DO UPDATE SET
                    structured_json = excluded.structured_json
                """,
                (
                    thread_id,
                    json.dumps(session.messages),
                    json.dumps(session.structured),
                ),
            )

        return session
