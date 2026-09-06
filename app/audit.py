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
                    principal_subject TEXT,
                    principal_tenant TEXT,
                    ontology_evidence_refs_json TEXT NOT NULL DEFAULT '[]',
                    claim_ids_json TEXT NOT NULL DEFAULT '[]',
                    action_ids_json TEXT NOT NULL DEFAULT '[]',
                    semantic_audit_json TEXT,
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
            if "principal_subject" not in columns:
                conn.execute("ALTER TABLE query_audit ADD COLUMN principal_subject TEXT")
            if "principal_tenant" not in columns:
                conn.execute("ALTER TABLE query_audit ADD COLUMN principal_tenant TEXT")
            if "ontology_evidence_refs_json" not in columns:
                conn.execute(
                    "ALTER TABLE query_audit ADD COLUMN "
                    "ontology_evidence_refs_json TEXT NOT NULL DEFAULT '[]'"
                )
            if "claim_ids_json" not in columns:
                conn.execute(
                    "ALTER TABLE query_audit ADD COLUMN claim_ids_json TEXT NOT NULL DEFAULT '[]'"
                )
            if "action_ids_json" not in columns:
                conn.execute(
                    "ALTER TABLE query_audit ADD COLUMN action_ids_json TEXT NOT NULL DEFAULT '[]'"
                )
            if "semantic_audit_json" not in columns:
                conn.execute("ALTER TABLE query_audit ADD COLUMN semantic_audit_json TEXT")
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

    def record(
        self,
        *,
        run_id: str,
        thread_id: str,
        query: dict[str, Any],
        skill: str | None,
        model_version: str | None,
        latency_ms: int | None,
        result_row_count: int | None,
        error_code: str | None = None,
        queries: list[dict[str, Any]] | None = None,
        result: Any | None = None,
        evidence_refs: list[str] | None = None,
        capabilities_used: list[str] | None = None,
        principal_subject: str | None = None,
        principal_tenant: str | None = None,
        ontology_evidence_refs: list[str] | None = None,
        claim_ids: list[str] | None = None,
        action_ids: list[str] | None = None,
        semantic_audit: dict[str, Any] | None = None,
    ) -> None:
        query_payload: Any = queries if queries is not None else query
        query_count = len(queries) if queries is not None else (1 if query else 0)
        query_hash = self.payload_hash(query_payload)
        result_hash = self.payload_hash(result) if result is not None else None
        refs_json = json.dumps(evidence_refs or [], ensure_ascii=False, sort_keys=True)
        capabilities_json = json.dumps(capabilities_used or [], ensure_ascii=False, sort_keys=True)
        ontology_refs_json = json.dumps(
            ontology_evidence_refs or [], ensure_ascii=False, sort_keys=True
        )
        claim_ids_json = json.dumps(claim_ids or [], ensure_ascii=False, sort_keys=True)
        action_ids_json = json.dumps(action_ids or [], ensure_ascii=False, sort_keys=True)
        semantic_audit_json = (
            json.dumps(semantic_audit, ensure_ascii=False, sort_keys=True)
            if semantic_audit is not None
            else None
        )
        with sqlite3.connect(self.path) as conn:
            conn.execute(
                """INSERT OR REPLACE INTO query_audit
                (run_id, thread_id, skill, model_version, query_hash, query_count,
                 result_hash, evidence_refs_json, latency_ms, result_row_count,
                 capabilities_used_json, principal_subject, principal_tenant,
                 ontology_evidence_refs_json, claim_ids_json, action_ids_json,
                 semantic_audit_json, error_code)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (run_id, thread_id, skill, model_version, query_hash, query_count,
                 result_hash, refs_json, latency_ms, result_row_count, capabilities_json,
                 principal_subject, principal_tenant, ontology_refs_json, claim_ids_json,
                 action_ids_json, semantic_audit_json, error_code),
            )
            payload = {
                "thread_id": thread_id,
                "skill": skill,
                "query_hash": query_hash,
                "query_count": query_count,
                "result_hash": result_hash,
                "evidence_refs": evidence_refs or [],
                "capabilities_used": capabilities_used or [],
                "principal_subject": principal_subject,
                "principal_tenant": principal_tenant,
                "ontology_evidence_refs": ontology_evidence_refs or [],
                "claim_ids": claim_ids or [],
                "action_ids": action_ids or [],
                "semantic_audit": semantic_audit,
                "error_code": error_code,
            }
            self._append_event(
                conn,
                run_id=run_id,
                event_type="run_completed" if error_code is None else "run_failed",
                payload=payload,
            )

    def record_action_transition(
        self,
        *,
        transition_id: str,
        run_id: str,
        action_id: str,
        action_type: str,
        from_status: str | None,
        to_status: str,
        principal_subject: str,
        principal_tenant: str,
        version: int,
    ) -> None:
        payload = {
            "action_id": action_id,
            "action_type": action_type,
            "from_status": from_status,
            "to_status": to_status,
            "principal_subject": principal_subject,
            "principal_tenant": principal_tenant,
            "version": version,
        }
        with sqlite3.connect(self.path) as conn:
            self._append_event(
                conn,
                run_id=run_id,
                event_type="action_state_changed",
                payload=payload,
                event_id=transition_id,
                ignore_duplicate=True,
            )

    @staticmethod
    def _append_event(
        conn: sqlite3.Connection,
        *,
        run_id: str,
        event_type: str,
        payload: dict[str, Any],
        event_id: str | None = None,
        ignore_duplicate: bool = False,
    ) -> None:
        previous = conn.execute(
            """
            SELECT payload_hash FROM run_event
            WHERE run_id = ? ORDER BY sequence_no DESC LIMIT 1
            """,
            (run_id,),
        ).fetchone()
        sequence_no = conn.execute(
            "SELECT coalesce(max(sequence_no), 0) FROM run_event WHERE run_id = ?",
            (run_id,),
        ).fetchone()[0] + 1
        payload_json = json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        previous_hash = previous[0] if previous else None
        payload_hash = hashlib.sha256(
            ((previous_hash or "") + payload_json).encode("utf-8")
        ).hexdigest()
        statement = (
            """INSERT OR IGNORE INTO run_event
            (event_id, run_id, sequence_no, event_type, payload_json, payload_hash, previous_hash)
            VALUES (?, ?, ?, ?, ?, ?, ?)"""
            if ignore_duplicate
            else """INSERT INTO run_event
            (event_id, run_id, sequence_no, event_type, payload_json, payload_hash, previous_hash)
            VALUES (?, ?, ?, ?, ?, ?, ?)"""
        )
        conn.execute(
            statement,
            (
                event_id or uuid4().hex,
                run_id,
                sequence_no,
                event_type,
                payload_json,
                payload_hash,
                previous_hash,
            ),
        )
