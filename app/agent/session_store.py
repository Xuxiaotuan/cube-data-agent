"""SQLite-backed conversation memory for AgentScope sessions."""

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from agentscope.message import Msg

from app.auth import Principal


@dataclass
class SessionContext:
    messages: list[dict]
    structured: dict[str, object]
    generation: int


class SessionStore:
    def __init__(self, path: str | Path = "data/agentscope_sessions.sqlite"):
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _initialize(self) -> None:
        with sqlite3.connect(self.path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS agent_sessions (
                    thread_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    region TEXT NOT NULL,
                    messages_json TEXT NOT NULL,
                    structured_json TEXT NOT NULL,
                    generation INTEGER NOT NULL,
                    PRIMARY KEY (thread_id, role, region)
                )
                """
            )

    @staticmethod
    def _identity(principal: Principal) -> tuple[str, str]:
        return principal.role, principal.region or ""

    def load(self, thread_id: str, principal: Principal) -> SessionContext:
        role, region = self._identity(principal)
        with sqlite3.connect(self.path) as conn:
            row = conn.execute(
                """
                SELECT messages_json, structured_json, generation
                FROM agent_sessions
                WHERE thread_id = ? AND role = ? AND region = ?
                """,
                (thread_id, role, region),
            ).fetchone()

        if row is None:
            return SessionContext(messages=[], structured={}, generation=0)

        return SessionContext(
            messages=json.loads(row[0]),
            structured=json.loads(row[1]),
            generation=row[2],
        )

    def append_exchange(
        self,
        thread_id: str,
        principal: Principal,
        question: str,
        answer: str,
        expected_generation: int,
    ) -> SessionContext | None:
        role, region = self._identity(principal)
        with sqlite3.connect(self.path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                """
                SELECT messages_json, structured_json, generation
                FROM agent_sessions
                WHERE thread_id = ? AND role = ? AND region = ?
                """,
                (thread_id, role, region),
            ).fetchone()
            if row is None:
                session = SessionContext(messages=[], structured={}, generation=0)
            else:
                session = SessionContext(
                    messages=json.loads(row[0]),
                    structured=json.loads(row[1]),
                    generation=row[2],
                )
            if session.generation != expected_generation:
                return None

            session.messages.extend(
                [
                    Msg("user", question, "user").to_dict(),
                    Msg("assistant", answer, "assistant").to_dict(),
                ]
            )
            conn.execute(
                """
                INSERT INTO agent_sessions (
                    thread_id, role, region, messages_json, structured_json, generation
                )
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(thread_id, role, region) DO UPDATE SET
                    messages_json = excluded.messages_json,
                    structured_json = excluded.structured_json
                """,
                (
                    thread_id,
                    role,
                    region,
                    json.dumps(session.messages),
                    json.dumps(session.structured),
                    session.generation,
                ),
            )

        return session

    def clear(self, thread_id: str, principal: Principal) -> SessionContext:
        role, region = self._identity(principal)
        with sqlite3.connect(self.path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                """
                SELECT generation FROM agent_sessions
                WHERE thread_id = ? AND role = ? AND region = ?
                """,
                (thread_id, role, region),
            ).fetchone()
            generation = (row[0] if row else 0) + 1
            conn.execute(
                """
                INSERT INTO agent_sessions (
                    thread_id, role, region, messages_json, structured_json, generation
                )
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(thread_id, role, region) DO UPDATE SET
                    messages_json = excluded.messages_json,
                    structured_json = excluded.structured_json,
                    generation = excluded.generation
                """,
                (thread_id, role, region, "[]", "{}", generation),
            )
        return SessionContext(messages=[], structured={}, generation=generation)

    def merge_structured(
        self,
        thread_id: str,
        principal: Principal,
        updates: dict[str, object],
        expected_generation: int,
    ) -> SessionContext | None:
        """Merge reusable structured context without adding assistant output."""
        role, region = self._identity(principal)
        with sqlite3.connect(self.path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                """
                SELECT messages_json, structured_json, generation
                FROM agent_sessions
                WHERE thread_id = ? AND role = ? AND region = ?
                """,
                (thread_id, role, region),
            ).fetchone()
            if row is None:
                session = SessionContext(messages=[], structured={}, generation=0)
            else:
                session = SessionContext(
                    messages=json.loads(row[0]),
                    structured=json.loads(row[1]),
                    generation=row[2],
                )
            if session.generation != expected_generation:
                return None
            session.structured.update(updates)
            conn.execute(
                """
                INSERT INTO agent_sessions (
                    thread_id, role, region, messages_json, structured_json, generation
                )
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(thread_id, role, region) DO UPDATE SET
                    structured_json = excluded.structured_json
                """,
                (
                    thread_id,
                    role,
                    region,
                    json.dumps(session.messages),
                    json.dumps(session.structured),
                    session.generation,
                ),
            )

        return session
