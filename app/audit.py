from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any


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
                    latency_ms INTEGER,
                    result_row_count INTEGER,
                    error_code TEXT,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )"""
            )

    @staticmethod
    def query_hash(query: dict[str, Any]) -> str:
        raw = json.dumps(query, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def record(self, *, run_id: str, thread_id: str, query: dict[str, Any], skill: str | None,
               model_version: str | None, latency_ms: int | None, result_row_count: int | None,
               error_code: str | None = None) -> None:
        with sqlite3.connect(self.path) as conn:
            conn.execute(
                """INSERT OR REPLACE INTO query_audit
                (run_id, thread_id, skill, model_version, query_hash, query_count,
                 latency_ms, result_row_count, error_code)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (run_id, thread_id, skill, model_version, self.query_hash(query), 1,
                 latency_ms, result_row_count, error_code),
            )
