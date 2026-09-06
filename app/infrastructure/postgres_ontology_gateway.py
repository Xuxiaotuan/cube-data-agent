from __future__ import annotations

from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date
from typing import AsyncIterator
from uuid import uuid4

from psycopg import AsyncConnection, OperationalError, ProgrammingError
from psycopg.errors import (
    CheckViolation,
    ForeignKeyViolation,
    InsufficientPrivilege,
    NoDataFound,
    NotNullViolation,
    SerializationFailure,
    UniqueViolation,
)
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool
from pydantic import TypeAdapter, ValidationError

from app.auth import Principal
from app.cube.catalog import SemanticCatalog
from app.ontology.change_contracts import (
    OntologyChangeRequest,
    OntologySource,
    OntologyTargetKind,
)
from app.ontology.change_service import StaleChangeVersionError
from app.ontology.contracts import (
    BusinessObject,
    DimensionBinding,
    MetricReference,
    OntologyEvent,
    OntologyLink,
    ObjectType,
)
from app.ontology.gateway import (
    CampaignReviewResult,
    DefinitiveOntologyActionError,
    UncertainOntologyActionError,
)
from app.ontology.manifest import (
    RUNTIME_SUPPORTED_OBJECT_TYPE_IDS,
    SemanticManifest,
    semantic_manifest_document,
    validate_manifest_cube_contract,
)
from app.ontology.manifest_change import ManifestChangeRequest


_OBJECT_ADAPTER = TypeAdapter(BusinessObject)
_LINK_ADAPTER = TypeAdapter(OntologyLink)
_EVENT_ADAPTER = TypeAdapter(OntologyEvent)
_BINDING_ADAPTER = TypeAdapter(DimensionBinding)
_METRIC_ADAPTER = TypeAdapter(MetricReference)
_SUPPORTED_OBJECT_TYPES = set(RUNTIME_SUPPORTED_OBJECT_TYPE_IDS)


@dataclass(frozen=True)
class TargetTable:
    table: str
    id_column: str
    adapter: TypeAdapter
    columns: tuple[str, ...]
    mutable_columns: tuple[str, ...]
    identity_columns: tuple[str, ...]


_TARGETS = {
    "object": TargetTable(
        table="business_object",
        id_column="object_id",
        adapter=_OBJECT_ADAPTER,
        columns=("object_id", "object_type", "name", "valid_from", "valid_to"),
        mutable_columns=("name", "valid_from", "valid_to"),
        identity_columns=("object_id", "object_type"),
    ),
    "link": TargetTable(
        table="object_link",
        id_column="link_id",
        adapter=_LINK_ADAPTER,
        columns=(
            "link_id",
            "link_type",
            "source_object_id",
            "target_object_id",
            "valid_from",
            "valid_to",
        ),
        mutable_columns=(
            "link_type",
            "source_object_id",
            "target_object_id",
            "valid_from",
            "valid_to",
        ),
        identity_columns=("link_id",),
    ),
    "event": TargetTable(
        table="business_event",
        id_column="event_id",
        adapter=_EVENT_ADAPTER,
        columns=(
            "event_id",
            "event_type",
            "campaign_id",
            "occurred_at",
            "planned_end_on",
            "actual_end_on",
            "valid_from",
            "valid_to",
        ),
        mutable_columns=(
            "campaign_id",
            "occurred_at",
            "planned_end_on",
            "actual_end_on",
            "valid_from",
            "valid_to",
        ),
        identity_columns=("event_id", "event_type"),
    ),
    "binding": TargetTable(
        table="dimension_binding",
        id_column="binding_id",
        adapter=_BINDING_ADAPTER,
        columns=(
            "binding_id",
            "object_id",
            "object_type",
            "cube_member_id",
            "cube_filter_value",
            "valid_from",
            "valid_to",
        ),
        mutable_columns=(
            "object_id",
            "object_type",
            "cube_member_id",
            "cube_filter_value",
            "valid_from",
            "valid_to",
        ),
        identity_columns=("binding_id",),
    ),
    "metric_reference": TargetTable(
        table="metric_reference",
        id_column="metric_id",
        adapter=_METRIC_ADAPTER,
        columns=(
            "metric_id",
            "cube_member_id",
            "display_name",
            "owner",
            "certification_status",
            "valid_from",
            "valid_to",
        ),
        mutable_columns=(
            "cube_member_id",
            "display_name",
            "owner",
            "certification_status",
            "valid_from",
            "valid_to",
        ),
        identity_columns=("metric_id",),
    ),
}

# Compatibility name for callers of the original Task 2 plan. The service-level
# error remains canonical so API conflict mapping does not depend on persistence.
StaleOntologyVersionError = StaleChangeVersionError


