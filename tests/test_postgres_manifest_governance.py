from __future__ import annotations

import hashlib
import json
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg.errors import InsufficientPrivilege, SerializationFailure
from psycopg.types.json import Jsonb

from app.auth import Principal
from app.infrastructure.postgres_ontology_gateway import PostgresOntologyGateway
from app.ontology.change_service import StaleChangeVersionError
from app.ontology.manifest import (
    SemanticManifest,
    load_bundled_semantic_manifest,
    semantic_manifest_document,
)
from app.ontology.manifest_change import ManifestChangeRequest, publish_manifest_document


PRINCIPAL = Principal(
    role="admin",
    region=None,
    subject="manifest-reviewer",
    tenant="tenant-a",
    scopes=frozenset({"ontology:approve", "ontology:edit", "ontology:read"}),
)
ROOT = Path(__file__).resolve().parents[1]
ADMIN_DSN = os.getenv(
    "LOCAL_ONTOLOGY_ADMIN_DSN",
    "postgresql://analytics:analytics@localhost:5432/analytics",
)
APP_DSN = os.getenv(
    "LOCAL_ONTOLOGY_DATABASE_URL",
    "postgresql://ontology_app:ontology_app@localhost:5432/analytics",
)


def next_manifest(*, status="draft", version=2) -> SemanticManifest:
    payload = load_bundled_semantic_manifest().model_dump(mode="json")
    payload.update({"version": version, "status": status, "name": f"Sales manifest v{version}"})
    canonical = json.dumps(
        {key: value for key, value in payload.items() if key != "content_hash"},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    payload["content_hash"] = hashlib.sha256(canonical.encode()).hexdigest()
    return SemanticManifest.model_validate(payload)


def manifest_request(*, status="draft", version=1) -> ManifestChangeRequest:
    now = datetime(2026, 8, 31, tzinfo=timezone.utc)
    document = next_manifest()
    return ManifestChangeRequest(
        reason="Publish governed definitions",
        base_version=1,
        document=document,
        change_id="manifest-change-1",
        tenant_id="tenant-a",
        content_hash=document.content_hash,
        status=status,
        created_by_subject="manifest-author",
        reviewed_by_subject="manifest-reviewer" if status in {"published", "rejected"} else None,
        created_at=now,
        updated_at=now,
        submitted_at=now if status != "draft" else None,
        reviewed_at=now if status in {"published", "rejected"} else None,
        version=version,
    )


def request_row(request: ManifestChangeRequest):
    return request.model_dump(mode="json")


def published_row(manifest=None):
    manifest = manifest or load_bundled_semantic_manifest()
    return {
        "manifest_id": manifest.manifest_id,
        "version": manifest.version,
        "status": manifest.status,
        "name": manifest.name,
        "owner": manifest.owner,
        "content_hash": manifest.content_hash,
        "document": semantic_manifest_document(manifest),
    }


class Cursor:
    def __init__(self, row=None, *, rowcount=1):
        self.row = row
        self.rowcount = rowcount

    async def fetchone(self):
        return self.row


class GovernanceConnection:
    def __init__(self, *, change_row=None, current_manifest_row=None):
        self.change_row = change_row
        self.current_manifest_row = current_manifest_row or published_row()
        self.statements = []
        self.transaction_depth = 0

    def cursor(self, **_kwargs):
        return GovernanceCursor(self)

    async def execute(self, statement, parameters=None):
        self.statements.append((statement, parameters, self.transaction_depth))
        normalized = " ".join(statement.split())
        if "SELECT set_config" in normalized:
            return Cursor()
        if "INSERT INTO ontology.manifest_change_request" in normalized:
            return Cursor()
        if "UPDATE ontology.manifest_change_request" in normalized:
            return Cursor(rowcount=1)
        if "INSERT INTO ontology.semantic_manifest" in normalized:
            return Cursor()
        if "ontology.publish_semantic_manifest" in normalized:
            approved = manifest_request(status="published", version=3)
            return Cursor(row=request_row(approved))
        raise AssertionError(f"unexpected direct SQL: {normalized}")

    @asynccontextmanager
    async def transaction(self):
        self.transaction_depth += 1
        try:
            yield
        finally:
            self.transaction_depth -= 1


class GovernanceCursor:
    def __init__(self, connection):
        self.connection = connection
        self.row = None
        self.rowcount = 1

    async def execute(self, statement, parameters=None):
        self.connection.statements.append(
            (statement, parameters, self.connection.transaction_depth)
        )
        normalized = " ".join(statement.split())
        if "FROM ontology.manifest_change_request" in normalized:
            self.row = self.connection.change_row
        elif "FROM ontology.semantic_manifest" in normalized:
            self.row = self.connection.current_manifest_row
        elif "ontology.publish_semantic_manifest" in normalized:
            if self.connection.current_manifest_row["version"] != parameters[2]:
                raise SerializationFailure("manifest version is stale")
            self.row = request_row(manifest_request(status="published", version=3))
        else:
            raise AssertionError(f"unexpected cursor SQL: {normalized}")
        return self

    async def fetchone(self):
        return self.row


class GovernancePool:
    def __init__(self, connection):
        self.connection_value = connection

    @asynccontextmanager
    async def connection(self):
        yield self.connection_value


@pytest.mark.asyncio
async def test_create_manifest_change_checks_base_and_inserts_inside_one_transaction():
    request = manifest_request()
    connection = GovernanceConnection()
    gateway = PostgresOntologyGateway(GovernancePool(connection))

    result = await gateway.create_manifest_change(request, principal=PRINCIPAL)

    assert result == request
    business_statements = [item for item in connection.statements if "set_config" not in item[0]]
    assert "FROM ontology.semantic_manifest" in business_statements[0][0]
    assert "INSERT INTO ontology.manifest_change_request" in business_statements[1][0]
    assert all(depth == 1 for _, _, depth in business_statements)


@pytest.mark.asyncio
async def test_publish_manifest_change_uses_the_controlled_database_function():
    pending = manifest_request(status="pending_review", version=2)
    approved = manifest_request(status="published", version=3)
    published = next_manifest(status="published")
    connection = GovernanceConnection(change_row=request_row(pending))
    gateway = PostgresOntologyGateway(GovernancePool(connection))

    result = await gateway.publish_manifest_change(
        approved,
        published,
        expected_request_version=2,
        expected_manifest_version=1,
        principal=PRINCIPAL,
    )

    assert result == approved
    business_sql = [
        " ".join(statement.split())
        for statement, _, _ in connection.statements
        if "set_config" not in statement
    ]
    assert len(business_sql) == 1
    assert "ontology.publish_semantic_manifest" in business_sql[0]
    assert not any(statement.startswith("INSERT") for statement in business_sql)
    assert not any(statement.startswith("UPDATE") for statement in business_sql)
    assert all(depth == 1 for statement, _, depth in connection.statements if "set_config" not in statement)


@pytest.mark.asyncio
async def test_publish_manifest_change_does_not_insert_when_current_manifest_is_stale():
    pending = manifest_request(status="pending_review", version=2)
    approved = pending.model_copy(update={"status": "published", "version": 3})
    newer = next_manifest(status="published", version=3)
    current = published_row(newer)
    connection = GovernanceConnection(
        change_row=request_row(pending),
        current_manifest_row=current,
    )
    gateway = PostgresOntologyGateway(GovernancePool(connection))

    with pytest.raises(StaleChangeVersionError):
        await gateway.publish_manifest_change(
            approved,
            next_manifest(status="published"),
            expected_request_version=2,
            expected_manifest_version=1,
            principal=PRINCIPAL,
        )

    assert not any(
        "INSERT INTO ontology.semantic_manifest" in statement
        for statement, _, _ in connection.statements
    )


@pytest.fixture
def live_manifest_schema():
    if os.getenv("RUN_LOCAL_ONTOLOGY_EVALS") != "1":
        pytest.skip("set RUN_LOCAL_ONTOLOGY_EVALS=1 to run real PostgreSQL checks")
    with psycopg.connect(ADMIN_DSN, autocommit=True) as connection:
        connection.execute((ROOT / "data" / "local_ontology.sql").read_text(encoding="utf-8"))
        connection.execute(
            (ROOT / "app" / "infrastructure" / "semantic_manifest.sql").read_text(
                encoding="utf-8"
            )
        )
        manifest = load_bundled_semantic_manifest()
        connection.execute(
            "SELECT ontology.bootstrap_semantic_manifest(%s)",
            (Jsonb(semantic_manifest_document(manifest)),),
        )


def _set_manifest_principal(connection, *, subject: str, scopes: str) -> None:
    connection.execute("SELECT set_config('ontology.tenant_id', 'tenant-a', true)")
    connection.execute("SELECT set_config('ontology.subject', %s, true)", (subject,))
    connection.execute("SELECT set_config('ontology.role', 'admin', true)")
    connection.execute("SELECT set_config('ontology.region', '', true)")
    connection.execute("SELECT set_config('ontology.scopes', %s, true)", (scopes,))


def _insert_live_request(connection, request: ManifestChangeRequest) -> None:
    parameters = request.model_dump(mode="json")
    parameters["document"] = Jsonb(semantic_manifest_document(request.document))
    connection.execute(
        """
        INSERT INTO ontology.manifest_change_request (
            tenant_id, change_id, base_version, document, content_hash,
            reason, status, created_by_subject, reviewed_by_subject,
            review_reason, created_at, updated_at, submitted_at,
            reviewed_at, version
        ) VALUES (
            %(tenant_id)s, %(change_id)s, %(base_version)s, %(document)s,
            %(content_hash)s, %(reason)s, %(status)s, %(created_by_subject)s,
            %(reviewed_by_subject)s, %(review_reason)s, %(created_at)s,
            %(updated_at)s, %(submitted_at)s, %(reviewed_at)s, %(version)s
        )
        """,
        parameters,
    )


def test_app_role_cannot_insert_a_published_manifest_directly(live_manifest_schema):
    manifest = next_manifest(status="published", version=999_999)
    with psycopg.connect(APP_DSN) as connection:
        with pytest.raises(InsufficientPrivilege):
            connection.execute(
                """
                INSERT INTO ontology.semantic_manifest (
                    manifest_id, version, status, name, owner, content_hash, document
                ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    manifest.manifest_id,
                    manifest.version,
                    manifest.status,
                    manifest.name,
                    manifest.owner,
                    manifest.content_hash,
                    Jsonb(semantic_manifest_document(manifest)),
                ),
            )


@pytest.mark.parametrize("status", ["draft", "rejected"])
def test_unrelated_reader_cannot_read_non_reviewable_manifest_requests(
    live_manifest_schema,
    status,
):
    request = manifest_request(status=status, version=1 if status == "draft" else 3).model_copy(
        update={"change_id": f"manifest-private-{uuid4().hex}"}
    )
    with psycopg.connect(ADMIN_DSN, autocommit=True) as admin:
        _insert_live_request(admin, request)
    try:
        with psycopg.connect(APP_DSN) as connection:
            _set_manifest_principal(
                connection,
                subject="unrelated-reader",
                scopes="ontology:read",
            )
            row = connection.execute(
                "SELECT change_id FROM ontology.manifest_change_request WHERE change_id = %s",
                (request.change_id,),
            ).fetchone()
            assert row is None
    finally:
        with psycopg.connect(ADMIN_DSN, autocommit=True) as admin:
            admin.execute(
                "DELETE FROM ontology.manifest_change_request WHERE change_id = %s",
                (request.change_id,),
            )


def test_editor_cannot_review_a_pending_manifest_request(live_manifest_schema):
    request = manifest_request(status="pending_review", version=2).model_copy(
        update={"change_id": f"manifest-editor-review-{uuid4().hex}"}
    )
    with psycopg.connect(ADMIN_DSN, autocommit=True) as admin:
        _insert_live_request(admin, request)
    try:
        with psycopg.connect(APP_DSN) as connection:
            _set_manifest_principal(
                connection,
                subject=request.created_by_subject,
                scopes="ontology:edit",
            )
            updated = connection.execute(
                """
                UPDATE ontology.manifest_change_request
                SET status = 'rejected', reviewed_by_subject = 'another-reviewer',
                    review_reason = 'not allowed', reviewed_at = now(),
                    updated_at = now(), version = version + 1
                WHERE change_id = %s
                """,
                (request.change_id,),
            )
            assert updated.rowcount == 0
    finally:
        with psycopg.connect(ADMIN_DSN, autocommit=True) as admin:
            admin.execute(
                "DELETE FROM ontology.manifest_change_request WHERE change_id = %s",
                (request.change_id,),
            )


def test_controlled_publish_function_is_atomic_and_rejects_self_review(live_manifest_schema):
    with psycopg.connect(ADMIN_DSN) as admin:
        row = admin.execute(
            """
            SELECT document FROM ontology.semantic_manifest
            WHERE status = 'published'
            ORDER BY published_at DESC, version DESC, manifest_id
            LIMIT 1
            """
        ).fetchone()
        assert row is not None
        current = SemanticManifest.model_validate(row[0])

    draft_payload = semantic_manifest_document(current)
    draft_payload.update(
        {
            "version": current.version + 1,
            "status": "draft",
            "name": f"Sales manifest v{current.version + 1}",
        }
    )
    draft_payload["content_hash"] = hashlib.sha256(
        json.dumps(
            {key: value for key, value in draft_payload.items() if key != "content_hash"},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    draft = SemanticManifest.model_validate(draft_payload)
    request = manifest_request(status="pending_review", version=2).model_copy(
        update={
            "change_id": f"manifest-controlled-publish-{uuid4().hex}",
            "base_version": current.version,
            "document": draft,
            "content_hash": draft.content_hash,
            "created_by_subject": "manifest-author",
        }
    )
    published = publish_manifest_document(draft)
    with psycopg.connect(ADMIN_DSN, autocommit=True) as admin:
        _insert_live_request(admin, request)
    try:
        with psycopg.connect(APP_DSN) as connection:
            _set_manifest_principal(
                connection,
                subject=request.created_by_subject,
                scopes="ontology:approve",
            )
            with pytest.raises(InsufficientPrivilege):
                connection.execute(
                    "SELECT * FROM ontology.publish_semantic_manifest(%s, %s, %s, %s, %s, %s)",
                    (
                        request.change_id,
                        request.version,
                        current.version,
                        Jsonb(semantic_manifest_document(published)),
                        request.updated_at,
                        request.updated_at,
                    ),
                )

        with psycopg.connect(APP_DSN) as connection:
            _set_manifest_principal(
                connection,
                subject="manifest-reviewer",
                scopes="ontology:approve",
            )
            row = connection.execute(
                "SELECT * FROM ontology.publish_semantic_manifest(%s, %s, %s, %s, %s, %s)",
                (
                    request.change_id,
                    request.version,
                    current.version,
                    Jsonb(semantic_manifest_document(published)),
                    request.updated_at,
                    request.updated_at,
                ),
            ).fetchone()
            assert row is not None
            assert row[6] == "published"
            connection.rollback()

        with psycopg.connect(ADMIN_DSN) as admin:
            stored = admin.execute(
                "SELECT status, version FROM ontology.manifest_change_request WHERE change_id = %s",
                (request.change_id,),
            ).fetchone()
            assert stored == ("pending_review", 2)
    finally:
        with psycopg.connect(ADMIN_DSN, autocommit=True) as admin:
            admin.execute(
                "DELETE FROM ontology.manifest_change_request WHERE change_id = %s",
                (request.change_id,),
            )
