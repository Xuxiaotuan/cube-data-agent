from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any
from uuid import uuid4


class AuditStore:
    def __init__(self, path: str | Path = "data/audit.sqlite"):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.path) as conn:
            conn.execute(
                """CREATE TABLE IF NOT EXISTS query_audit (
                    run_id TEXT PRIMARY KEY,
                    thread_id TEXT NOT NULL,
                    skill TEXT,
                    model_version TEXT,
                    query_hash TEXT NOT NULL,
                    query_count INTEGER NOT NULL,
                    result_hash TEXT,
                    evidence_refs_json TEXT NOT NULL DEFAULT '[]',
                    latency_ms INTEGER,
                    result_row_count INTEGER,
                    capabilities_used_json TEXT NOT NULL DEFAULT '[]',
                    error_code TEXT,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )"""
            )
            columns = {row[1] for row in conn.execute("PRAGMA table_info(query_audit)")}
            if "result_hash" not in columns:
                conn.execute("ALTER TABLE query_audit ADD COLUMN result_hash TEXT")
            if "evidence_refs_json" not in columns:
                conn.execute("ALTER TABLE query_audit ADD COLUMN evidence_refs_json TEXT NOT NULL DEFAULT '[]'")
            if "capabilities_used_json" not in columns:
                conn.execute("ALTER TABLE query_audit ADD COLUMN capabilities_used_json TEXT NOT NULL DEFAULT '[]'")
            conn.execute(
                """CREATE TABLE IF NOT EXISTS run_event (
                    event_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    sequence_no INTEGER NOT NULL,
                    event_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    payload_hash TEXT NOT NULL,
                    previous_hash TEXT,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(run_id, sequence_no)
                )"""
            )

    @staticmethod
    def query_hash(query: dict[str, Any]) -> str:
        raw = json.dumps(query, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    @classmethod
    def payload_hash(cls, payload: Any) -> str:
        return cls.query_hash(payload if isinstance(payload, dict) else {"value": payload})

    def record(self, *, run_id: str, thread_id: str, query: dict[str, Any], skill: str | None,
               model_version: str | None, latency_ms: int | None, result_row_count: int | None,
               error_code: str | None = None, queries: list[dict[str, Any]] | None = None,
               result: Any | None = None, evidence_refs: list[str] | None = None,
               capabilities_used: list[str] | None = None) -> None:
        query_payload: Any = queries if queries is not None else query
        query_count = len(queries) if queries is not None else (1 if query else 0)
        query_hash = self.payload_hash(query_payload)
        result_hash = self.payload_hash(result) if result is not None else None
        refs_json = json.dumps(evidence_refs or [], ensure_ascii=False, sort_keys=True)
        capabilities_json = json.dumps(capabilities_used or [], ensure_ascii=False, sort_keys=True)
        with sqlite3.connect(self.path) as conn:
            conn.execute(
                """INSERT OR REPLACE INTO query_audit
                (run_id, thread_id, skill, model_version, query_hash, query_count,
                 result_hash, evidence_refs_json, latency_ms, result_row_count,
                 capabilities_used_json, error_code)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (run_id, thread_id, skill, model_version, query_hash, query_count,
                 result_hash, refs_json, latency_ms, result_row_count, capabilities_json, error_code),
            )
            previous = conn.execute(
                "select payload_hash from run_event where run_id = ? order by sequence_no desc limit 1",
                (run_id,),
            ).fetchone()
            payload = {
                "thread_id": thread_id,
                "skill": skill,
                "query_hash": query_hash,
                "query_count": query_count,
                "result_hash": result_hash,
                "evidence_refs": evidence_refs or [],
                "capabilities_used": capabilities_used or [],
                "error_code": error_code,
            }
            payload_json = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            conn.execute(
                """INSERT INTO run_event
                (event_id, run_id, sequence_no, event_type, payload_json, payload_hash, previous_hash)
                VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    uuid4().hex,
                    run_id,
                    (conn.execute("select coalesce(max(sequence_no), 0) from run_event where run_id = ?", (run_id,)).fetchone()[0] + 1),
                    "run_completed" if error_code is None else "run_failed",
                    payload_json,
                    hashlib.sha256(((previous[0] if previous else "") + payload_json).encode("utf-8")).hexdigest(),
                    previous[0] if previous else None,
                ),
            )
