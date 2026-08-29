"""SQLite-backed user-turn memory for AgentScope sessions."""

import json
import sqlite3
from pathlib import Path

from app.agent.agentscope_messages import SessionContext, UserTurn


class SessionStore:
    def __init__(self, path: str | Path = "data/agentscope_sessions.sqlite"):
        self.path = str(path)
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
        session = self.load(thread_id)
        session.messages.append(turn.question)
        session.structured["request_principal"] = turn.principal

        with sqlite3.connect(self.path) as conn:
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
