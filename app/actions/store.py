import sqlite3
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from app.actions.contracts import ActionRecord


@dataclass(frozen=True)
class ActionTransitionEvent:
    transition_id: str
    action_id: str
    action_type: str
    from_status: str | None
    to_status: str
    principal_subject: str
    principal_tenant: str
    version: int


class ActionStore:
    def __init__(self, path: str | Path = "data/actions.sqlite"):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._ensure_action_schema(conn)
            conn.execute(
                """CREATE TABLE IF NOT EXISTS action_transition_outbox (
                    transition_id TEXT PRIMARY KEY,
                    action_id TEXT NOT NULL,
                    action_type TEXT NOT NULL,
                    from_status TEXT,
                    to_status TEXT NOT NULL,
                    principal_subject TEXT NOT NULL,
                    principal_tenant TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    projected INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(action_id, version)
                )"""
            )

    def create_or_get(self, record: ActionRecord) -> ActionRecord:
        with sqlite3.connect(self.path) as conn:
            cursor = conn.execute(
                """INSERT OR IGNORE INTO campaign_review_actions
                (action_id, owner_tenant, idempotency_key, version, record_json)
                VALUES (?, ?, ?, ?, ?)""",
                (
                    record.action_id,
                    record.owner_tenant,
                    record.idempotency_key,
                    record.version,
                    record.model_dump_json(),
                ),
            )
            if cursor.rowcount == 1:
                self._append_transition(conn, previous=None, current=record)
            row = conn.execute(
                """SELECT record_json FROM campaign_review_actions
                WHERE owner_tenant = ? AND idempotency_key = ?""",
                (record.owner_tenant, record.idempotency_key),
            ).fetchone()
        if row is None:
            raise RuntimeError("action proposal could not be persisted")
        return ActionRecord.model_validate_json(row[0])

    def get(self, action_id: str) -> ActionRecord | None:
        with sqlite3.connect(self.path) as conn:
            row = conn.execute(
                "SELECT record_json FROM campaign_review_actions WHERE action_id = ?",
                (action_id,),
            ).fetchone()
        return ActionRecord.model_validate_json(row[0]) if row else None

    def get_by_idempotency_key(
        self,
        idempotency_key: str,
        *,
        owner_tenant: str,
    ) -> ActionRecord | None:
        with sqlite3.connect(self.path) as conn:
            row = conn.execute(
                """SELECT record_json FROM campaign_review_actions
                WHERE owner_tenant = ? AND idempotency_key = ?""",
                (owner_tenant, idempotency_key),
            ).fetchone()
        return ActionRecord.model_validate_json(row[0]) if row else None

    def replace(self, record: ActionRecord, *, expected_version: int) -> bool:
        if record.version != expected_version + 1:
            raise ValueError("replacement version must increment by one")
        with sqlite3.connect(self.path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            previous_row = conn.execute(
                """SELECT record_json FROM campaign_review_actions
                WHERE action_id = ? AND owner_tenant = ? AND version = ?""",
                (record.action_id, record.owner_tenant, expected_version),
            ).fetchone()
            if previous_row is None:
                return False
            previous = ActionRecord.model_validate_json(previous_row[0])
            cursor = conn.execute(
                """UPDATE campaign_review_actions
                SET version = ?, record_json = ?
                WHERE action_id = ? AND owner_tenant = ? AND version = ?""",
                (
                    record.version,
                    record.model_dump_json(),
                    record.action_id,
                    record.owner_tenant,
                    expected_version,
                ),
            )
            if cursor.rowcount == 1:
                self._append_transition(conn, previous=previous, current=record)
        return cursor.rowcount == 1

    def list_unprojected_transitions(
        self,
        action_id: str | None = None,
    ) -> list[ActionTransitionEvent]:
        query = """SELECT transition_id, action_id, action_type, from_status,
                          to_status, principal_subject, principal_tenant, version
                   FROM action_transition_outbox WHERE projected = 0"""
        parameters: tuple[str, ...] = ()
        if action_id is not None:
            query += " AND action_id = ?"
            parameters = (action_id,)
        query += " ORDER BY created_at, rowid"
        with sqlite3.connect(self.path) as conn:
            rows = conn.execute(query, parameters).fetchall()
        return [ActionTransitionEvent(*row) for row in rows]

    def mark_transition_projected(self, transition_id: str) -> None:
        with sqlite3.connect(self.path) as conn:
            conn.execute(
                "UPDATE action_transition_outbox SET projected = 1 WHERE transition_id = ?",
                (transition_id,),
            )

    @staticmethod
    def _ensure_action_schema(conn: sqlite3.Connection) -> None:
        columns = {
            row[1] for row in conn.execute("PRAGMA table_info(campaign_review_actions)").fetchall()
        }
        if not columns:
            ActionStore._create_action_table(conn)
            return
        if "owner_tenant" in columns and ActionStore._has_tenant_unique_key(conn):
            return

        required = {"action_id", "idempotency_key", "version", "record_json"}
        if not required.issubset(columns):
            raise RuntimeError("unsupported campaign_review_actions schema")
        if conn.execute(
            """SELECT 1 FROM sqlite_master
            WHERE type = 'table' AND name = 'campaign_review_actions_legacy'"""
        ).fetchone():
            raise RuntimeError("unfinished campaign_review_actions migration")

        select_columns = "action_id, idempotency_key, version, record_json"
        if "owner_tenant" in columns:
            select_columns += ", owner_tenant"
        migrated_rows: list[tuple[str, str, str, int, str]] = []
        for row in conn.execute(f"SELECT {select_columns} FROM campaign_review_actions").fetchall():
            action_id, idempotency_key, version, record_json, *stored_tenant = row
            record = ActionRecord.model_validate_json(record_json)
            if (
                record.action_id != action_id
                or record.idempotency_key != idempotency_key
                or record.version != version
                or (stored_tenant and record.owner_tenant != stored_tenant[0])
            ):
                raise RuntimeError("campaign_review_actions columns disagree with record_json")
            migrated_rows.append(
                (
                    record.action_id,
                    record.owner_tenant,
                    record.idempotency_key,
                    record.version,
                    record_json,
                )
            )

        conn.execute("ALTER TABLE campaign_review_actions RENAME TO campaign_review_actions_legacy")
        ActionStore._create_action_table(conn)
        conn.executemany(
            """INSERT INTO campaign_review_actions
            (action_id, owner_tenant, idempotency_key, version, record_json)
            VALUES (?, ?, ?, ?, ?)""",
            migrated_rows,
        )
        conn.execute("DROP TABLE campaign_review_actions_legacy")

    @staticmethod
    def _create_action_table(conn: sqlite3.Connection) -> None:
        conn.execute(
            """CREATE TABLE campaign_review_actions (
                action_id TEXT PRIMARY KEY,
                owner_tenant TEXT NOT NULL,
                idempotency_key TEXT NOT NULL,
                version INTEGER NOT NULL,
                record_json TEXT NOT NULL,
                UNIQUE(owner_tenant, idempotency_key)
            )"""
        )

    @staticmethod
    def _has_tenant_unique_key(conn: sqlite3.Connection) -> bool:
        for index in conn.execute("PRAGMA index_list(campaign_review_actions)").fetchall():
            if not index[2]:
                continue
            columns = [
                row[2] for row in conn.execute(f"PRAGMA index_info('{index[1]}')").fetchall()
            ]
            if columns == ["owner_tenant", "idempotency_key"]:
                return True
        return False

    @staticmethod
    def _append_transition(
        conn: sqlite3.Connection,
        *,
        previous: ActionRecord | None,
        current: ActionRecord,
    ) -> None:
        principal_subject = (
            current.cancelled_by or current.confirmed_by or current.created_by_subject
        )
        conn.execute(
            """INSERT INTO action_transition_outbox
            (transition_id, action_id, action_type, from_status, to_status,
             principal_subject, principal_tenant, version)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                f"action_transition_{uuid4().hex}",
                current.action_id,
                current.action_type,
                previous.status.value if previous is not None else None,
                current.status.value,
                principal_subject,
                current.owner_tenant,
                current.version,
            ),
        )
