from __future__ import annotations

from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date
from typing import AsyncIterator
from uuid import uuid4

from psycopg import AsyncConnection, OperationalError, ProgrammingError
from psycopg.errors import InsufficientPrivilege
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from pydantic import TypeAdapter, ValidationError

from app.auth import Principal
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


_OBJECT_ADAPTER = TypeAdapter(BusinessObject)
_EVENT_ADAPTER = TypeAdapter(OntologyEvent)
_SUPPORTED_OBJECT_TYPES = {"region", "product_category", "campaign"}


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

    async def probe(self) -> None:
        async with self._pool.connection() as connection:
            async with connection.transaction():
                version_row = await connection.execute(
                    "SELECT version FROM ontology.schema_version ORDER BY version DESC LIMIT 1"
                )
                version = await version_row.fetchone()
                if version is None or version[0] != 2:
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