@dataclass
class PostgresOntologyRuntime:
    """Infrastructure-owned pool lifecycle for the local Ontology gateway."""

    gateway: "PostgresOntologyGateway"
    _pool: AsyncConnectionPool

    async def probe(self) -> None:
        await self.gateway.probe()

    async def close(self) -> None:
        await self._pool.close()


async def create_postgres_ontology_runtime(
    conninfo: str,
    *,
    min_size: int = 1,
    max_size: int = 10,
) -> PostgresOntologyRuntime:
    """Create the only psycopg pool used by the Local Ontology runtime."""
    pool = AsyncConnectionPool(conninfo, min_size=min_size, max_size=max_size, open=False)
    try:
        await pool.open()
    except BaseException:
        try:
            await pool.close()
        except BaseException:
            pass
        raise
    return PostgresOntologyRuntime(gateway=PostgresOntologyGateway(pool), _pool=pool)


class PostgresOntologyGateway:
    """PostgreSQL-backed Ontology adapter with transaction-local RLS context."""

    def __init__(self, pool: AsyncConnectionPool):
        self._pool = pool

    async def get_published_manifest(self) -> SemanticManifest:
        async with self._pool.connection() as connection:
            async with connection.transaction():
                row = await self._published_manifest_row(connection)
        if row is None:
            raise RuntimeError("no published semantic manifest; run explicit initialization")
        return self._semantic_manifest(row)

    async def initialize_semantic_manifest(
        self,
        manifest: SemanticManifest,
        *,
        catalog: SemanticCatalog,
    ) -> bool:
        if manifest.status != "published" or manifest.version != 1:
            raise ValueError("initial semantic manifest must be published version 1")
        validate_manifest_cube_contract(manifest, catalog)
        async with self._pool.connection() as connection:
            async with connection.transaction():
                cursor = await connection.execute(
                    "SELECT ontology.bootstrap_semantic_manifest(%s)",
                    (Jsonb(semantic_manifest_document(manifest)),),
                )
                row = await cursor.fetchone()
        if row is None or not isinstance(row[0], bool):
            raise RuntimeError("semantic manifest initialization returned an invalid result")
        return row[0]

    async def _published_manifest_row(
        self,
        connection: AsyncConnection,
        *,
        lock: bool = False,
    ):
        lock_clause = " FOR SHARE" if lock else ""
        cursor = await self._execute_dict(
            connection,
            f"""
            SELECT manifest_id, version, status, name, owner, content_hash, document
            FROM ontology.semantic_manifest
            WHERE status = 'published'
            ORDER BY published_at DESC, version DESC, manifest_id
            LIMIT 1{lock_clause}
            """,
        )
        return await cursor.fetchone()

    @staticmethod
    def _semantic_manifest(row: dict) -> SemanticManifest:
        manifest = SemanticManifest.model_validate(row["document"])
        identity = (
            row["manifest_id"],
            row["version"],
            row["status"],
            row["name"],
            row["owner"],
            row["content_hash"],
        )
        if identity != (
            manifest.manifest_id,
            manifest.version,
            manifest.status,
            manifest.name,
            manifest.owner,
            manifest.content_hash,
        ) or manifest.status != "published":
            raise RuntimeError("Published semantic manifest identity is invalid")
        return manifest

    async def create_manifest_change(
        self,
        request: ManifestChangeRequest,
        *,
        principal: Principal,
    ) -> ManifestChangeRequest:
        async with self._principal_transaction(principal) as connection:
            published_row = await self._published_manifest_row(connection, lock=True)
            if published_row is None:
                raise StaleChangeVersionError("manifest version is stale")
            published = self._semantic_manifest(published_row)
            if (
                published.version != request.base_version
                or published.manifest_id != request.document.manifest_id
            ):
                raise StaleChangeVersionError("manifest version is stale")
            try:
                await connection.execute(
                    """
                    INSERT INTO ontology.manifest_change_request (
                        tenant_id, change_id, base_version, document, content_hash,
                        reason, status, created_by_subject, reviewed_by_subject,
                        review_reason, created_at, updated_at, submitted_at,
                        reviewed_at, version
                    ) VALUES (
                        current_setting('ontology.tenant_id'), %s, %s, %s, %s,
                        %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                    )
                    """,
                    self._manifest_change_parameters(request),
                )
            except UniqueViolation:
                raise StaleChangeVersionError("manifest change conflicts with current data") from None
        return request

    async def get_manifest_change(
        self,
        change_id: str,
        *,
        principal: Principal,
    ) -> ManifestChangeRequest:
        async with self._principal_transaction(principal) as connection:
            row = await self._get_manifest_change_row(connection, change_id)
        if row is None:
            raise LookupError("Manifest change was not found")
        return self._manifest_change_request(row)

    async def update_manifest_change(
        self,
        request: ManifestChangeRequest,
        *,
        expected_version: int,
        principal: Principal,
    ) -> ManifestChangeRequest:
        async with self._principal_transaction(principal) as connection:
            row = await self._get_manifest_change_row(connection, request.change_id, lock=True)
            if row is None:
                raise LookupError("Manifest change was not found")
            current = self._manifest_change_request(row)
            self._validate_manifest_change_update(current, request, expected_version)
            await self._update_manifest_change_row(
                connection,
                request,
                expected_version=expected_version,
            )
        return request

    async def publish_manifest_change(
        self,
        request: ManifestChangeRequest,
        published_manifest: SemanticManifest,
        *,
        expected_request_version: int,
        expected_manifest_version: int,
        principal: Principal,
    ) -> ManifestChangeRequest:
        try:
            async with self._principal_transaction(principal) as connection:
                cursor = await self._execute_dict(
                    connection,
                    """
                    SELECT * FROM ontology.publish_semantic_manifest(
                        %s, %s, %s, %s, %s, %s
                    )
                    """,
                    (
                        request.change_id,
                        expected_request_version,
                        expected_manifest_version,
                        Jsonb(semantic_manifest_document(published_manifest)),
                        request.reviewed_at,
                        request.updated_at,
                    ),
                )
                row = await cursor.fetchone()
        except (SerializationFailure, UniqueViolation):
            raise StaleChangeVersionError("manifest version is stale") from None
        if row is None:
            raise LookupError("Manifest change was not found")
        return self._manifest_change_request(row)

    async def probe(self) -> None:
        async with self._pool.connection() as connection:
            async with connection.transaction():
                version_row = await connection.execute(
                    "SELECT version FROM ontology.schema_version ORDER BY version DESC LIMIT 1"
                )
                version = await version_row.fetchone()
                if version is None or version[0] != 3:
                    raise RuntimeError("Local Ontology schema version is unsupported")
                role_row = await connection.execute(
                    """
                    SELECT role.rolsuper,
                           role.rolbypassrls,
                           EXISTS (
                               SELECT 1
                               FROM pg_class AS relation
                               JOIN pg_namespace AS schema
                                 ON schema.oid = relation.relnamespace
                               WHERE schema.nspname = 'ontology'
                                 AND relation.relowner = role.oid
                           )
                    FROM pg_roles AS role
                    WHERE role.rolname = current_user
                    """
                )
                role_security = await role_row.fetchone()
                if role_security is None or any(role_security):
                    raise RuntimeError("Local Ontology role security is invalid")
                privilege_row = await connection.execute(
                    """
                    SELECT EXISTS (
                        SELECT 1
                        FROM pg_class AS relation
                        JOIN pg_namespace AS schema ON schema.oid = relation.relnamespace
                        WHERE schema.nspname = 'analytics'
                          AND relation.relkind IN ('r', 'p', 'v', 'm', 'f')
                          AND has_table_privilege(current_user, relation.oid, 'SELECT')
                    )
                    """
                )
                privilege = await privilege_row.fetchone()
                if privilege is None or privilege[0]:
                    raise RuntimeError("Local Ontology role has analytics privileges")

    async def list_sources(
        self,
        target_kind: OntologyTargetKind | None = None,
        *,
        principal: Principal,
    ) -> list[OntologySource]:
        targets = (
            [(target_kind, self._target(target_kind))]
            if target_kind is not None
            else list(_TARGETS.items())
        )
        sources: list[OntologySource] = []
        async with self._principal_transaction(principal) as connection:
            for kind, target in targets:
                cursor = await self._execute_dict(
                    connection,
                    f"""
                    SELECT {", ".join(target.columns)}, version
                    FROM ontology.{target.table}
                    ORDER BY {target.id_column}
                    """,
                )
                sources.extend(
                    self._source(kind, target, row) for row in await cursor.fetchall()
                )
        return sources

    async def get_source(
        self,
        target_kind: OntologyTargetKind,
        target_id: str,
        *,
        principal: Principal,
    ) -> OntologySource:
        target = self._target(target_kind)
        async with self._principal_transaction(principal) as connection:
            row = await self._get_source_row(connection, target, target_id)
        if row is None:
            raise LookupError("Ontology source was not found")
        return self._source(target_kind, target, row)

    async def create_change(
        self,
        request: OntologyChangeRequest,
        *,
        principal: Principal,
    ) -> OntologyChangeRequest:
        target = self._target(request.target_kind)
        proposed_payload = self._validated_payload(target, request.proposed_payload)
        async with self._governance_transaction(principal) as connection:
            await connection.execute(
                """
                INSERT INTO ontology.change_request (
                    tenant_id, change_id, target_kind, target_id, base_version,
                    proposed_payload, reason, source_run_id, source_evidence_id,
                    status, created_by_subject, reviewed_by_subject, review_reason,
                    created_at, updated_at, submitted_at, reviewed_at, version
                ) VALUES (
                    %s, %s, %s, %s, %s, %s, %s, %s, %s,
                    %s, %s, %s, %s, %s, %s, %s, %s, %s
                )
                """,
                (
                    request.tenant_id,
                    request.change_id,
                    request.target_kind,
                    request.target_id,
                    request.base_version,
                    Jsonb(proposed_payload),
                    request.reason,
                    request.source_run_id,
                    request.source_evidence_id,
                    request.status,
                    request.created_by_subject,
                    request.reviewed_by_subject,
                    request.review_reason,
                    request.created_at,
                    request.updated_at,
                    request.submitted_at,
                    request.reviewed_at,
                    request.version,
                ),
            )
            await self._insert_audit(
                connection,
                request,
                actor_subject=self._subject(principal),
                target_version=request.base_version,
                before_payload=None,
                after_payload=proposed_payload,
            )
        return request

    async def get_change(
        self,
        change_id: str,
        *,
        principal: Principal,
    ) -> OntologyChangeRequest:
        async with self._principal_transaction(principal) as connection:
            row = await self._get_change_row(connection, change_id)
        if row is None:
            raise LookupError("Ontology change was not found")
        return self._change_request(row)

    async def update_change(
        self,
        request: OntologyChangeRequest,
        *,
        expected_version: int,
        principal: Principal,
    ) -> OntologyChangeRequest:
        target = self._target(request.target_kind)
        proposed_payload = self._validated_payload(target, request.proposed_payload)
        async with self._governance_transaction(principal) as connection:
            row = await self._get_change_row(connection, request.change_id, lock=True)
            if row is None:
                raise LookupError("Ontology change was not found")
            current = self._change_request(row)
            self._validate_change_update(current, request, expected_version)
            await self._update_change_row(
                connection,
                request,
                expected_version=expected_version,
                proposed_payload=proposed_payload,
            )
            await self._insert_audit(
                connection,
                request,
                actor_subject=self._subject(principal),
                target_version=request.base_version,
                before_payload=current.proposed_payload,
                after_payload=proposed_payload,
            )
        return request

    async def publish_change(
        self,
        request: OntologyChangeRequest,
        *,
        expected_request_version: int,
        expected_target_version: int,
        principal: Principal,
    ) -> OntologyChangeRequest:
        target = self._target(request.target_kind)
        proposed_payload = self._validated_payload(target, request.proposed_payload)
        async with self._governance_transaction(principal) as connection:
            request_row = await self._get_change_row(
                connection, request.change_id, lock=True
            )
            if request_row is None:
                raise LookupError("Ontology change was not found")
            current_request = self._change_request(request_row)
            self._validate_change_update(
                current_request, request, expected_request_version
            )
            if request.base_version != expected_target_version:
                raise StaleChangeVersionError("ontology source base version is stale")

            target_row = await self._get_source_row(
                connection, target, request.target_id, lock=True
            )
            if target_row is None:
                raise LookupError("Ontology source was not found")
            if target_row["version"] != expected_target_version:
                raise StaleChangeVersionError("ontology source version is stale")

            before = self._source(request.target_kind, target, target_row).payload
            for column in target.identity_columns:
                if proposed_payload[column] != before[column]:
                    raise ValueError("proposed payload identity fields must not change")

            assignments = ", ".join(
                f"{column} = %s" for column in target.mutable_columns
            )
            parameters = [proposed_payload[column] for column in target.mutable_columns]
            parameters.extend((request.target_id, expected_target_version))
            updated = await connection.execute(
                f"""
                UPDATE ontology.{target.table}
                SET {assignments}, version = version + 1
                WHERE {target.id_column} = %s AND version = %s
                """,
                parameters,
            )
            if updated.rowcount != 1:
                raise StaleChangeVersionError("ontology source version is stale")

            await self._update_change_row(
                connection,
                request,
                expected_version=expected_request_version,
                proposed_payload=proposed_payload,
            )
            await self._insert_audit(
                connection,
                request,
                actor_subject=self._subject(principal),
                target_version=expected_target_version + 1,
                before_payload=before,
                after_payload=proposed_payload,
            )
        return request

    async def search_objects(
        self,
        query: str,
        *,
        object_types: set[ObjectType] | None = None,
        principal: Principal,
    ) -> list[BusinessObject]:
        requested = _SUPPORTED_OBJECT_TYPES if object_types is None else set(object_types)
        if not requested.issubset(_SUPPORTED_OBJECT_TYPES):
            raise ValueError("object_types must contain supported Ontology object types")
        async with self._principal_transaction(principal) as connection:
            cursor = await self._execute_dict(
                connection,
                """
                SELECT object_id, object_type, name, valid_from, valid_to
                FROM ontology.business_object
                WHERE object_type = ANY(%s)
                  AND name ILIKE '%%' || %s || '%%'
                ORDER BY object_type, object_id
                """,
                (sorted(requested), query.strip()),
            )
            return [self._business_object(row) for row in await cursor.fetchall()]

    async def get_object(self, object_id: str, *, principal: Principal) -> BusinessObject:
        async with self._principal_transaction(principal) as connection:
            cursor = await self._execute_dict(
                connection,
                """
                SELECT object_id, object_type, name, valid_from, valid_to
                FROM ontology.business_object
                WHERE object_id = %s
                """,
                (object_id,),
            )
            row = await cursor.fetchone()
        if row is None:
            raise LookupError("Ontology object was not found")
        return self._business_object(row)

    async def list_links(
        self,
        object_id: str,
        *,
        valid_on: date | None = None,
        principal: Principal,
    ) -> list[OntologyLink]:
        async with self._principal_transaction(principal) as connection:
            if valid_on is None:
                cursor = await self._execute_dict(
                    connection,
                    """
                    SELECT link_id, link_type, source_object_id, target_object_id, valid_from, valid_to
                    FROM ontology.object_link
                    WHERE source_object_id = %s OR target_object_id = %s
                    ORDER BY link_id
                    """,
                    (object_id, object_id),
                )
            else:
                cursor = await self._execute_dict(
                    connection,
                    """
                    SELECT link_id, link_type, source_object_id, target_object_id, valid_from, valid_to
                    FROM ontology.object_link
                    WHERE (source_object_id = %s OR target_object_id = %s)
                      AND valid_from <= %s
                      AND (valid_to IS NULL OR valid_to >= %s)
                    ORDER BY link_id
                    """,
                    (object_id, object_id, valid_on, valid_on),
                )
            return [OntologyLink.model_validate(row) for row in await cursor.fetchall()]

    async def list_events(
        self,
        object_id: str,
        *,
        start_date: date,
        end_date: date,
        principal: Principal,
    ) -> list[OntologyEvent]:
        if end_date < start_date:
            raise ValueError("end_date must not precede start_date")
        async with self._principal_transaction(principal) as connection:
            cursor = await self._execute_dict(
                connection,
                """
                SELECT event_id, event_type, campaign_id, occurred_at, planned_end_on, actual_end_on,
                       valid_from, valid_to
                FROM ontology.business_event
                WHERE campaign_id = %s
                  AND occurred_at::date BETWEEN %s AND %s
                ORDER BY occurred_at, event_id
                """,
                (object_id, start_date, end_date),
            )
            return [self._event(row) for row in await cursor.fetchall()]

    async def get_dimension_bindings(
        self,
        object_ids: set[str],
        *,
        principal: Principal,
    ) -> list[DimensionBinding]:
        if not object_ids:
            return []
        async with self._principal_transaction(principal) as connection:
            cursor = await self._execute_dict(
                connection,
                """
                SELECT binding_id, object_id, object_type, cube_member_id, cube_filter_value,
                       valid_from, valid_to
                FROM ontology.dimension_binding
                WHERE object_id = ANY(%s)
                ORDER BY binding_id
                """,
                (sorted(object_ids),),
            )
            return [DimensionBinding.model_validate(row) for row in await cursor.fetchall()]

    async def get_metric_reference(
        self,
        cube_member_id: str,
        *,
        principal: Principal,
    ) -> MetricReference:
        async with self._principal_transaction(principal) as connection:
            cursor = await self._execute_dict(
                connection,
                """
                SELECT metric_id, cube_member_id, display_name, owner, certification_status,
                       valid_from, valid_to
                FROM ontology.metric_reference
                WHERE cube_member_id = %s AND certification_status = 'certified'
                """,
                (cube_member_id.strip(),),
            )
            rows = await cursor.fetchall()
        if len(rows) != 1:
            raise LookupError("Certified metric reference was not found")
        try:
            return MetricReference.model_validate(rows[0])
        except ValidationError as exc:
            raise RuntimeError("Local Ontology metric reference is invalid") from exc

    async def execute_campaign_review(
        self,
        campaign_id: str,
        reason: str,
        idempotency_key: str,
        principal: Principal,
    ) -> str:
        if not campaign_id.startswith("campaign:"):
            raise DefinitiveOntologyActionError("campaign_id must identify a campaign")
        if not reason.strip() or not idempotency_key.strip():
            raise DefinitiveOntologyActionError(
                "campaign review reason and idempotency key are required"
            )
        if not principal.subject or not principal.subject.strip():
            raise DefinitiveOntologyActionError("campaign review requires a stable subject")

        try:
            return await self._execute_campaign_review(
                campaign_id=campaign_id,
                reason=reason,
                idempotency_key=idempotency_key,
                principal=principal,
            )
        except DefinitiveOntologyActionError:
            raise
        except InsufficientPrivilege:
            raise DefinitiveOntologyActionError("campaign review was rejected") from None
        except ProgrammingError:
            raise
        except OperationalError:
            raise UncertainOntologyActionError("campaign review outcome is uncertain") from None

    async def _execute_campaign_review(
        self,
        *,
        campaign_id: str,
        reason: str,
        idempotency_key: str,
        principal: Principal,
    ) -> str:
        normalized_reason = reason.strip()
        normalized_key = idempotency_key.strip()
        normalized_subject = principal.subject.strip() if principal.subject else ""
        async with self._principal_transaction(principal) as connection:
            existing = await self._execute_dict(
                connection,
                """
                SELECT operation_id, campaign_id, reason, subject
                FROM ontology.campaign_review
                WHERE idempotency_key = %s
                """,
                (normalized_key,),
            )
            row = await existing.fetchone()
            if row is not None:
                if (
                    row["campaign_id"] != campaign_id
                    or row["reason"] != normalized_reason
                    or row["subject"] != normalized_subject
                ):
                    raise DefinitiveOntologyActionError("campaign review idempotency key conflicts")
                return row["operation_id"]

            visible_campaign = await self._execute_dict(
                connection,
                """
                SELECT 1 FROM ontology.business_object
                WHERE object_id = %s AND object_type = 'campaign'
                """,
                (campaign_id,),
            )
            if await visible_campaign.fetchone() is None:
                raise DefinitiveOntologyActionError("campaign was not found or is not visible")

            operation_id = f"local-review:{uuid4()}"
            inserted = await self._execute_dict(
                connection,
                """
                INSERT INTO ontology.campaign_review
                    (tenant_id, idempotency_key, campaign_id, subject, reason, operation_id, status)
                VALUES (current_setting('ontology.tenant_id'), %s, %s,
                        current_setting('ontology.subject'), %s, %s, 'succeeded')
                ON CONFLICT (tenant_id, idempotency_key) DO NOTHING
                RETURNING operation_id
                """,
                (normalized_key, campaign_id, normalized_reason, operation_id),
            )
            created = await inserted.fetchone()
            if created is not None:
                return created["operation_id"]

            duplicate = await self._execute_dict(
                connection,
                """
                SELECT operation_id, campaign_id, reason, subject
                FROM ontology.campaign_review
                WHERE idempotency_key = %s
                """,
                (normalized_key,),
            )
            duplicate_row = await duplicate.fetchone()
            if duplicate_row is None:
                raise DefinitiveOntologyActionError(
                    "campaign review idempotency key is not accessible"
                )
            if (
                duplicate_row["campaign_id"] != campaign_id
                or duplicate_row["reason"] != normalized_reason
                or duplicate_row["subject"] != normalized_subject
            ):
                raise DefinitiveOntologyActionError("campaign review idempotency key conflicts")
            return duplicate_row["operation_id"]

    async def get_campaign_review_result(
        self,
        idempotency_key: str,
        principal: Principal,
    ) -> CampaignReviewResult:
        async with self._principal_transaction(principal) as connection:
            cursor = await self._execute_dict(
                connection,
                """
                SELECT status, operation_id
                FROM ontology.campaign_review
                WHERE idempotency_key = %s
                """,
                (idempotency_key.strip(),),
            )
            row = await cursor.fetchone()
        if row is None:
            return CampaignReviewResult(status="not_found", external_action_id=None)
        if row["status"] == "succeeded":
            return CampaignReviewResult(status="succeeded", external_action_id=row["operation_id"])
        return CampaignReviewResult(status="failed", external_action_id=None)

    @staticmethod
    def _target(target_kind: str) -> TargetTable:
        try:
            return _TARGETS[target_kind]
        except KeyError:
            raise ValueError("unsupported Ontology target kind") from None

    @classmethod
    async def _get_source_row(
        cls,
        connection: AsyncConnection,
        target: TargetTable,
        target_id: str,
        *,
        lock: bool = False,
    ) -> dict | None:
        lock_clause = " FOR UPDATE" if lock else ""
        cursor = await cls._execute_dict(
            connection,
            f"""
            SELECT {", ".join(target.columns)}, version
            FROM ontology.{target.table}
            WHERE {target.id_column} = %s{lock_clause}
            """,
            (target_id,),
        )
        return await cursor.fetchone()

    @classmethod
    async def _get_change_row(
        cls,
        connection: AsyncConnection,
        change_id: str,
        *,
        lock: bool = False,
    ) -> dict | None:
        lock_clause = " FOR UPDATE" if lock else ""
        cursor = await cls._execute_dict(
            connection,
            f"""
            SELECT tenant_id, change_id, target_kind, target_id, base_version,
                   proposed_payload, reason, source_run_id, source_evidence_id,
                   status, created_by_subject, reviewed_by_subject, review_reason,
                   created_at, updated_at, submitted_at, reviewed_at, version
            FROM ontology.change_request
            WHERE change_id = %s{lock_clause}
            """,
            (change_id,),
        )
        return await cursor.fetchone()

    @classmethod
    async def _get_manifest_change_row(
        cls,
        connection: AsyncConnection,
        change_id: str,
        *,
        lock: bool = False,
    ) -> dict | None:
        lock_clause = " FOR UPDATE" if lock else ""
        cursor = await cls._execute_dict(
            connection,
            f"""
            SELECT tenant_id, change_id, base_version, document, content_hash,
                   reason, status, created_by_subject, reviewed_by_subject,
                   review_reason, created_at, updated_at, submitted_at,
                   reviewed_at, version
            FROM ontology.manifest_change_request
            WHERE change_id = %s{lock_clause}
            """,
            (change_id,),
        )
        return await cursor.fetchone()

    @staticmethod
    def _source(
        kind: OntologyTargetKind,
        target: TargetTable,
        row: dict,
    ) -> OntologySource:
        try:
            value = target.adapter.validate_python(
                {column: row[column] for column in target.columns}
            )
        except ValidationError as exc:
            raise RuntimeError("Local Ontology source is invalid") from exc
        return OntologySource(
            kind=kind,
            target_id=row[target.id_column],
            version=row["version"],
            payload=target.adapter.dump_python(value),
        )

    @staticmethod
    def _validated_payload(target: TargetTable, payload: dict) -> dict:
        try:
            value = target.adapter.validate_python(payload)
        except ValidationError as exc:
            raise ValueError("Ontology change payload is invalid") from exc
        return target.adapter.dump_python(value, mode="json")

    @staticmethod
    def _change_request(row: dict) -> OntologyChangeRequest:
        try:
            return OntologyChangeRequest.model_validate(row)
        except ValidationError as exc:
            raise RuntimeError("Local Ontology change request is invalid") from exc

    @staticmethod
    def _manifest_change_request(row: dict) -> ManifestChangeRequest:
        try:
            return ManifestChangeRequest.model_validate(row)
        except ValidationError as exc:
            raise RuntimeError("Semantic manifest change request is invalid") from exc

    @staticmethod
    def _manifest_change_parameters(request: ManifestChangeRequest) -> tuple:
        return (
            request.change_id,
            request.base_version,
            Jsonb(semantic_manifest_document(request.document)),
            request.content_hash,
            request.reason,
            request.status,
            request.created_by_subject,
            request.reviewed_by_subject,
            request.review_reason,
            request.created_at,
            request.updated_at,
            request.submitted_at,
            request.reviewed_at,
            request.version,
        )

    @staticmethod
    def _validate_manifest_change_update(
        current: ManifestChangeRequest,
        requested: ManifestChangeRequest,
        expected_version: int,
    ) -> None:
        if current.version != expected_version or requested.version != expected_version + 1:
            raise StaleChangeVersionError("manifest change version is stale")
        immutable_fields = (
            "tenant_id",
            "change_id",
            "base_version",
            "document",
            "content_hash",
            "reason",
            "created_by_subject",
            "created_at",
        )
        if any(
            getattr(current, field) != getattr(requested, field)
            for field in immutable_fields
        ):
            raise ValueError("manifest change identity fields must not change")

    @staticmethod
    async def _update_manifest_change_row(
        connection: AsyncConnection,
        request: ManifestChangeRequest,
        *,
        expected_version: int,
    ) -> None:
        updated = await connection.execute(
            """
            UPDATE ontology.manifest_change_request
            SET status = %s,
                reviewed_by_subject = %s,
                review_reason = %s,
                updated_at = %s,
                submitted_at = %s,
                reviewed_at = %s,
                version = %s
            WHERE change_id = %s AND version = %s
            """,
            (
                request.status,
                request.reviewed_by_subject,
                request.review_reason,
                request.updated_at,
                request.submitted_at,
                request.reviewed_at,
                request.version,
                request.change_id,
                expected_version,
            ),
        )
        if updated.rowcount != 1:
            raise StaleChangeVersionError("manifest change version is stale")

    @staticmethod
    def _validate_change_update(
        current: OntologyChangeRequest,
        requested: OntologyChangeRequest,
        expected_version: int,
    ) -> None:
        if current.version != expected_version or requested.version != expected_version + 1:
            raise StaleChangeVersionError("change version is stale")
        immutable_fields = (
            "tenant_id",
            "change_id",
            "target_kind",
            "target_id",
            "base_version",
            "created_by_subject",
            "created_at",
        )
        if any(
            getattr(current, field) != getattr(requested, field)
            for field in immutable_fields
        ):
            raise ValueError("ontology change identity fields must not change")

    @classmethod
    async def _update_change_row(
        cls,
        connection: AsyncConnection,
        request: OntologyChangeRequest,
        *,
        expected_version: int,
        proposed_payload: dict,
    ) -> None:
        updated = await connection.execute(
            """
            UPDATE ontology.change_request
            SET proposed_payload = %s,
                reason = %s,
                source_run_id = %s,
                source_evidence_id = %s,
                status = %s,
                reviewed_by_subject = %s,
                review_reason = %s,
                updated_at = %s,
                submitted_at = %s,
                reviewed_at = %s,
                version = %s
            WHERE change_id = %s AND version = %s
            """,
            (
                Jsonb(proposed_payload),
                request.reason,
                request.source_run_id,
                request.source_evidence_id,
                request.status,
                request.reviewed_by_subject,
                request.review_reason,
                request.updated_at,
                request.submitted_at,
                request.reviewed_at,
                request.version,
                request.change_id,
                expected_version,
            ),
        )
        if updated.rowcount != 1:
            raise StaleChangeVersionError("change version is stale")

    @classmethod
    async def _insert_audit(
        cls,
        connection: AsyncConnection,
        request: OntologyChangeRequest,
        *,
        actor_subject: str,
        target_version: int,
        before_payload: dict | None,
        after_payload: dict,
    ) -> None:
        target = cls._target(request.target_kind)
        before = (
            None
            if before_payload is None
            else cls._validated_payload(target, before_payload)
        )
        after = cls._validated_payload(target, after_payload)
        await connection.execute(
            """
            INSERT INTO ontology.change_audit (
                tenant_id, change_id, request_version, target_kind, target_id,
                transition, actor_subject, target_version, before_payload,
                after_payload, occurred_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                request.tenant_id,
                request.change_id,
                request.version,
                request.target_kind,
                request.target_id,
                request.status,
                actor_subject,
                target_version,
                None if before is None else Jsonb(before),
                Jsonb(after),
                request.updated_at,
            ),
        )

    @staticmethod
    def _subject(principal: Principal) -> str:
        subject = (principal.subject or "").strip()
        if not subject:
            raise ValueError("Local Ontology changes require a stable subject")
        return subject

    @asynccontextmanager
    async def _governance_transaction(
        self, principal: Principal
    ) -> AsyncIterator[AsyncConnection]:
        try:
            async with self._principal_transaction(principal) as connection:
                yield connection
        except NoDataFound:
            raise LookupError("Ontology change references an unavailable source") from None
        except InsufficientPrivilege:
            raise LookupError("Ontology change references an unavailable source") from None
        except UniqueViolation:
            raise StaleChangeVersionError("ontology change conflicts with current data") from None
        except (CheckViolation, ForeignKeyViolation, NotNullViolation):
            raise ValueError("Ontology change violates published constraints") from None

    @asynccontextmanager
    async def _principal_transaction(self, principal: Principal) -> AsyncIterator[AsyncConnection]:
        tenant = (principal.tenant or "").strip()
        if not tenant:
            raise ValueError("Local Ontology requires a tenant")
        values = {
            "ontology.tenant_id": tenant,
            "ontology.subject": (principal.subject or "").strip(),
            "ontology.role": principal.role.strip(),
            "ontology.region": (principal.region or "").strip(),
            "ontology.scopes": ",".join(sorted(principal.scopes)),
        }
        async with self._pool.connection() as connection:
            async with connection.transaction():
                for setting, value in values.items():
                    await connection.execute("SELECT set_config(%s, %s, true)", (setting, value))
                yield connection

    @staticmethod
    async def _execute_dict(
        connection: AsyncConnection,
        statement: str,
        parameters: tuple | list | None = None,
    ):
        cursor = connection.cursor(row_factory=dict_row)
        await cursor.execute(statement, parameters)
        return cursor

    @staticmethod
    def _business_object(row: dict) -> BusinessObject:
        try:
            return _OBJECT_ADAPTER.validate_python(row)
        except ValidationError as exc:
            raise RuntimeError("Local Ontology business object is invalid") from exc

    @staticmethod
    def _event(row: dict) -> OntologyEvent:
        try:
            return _EVENT_ADAPTER.validate_python(row)
        except ValidationError as exc:
            raise RuntimeError("Local Ontology business event is invalid") from exc
