from __future__ import annotations

import os
import asyncio
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
import pytest_asyncio
from psycopg import OperationalError
from psycopg.errors import (
    CheckViolation,
    ForeignKeyViolation,
    InsufficientPrivilege,
    UndefinedTable,
)
from psycopg_pool import AsyncConnectionPool

from app.auth import Principal
from app.infrastructure import postgres_ontology_gateway as postgres_gateway_module
from app.infrastructure.postgres_ontology_gateway import PostgresOntologyGateway
from app.ontology.change_contracts import (
    CreateOntologyChange,
    OntologyChangeRequest,
    OntologySource,
)
from app.ontology.change_service import OntologyChangeService, StaleChangeVersionError
from app.ontology.contracts import RegionObject
from app.ontology.gateway import DefinitiveOntologyActionError, UncertainOntologyActionError


pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        os.getenv("RUN_LOCAL_ONTOLOGY_EVALS") != "1",
        reason="set RUN_LOCAL_ONTOLOGY_EVALS=1 to run real PostgreSQL ontology checks",
    ),
]


ROOT = Path(__file__).resolve().parents[1]
ADMIN_DSN = os.getenv(
    "LOCAL_ONTOLOGY_ADMIN_DSN", "postgresql://analytics:analytics@localhost:5432/analytics"
)
APP_DSN = os.getenv(
    "LOCAL_ONTOLOGY_DATABASE_URL", "postgresql://ontology_app:ontology_app@localhost:5432/analytics"
)


def assert_check_violation(
    connection,
    statement: str,
    *,
    match: str,
    parameters: tuple[object, ...] = (),
) -> None:
    connection.execute("SAVEPOINT expected_check_violation")
    try:
        with pytest.raises(CheckViolation, match=match):
            connection.execute(statement, parameters)
    finally:
        connection.execute("ROLLBACK TO SAVEPOINT expected_check_violation")
        connection.execute("RELEASE SAVEPOINT expected_check_violation")


@pytest.fixture(scope="module", autouse=True)
def apply_local_ontology_schema() -> None:
    with psycopg.connect(ADMIN_DSN, autocommit=True) as connection:
        connection.execute((ROOT / "data" / "local_ontology.sql").read_text(encoding="utf-8"))


@pytest_asyncio.fixture
async def app_pool() -> AsyncConnectionPool:
    pool = AsyncConnectionPool(APP_DSN, min_size=1, max_size=2, open=False)
    await pool.open()
    try:
        yield pool
    finally:
        await pool.close()


@pytest_asyncio.fixture
async def gateway(app_pool: AsyncConnectionPool) -> PostgresOntologyGateway:
    return PostgresOntologyGateway(app_pool)


@pytest.fixture
def admin() -> Principal:
    return Principal(role="admin", region=None, subject="alice", tenant="tenant-a")


@pytest.fixture
def south_manager() -> Principal:
    return Principal(
        role="regional_manager",
        region="华南",
        subject="south-manager",
        tenant="tenant-a",
    )


@pytest.fixture
def editor() -> Principal:
    return Principal(
        role="admin",
        region=None,
        subject="ontology-editor",
        tenant="tenant-a",
        scopes=frozenset({"ontology:edit", "ontology:read"}),
    )


@pytest.fixture
def reviewer() -> Principal:
    return Principal(
        role="admin",
        region=None,
        subject="ontology-reviewer",
        tenant="tenant-a",
        scopes=frozenset({"ontology:approve", "ontology:read"}),
    )


@pytest.fixture
def south_reviewer() -> Principal:
    return Principal(
        role="regional_manager",
        region="华南",
        subject="south-reviewer",
        tenant="tenant-a",
        scopes=frozenset({"ontology:approve", "ontology:read"}),
    )


@pytest.fixture
def governed_region() -> str:
    object_id = f"region:governed-{uuid4().hex}"
    with psycopg.connect(ADMIN_DSN, autocommit=True) as connection:
        connection.execute(
            """
            INSERT INTO ontology.business_object
                (tenant_id, object_id, object_type, name, valid_from, valid_to)
            VALUES
                ('tenant-a', %s, 'region', '待治理区域', DATE '2020-01-01', NULL),
                ('tenant-b', %s, 'region', '租户B同名区域', DATE '2020-01-01', NULL)
            """,
            (object_id, object_id),
        )
        connection.execute(
            """
            INSERT INTO ontology.object_grant (tenant_id, object_id, region)
            VALUES ('tenant-a', %s, '华南')
            """,
            (object_id,),
        )
    try:
        yield object_id
    finally:
        with psycopg.connect(ADMIN_DSN, autocommit=True) as connection:
            if connection.execute(
                "SELECT to_regclass('ontology.change_request')"
            ).fetchone()[0] is not None:
                connection.execute(
                    """
                    DELETE FROM ontology.change_audit
                    WHERE change_id IN (
                        SELECT change_id FROM ontology.change_request WHERE target_id = %s
                    )
                    """,
                    (object_id,),
                )
                connection.execute(
                    "DELETE FROM ontology.change_request WHERE target_id = %s",
                    (object_id,),
                )
            connection.execute(
                "DELETE FROM ontology.object_grant WHERE object_id = %s",
                (object_id,),
            )
            connection.execute(
                "DELETE FROM ontology.business_object WHERE object_id = %s",
                (object_id,),
            )


async def cube_member_exists(member: str) -> bool:
    return member in {"sales.region", "sales.product_category", "sales.net_revenue"}


def region_name_change(source: OntologySource, *, name: str = "华南大区") -> CreateOntologyChange:
    return CreateOntologyChange(
        target_kind="object",
        target_id=source.target_id,
        base_version=source.version,
        proposed_payload=source.payload | {"name": name},
        reason="统一业务区域名称",
    )


@pytest_asyncio.fixture
async def pending_east_change(
    gateway: PostgresOntologyGateway,
    editor: Principal,
):
    service = OntologyChangeService(gateway, member_exists=cube_member_exists)
    source = await gateway.get_source("object", "region:cn-east", principal=editor)
    draft = await service.create_draft(
        region_name_change(source, name="华东大区"), principal=editor
    )
    pending = await service.submit(draft.change_id, expected_version=1, principal=editor)
    try:
        yield service, source, pending
    finally:
        with psycopg.connect(ADMIN_DSN, autocommit=True) as connection:
            connection.execute(
                """
                DELETE FROM ontology.change_audit
                WHERE tenant_id = 'tenant-a' AND change_id = %s
                """,
                (pending.change_id,),
            )
            connection.execute(
                """
                DELETE FROM ontology.change_request
                WHERE tenant_id = 'tenant-a' AND change_id = %s
                """,
                (pending.change_id,),
            )


@pytest.fixture
def alternate_campaign() -> str:
    campaign_id = f"campaign:fall-2026-{uuid4().hex}"
    with psycopg.connect(ADMIN_DSN, autocommit=True) as connection:
        connection.execute(
            """
            INSERT INTO ontology.business_object
                (tenant_id, object_id, object_type, name, valid_from, valid_to)
            VALUES ('tenant-a', %s, 'campaign', '秋季促销', DATE '2026-09-01', DATE '2026-09-30')
            ON CONFLICT (tenant_id, object_id) DO NOTHING
            """,
            (campaign_id,),
        )
    try:
        yield campaign_id
    finally:
        with psycopg.connect(ADMIN_DSN, autocommit=True) as connection:
            connection.execute(
                "DELETE FROM ontology.business_object WHERE tenant_id = 'tenant-a' AND object_id = %s",
                (campaign_id,),
            )


@pytest.fixture
def campaign_review_key() -> str:
    key = f"task-1-review-idempotency-{uuid4()}"
    try:
        yield key
    finally:
        with psycopg.connect(ADMIN_DSN, autocommit=True) as connection:
            connection.execute(
                """
                DELETE FROM ontology.campaign_review
                WHERE tenant_id = 'tenant-a' AND idempotency_key = %s
                """,
                (key,),
            )


async def test_gateway_reads_seeded_objects_relationships_events_bindings_and_metric(
    gateway: PostgresOntologyGateway, admin: Principal
) -> None:
    """Breaks if SQL mapping, temporal filters, or contract conversion regresses."""
    await gateway.probe()
    objects = await gateway.search_objects("夏季", object_types={"campaign"}, principal=admin)

    assert [(item.object_id, item.name) for item in objects] == [
        ("campaign:summer-2026", "夏季促销")
    ]
    campaign = await gateway.get_object("campaign:summer-2026", principal=admin)
    assert campaign.object_type == "campaign"
    assert campaign.name == "夏季促销"

    links = await gateway.list_links(
        "campaign:summer-2026", valid_on=date(2026, 7, 20), principal=admin
    )
    assert {(item.link_type, item.target_object_id) for item in links} == {
        ("campaign_active_in_region", "region:cn-south"),
        ("campaign_targets_product_category", "product_category:apparel"),
    }
    assert (
        await gateway.list_links("campaign:summer-2026", valid_on=date(2027, 1, 1), principal=admin)
        == []
    )

    events = await gateway.list_events(
        "campaign:summer-2026",
        start_date=date(2026, 7, 1),
        end_date=date(2026, 7, 31),
        principal=admin,
    )
    assert [(item.event_id, item.actual_end_on) for item in events] == [
        ("event:summer-2026-ended-early", date(2026, 7, 20))
    ]
    bindings = await gateway.get_dimension_bindings(
        {"region:cn-south", "product_category:apparel"}, principal=admin
    )
    assert {(item.object_id, item.cube_member_id, item.cube_filter_value) for item in bindings} == {
        ("region:cn-south", "sales.region", "华南"),
        ("product_category:apparel", "sales.product_category", "服饰"),
    }
    metric = await gateway.get_metric_reference("sales.net_revenue", principal=admin)
    assert (metric.display_name, metric.certification_status) == ("销售额", "certified")
    await gateway.probe()


async def test_database_rejects_semantically_invalid_ontology_rows() -> None:
    """Breaks if PostgreSQL accepts wrong link types or cross-object dates."""
    suffix = uuid4().hex
    with psycopg.connect(ADMIN_DSN) as connection:
        assert_check_violation(
            connection,
            """
            INSERT INTO ontology.object_link
                (tenant_id, link_id, link_type, source_object_id,
                 target_object_id, valid_from, valid_to)
            VALUES ('tenant-a', %s, 'campaign_active_in_region',
                    'region:cn-south', 'campaign:summer-2026',
                    DATE '2026-07-01', DATE '2026-07-31')
            """,
            match="object_link endpoints",
            parameters=(f"link:invalid-direction-{suffix}",),
        )
        assert_check_violation(
            connection,
            """
            INSERT INTO ontology.object_link
                (tenant_id, link_id, link_type, source_object_id,
                 target_object_id, valid_from, valid_to)
            VALUES ('tenant-a', %s, 'campaign_active_in_region',
                    'campaign:summer-2026', 'region:cn-south',
                    DATE '2027-01-01', DATE '2027-01-31')
            """,
            match="object_link validity",
            parameters=(f"link:invalid-validity-{suffix}",),
        )
        event_insert = """
            INSERT INTO ontology.business_event
                (tenant_id, event_id, event_type, campaign_id, occurred_at,
                 planned_end_on, actual_end_on, valid_from, valid_to)
            VALUES ('tenant-a', %s, 'campaign_ended_early', %s,
                    TIMESTAMPTZ '2026-07-20 00:00:00+00',
                    DATE '2026-07-31', %s, %s, DATE '2026-07-31')
        """
        assert_check_violation(
            connection,
            event_insert,
            match="business_event target",
            parameters=(
                f"event:invalid-target-{suffix}",
                "region:cn-south",
                date(2026, 7, 20),
                date(2026, 7, 1),
            ),
        )
        assert_check_violation(
            connection,
            event_insert,
            match="business_event occurrence",
            parameters=(
                f"event:invalid-actual-date-{suffix}",
                "campaign:summer-2026",
                date(2026, 7, 19),
                date(2026, 7, 1),
            ),
        )
        assert_check_violation(
            connection,
            event_insert,
            match="business_event occurrence",
            parameters=(
                f"event:invalid-event-validity-{suffix}",
                "campaign:summer-2026",
                date(2026, 7, 20),
                date(2026, 7, 21),
            ),
        )
        assert_check_violation(
            connection,
            """
            INSERT INTO ontology.dimension_binding
                (tenant_id, binding_id, object_id, object_type, cube_member_id,
                 cube_filter_value, valid_from, valid_to)
            VALUES ('tenant-a', %s, 'product_category:apparel', 'region',
                    'sales.region', '华南', DATE '2026-07-01', DATE '2026-07-31')
            """,
            match="dimension_binding object type",
            parameters=(f"binding:invalid-target-{suffix}",),
        )
        assert_check_violation(
            connection,
            """
            UPDATE ontology.business_object
            SET valid_to = DATE '2026-07-15'
            WHERE tenant_id = 'tenant-a'
              AND object_id = 'campaign:summer-2026'
            """,
            match="business_object update",
        )
        connection.rollback()


async def test_database_keeps_review_targets_typed_as_campaigns() -> None:
    suffix = uuid4().hex
    campaign_id = f"campaign:review-only-integrity-{suffix}"
    review_key = f"review-only-integrity-{suffix}"
    operation_id = f"operation:review-only-integrity-{suffix}"
    with psycopg.connect(ADMIN_DSN, autocommit=True) as connection:
        connection.execute(
            "DELETE FROM ontology.campaign_review WHERE tenant_id = 'tenant-a' "
            "AND idempotency_key = %s",
            (review_key,),
        )
        connection.execute(
            "DELETE FROM ontology.business_object WHERE tenant_id = 'tenant-a' AND object_id = %s",
            (campaign_id,),
        )
        connection.execute(
            """
            INSERT INTO ontology.business_object
                (tenant_id, object_id, object_type, name, valid_from, valid_to)
            VALUES ('tenant-a', %s, 'campaign', '复核目标',
                    DATE '2026-07-01', DATE '2026-07-31')
            """,
            (campaign_id,),
        )
        connection.execute(
            """
            INSERT INTO ontology.campaign_review
                (tenant_id, idempotency_key, campaign_id, subject, reason,
                 operation_id, status)
            VALUES ('tenant-a', %s, %s, 'integrity-test', '验证对象类型',
                    %s, 'succeeded')
            """,
            (review_key, campaign_id, operation_id),
        )
        connection.execute("BEGIN")
        try:
            with pytest.raises(CheckViolation, match="business_object update"):
                connection.execute(
                    """
                    UPDATE ontology.business_object
                    SET object_type = 'region'
                    WHERE tenant_id = 'tenant-a' AND object_id = %s
                    """,
                    (campaign_id,),
                )
        finally:
            connection.execute("ROLLBACK")
            connection.execute(
                "DELETE FROM ontology.campaign_review WHERE tenant_id = 'tenant-a' "
                "AND idempotency_key = %s",
                (review_key,),
            )
            connection.execute(
                "DELETE FROM ontology.business_object WHERE tenant_id = 'tenant-a' "
                "AND object_id = %s",
                (campaign_id,),
            )


async def test_gateway_enforces_tenant_and_regional_object_visibility(
    gateway: PostgresOntologyGateway, admin: Principal, south_manager: Principal
) -> None:
    """Breaks if transaction context or RLS object-grant filtering is bypassed."""
    admin_objects = await gateway.search_objects("", principal=admin)
    manager_objects = await gateway.search_objects("", principal=south_manager)
    other_tenant = Principal(role="admin", region=None, subject="bob", tenant="tenant-b")
    other_objects = await gateway.search_objects("", principal=other_tenant)

    assert {item.object_id for item in admin_objects} == {
        "campaign:summer-2026",
        "product_category:apparel",
        "region:cn-east",
        "region:cn-south",
    }
    assert {item.object_id for item in manager_objects} == {
        "campaign:summer-2026",
        "region:cn-south",
    }
    assert [(item.object_id, item.name) for item in other_objects] == [
        ("region:tenant-b-north", "租户B华北")
    ]


async def test_regional_manager_inherits_visibility_for_links_events_and_bindings(
    gateway: PostgresOntologyGateway, south_manager: Principal
) -> None:
    """Breaks if related ontology rows bypass the granted-object RLS policy."""
    links = await gateway.list_links(
        "campaign:summer-2026", valid_on=date(2026, 7, 20), principal=south_manager
    )
    events = await gateway.list_events(
        "campaign:summer-2026",
        start_date=date(2026, 7, 1),
        end_date=date(2026, 7, 31),
        principal=south_manager,
    )
    bindings = await gateway.get_dimension_bindings(
        {"region:cn-south", "product_category:apparel"}, principal=south_manager
    )

    assert [(link.link_type, link.target_object_id) for link in links] == [
        ("campaign_active_in_region", "region:cn-south")
    ]
    assert [event.event_id for event in events] == ["event:summer-2026-ended-early"]
    assert [binding.object_id for binding in bindings] == ["region:cn-south"]
    assert await gateway.list_links("region:cn-east", principal=south_manager) == []
    assert (
        await gateway.get_dimension_bindings({"product_category:apparel"}, principal=south_manager)
        == []
    )
    with pytest.raises(LookupError):
        await gateway.get_object("region:cn-east", principal=south_manager)


async def test_change_source_catalog_is_typed_tenant_isolated_and_inherits_regional_rls(
    gateway: PostgresOntologyGateway,
    governed_region: str,
    editor: Principal,
    south_manager: Principal,
) -> None:
    """Breaks if catalog reads bypass the typed target map, tenant RLS, or object grants."""
    editor_sources = await gateway.list_sources("object", principal=editor)
    editor_source = await gateway.get_source("object", governed_region, principal=editor)
    manager_source = await gateway.get_source("object", governed_region, principal=south_manager)
    tenant_b_source = await gateway.get_source(
        "object",
        governed_region,
        principal=Principal(
            role="admin",
            region=None,
            subject="tenant-b-editor",
            tenant="tenant-b",
            scopes=frozenset({"ontology:read"}),
        ),
    )

    assert governed_region in {source.target_id for source in editor_sources}
    assert (editor_source.kind, editor_source.version, editor_source.payload["name"]) == (
        "object",
        1,
        "待治理区域",
    )
    assert manager_source == editor_source
    assert tenant_b_source.payload["name"] == "租户B同名区域"
    with pytest.raises(LookupError):
        await gateway.get_source("object", "region:cn-east", principal=south_manager)
    with pytest.raises(ValueError, match="unsupported Ontology target kind"):
        await gateway.get_source("business_object; DROP SCHEMA ontology", governed_region, principal=editor)


async def test_pending_change_is_not_visible_until_atomic_approval(
    gateway: PostgresOntologyGateway,
    governed_region: str,
    editor: Principal,
    reviewer: Principal,
) -> None:
    """Breaks if a draft leaks into published reads or approval is not one atomic publish."""
    service = OntologyChangeService(gateway, member_exists=cube_member_exists)
    before = await gateway.get_source("object", governed_region, principal=editor)
    draft = await service.create_draft(region_name_change(before), principal=editor)
    pending = await service.submit(draft.change_id, expected_version=1, principal=editor)

    unchanged = await gateway.get_object(governed_region, principal=editor)
    assert unchanged.name == "待治理区域"
    assert (await service.get(pending.change_id, principal=editor)).status == "pending_review"

    approved = await service.approve(
        pending.change_id,
        expected_request_version=2,
        expected_target_version=before.version,
        principal=reviewer,
    )
    changed = await gateway.get_source("object", governed_region, principal=editor)

    assert (changed.payload["name"], changed.version) == ("华南大区", 2)
    assert (approved.status, approved.version) == ("approved", 3)


async def test_approval_rejects_stale_target_version_without_partial_write(
    gateway: PostgresOntologyGateway,
    governed_region: str,
    editor: Principal,
    reviewer: Principal,
) -> None:
    """Breaks if target/request version locks permit a partial stale publish."""
    service = OntologyChangeService(gateway, member_exists=cube_member_exists)
    before = await gateway.get_source("object", governed_region, principal=editor)
    draft = await service.create_draft(region_name_change(before), principal=editor)
    pending = await service.submit(draft.change_id, expected_version=1, principal=editor)
    with psycopg.connect(ADMIN_DSN, autocommit=True) as connection:
        connection.execute(
            """
            UPDATE ontology.business_object
            SET version = version + 1
            WHERE tenant_id = 'tenant-a' AND object_id = %s
            """,
            (governed_region,),
        )

    with pytest.raises(StaleChangeVersionError):
        await service.approve(
            pending.change_id,
            expected_request_version=2,
            expected_target_version=before.version,
            principal=reviewer,
        )

    unchanged = await gateway.get_source("object", governed_region, principal=editor)
    stored_request = await service.get(pending.change_id, principal=editor)
    assert (unchanged.payload["name"], unchanged.version) == ("待治理区域", 2)
    assert (stored_request.status, stored_request.version) == ("pending_review", 2)


async def test_change_requests_are_tenant_and_subject_isolated_until_review(
    gateway: PostgresOntologyGateway,
    governed_region: str,
    editor: Principal,
    reviewer: Principal,
) -> None:
    """Breaks if draft RLS leaks to another subject or pending review ignores approve scope."""
    service = OntologyChangeService(gateway, member_exists=cube_member_exists)
    source = await gateway.get_source("object", governed_region, principal=editor)
    draft = await service.create_draft(region_name_change(source), principal=editor)
    unrelated_editor = Principal(
        role="admin",
        region=None,
        subject="unrelated-editor",
        tenant="tenant-a",
        scopes=frozenset({"ontology:edit", "ontology:read"}),
    )
    tenant_b_reviewer = Principal(
        role="admin",
        region=None,
        subject="tenant-b-reviewer",
        tenant="tenant-b",
        scopes=frozenset({"ontology:approve", "ontology:read"}),
    )

    with pytest.raises(LookupError):
        await gateway.get_change(draft.change_id, principal=unrelated_editor)
    with pytest.raises(LookupError):
        await gateway.get_change(draft.change_id, principal=reviewer)
    with pytest.raises(LookupError):
        await gateway.get_change(draft.change_id, principal=tenant_b_reviewer)

    pending = await service.submit(draft.change_id, expected_version=1, principal=editor)
    reviewed = await gateway.get_change(pending.change_id, principal=reviewer)
    assert (reviewed.status, reviewed.tenant_id) == ("pending_review", "tenant-a")


async def test_south_reviewer_cannot_read_pending_east_change(
    gateway: PostgresOntologyGateway,
    pending_east_change,
    south_reviewer: Principal,
) -> None:
    """Breaks if request SELECT policy checks reviewer scope but not target visibility."""
    _, _, pending = pending_east_change

    with pytest.raises(LookupError, match="Ontology change was not found"):
        await gateway.get_change(pending.change_id, principal=south_reviewer)


async def test_south_reviewer_cannot_reject_east_change_by_direct_update(
    gateway: PostgresOntologyGateway,
    pending_east_change,
    south_reviewer: Principal,
) -> None:
    """Breaks if request UPDATE policy permits transitions on a hidden target."""
    _, _, pending = pending_east_change
    rejected = pending.model_copy(
        update={
            "status": "rejected",
            "reviewed_by_subject": south_reviewer.subject,
            "review_reason": "不在区域权限内",
            "reviewed_at": pending.updated_at,
            "version": pending.version + 1,
        }
    )

    with pytest.raises(LookupError, match="Ontology change was not found"):
        await gateway.update_change(
            rejected,
            expected_version=pending.version,
            principal=south_reviewer,
        )


async def test_south_reviewer_cannot_approve_pending_east_change(
    pending_east_change,
    south_reviewer: Principal,
) -> None:
    """Breaks if approval can reach a target outside the reviewer's source visibility."""
    service, source, pending = pending_east_change

    with pytest.raises(LookupError):
        await service.approve(
            pending.change_id,
            expected_request_version=pending.version,
            expected_target_version=source.version,
            principal=south_reviewer,
        )


async def test_south_reviewer_cannot_read_audit_for_east_change(
    gateway: PostgresOntologyGateway,
    pending_east_change,
    south_reviewer: Principal,
) -> None:
    """Breaks if audit SELECT inherits request status but not target visibility."""
    _, _, pending = pending_east_change

    async with gateway._principal_transaction(south_reviewer) as connection:
        count = (
            await (
                await connection.execute(
                    "SELECT count(*) FROM ontology.change_audit WHERE change_id = %s",
                    (pending.change_id,),
                )
            ).fetchone()
        )[0]

    assert count == 0


async def test_change_request_insert_policy_rejects_target_hidden_from_author(
    gateway: PostgresOntologyGateway,
    editor: Principal,
    reviewer: Principal,
) -> None:
    """Breaks if direct draft persistence can bypass target visibility."""
    hidden = await gateway.get_source("object", "region:cn-east", principal=editor)
    regional_author = Principal(
        role="regional_manager",
        region="华南",
        subject="south-change-author",
        tenant="tenant-a",
        scopes=frozenset({"ontology:edit", "ontology:read"}),
    )
    request = OntologyChangeRequest(
        target_kind="object",
        target_id=hidden.target_id,
        base_version=hidden.version,
        proposed_payload=hidden.payload | {"name": "不应创建的华东草稿"},
        reason="验证 INSERT 防御性可见性策略",
        change_id=f"change-hidden-insert-{uuid4().hex}",
        tenant_id="tenant-a",
        created_by_subject=regional_author.subject,
    )

    try:
        with pytest.raises(LookupError, match="unavailable"):
            await gateway.create_change(request, principal=regional_author)
        with pytest.raises(LookupError):
            await gateway.get_change(request.change_id, principal=reviewer)
    finally:
        with psycopg.connect(ADMIN_DSN, autocommit=True) as connection:
            connection.execute(
                "DELETE FROM ontology.change_audit WHERE change_id = %s",
                (request.change_id,),
            )
            connection.execute(
                "DELETE FROM ontology.change_request WHERE change_id = %s",
                (request.change_id,),
            )


async def test_regional_author_hidden_link_reference_never_becomes_reviewable_by_admin(
    gateway: PostgresOntologyGateway,
    governed_region: str,
    reviewer: Principal,
) -> None:
    """Breaks if hidden proposed endpoints are deferred until an admin review."""
    link_id = f"link:regional-preflight-{uuid4().hex}"
    regional_author = Principal(
        role="regional_manager",
        region="华南",
        subject="south-link-author",
        tenant="tenant-a",
        scopes=frozenset({"ontology:edit", "ontology:read"}),
    )
    with psycopg.connect(ADMIN_DSN, autocommit=True) as connection:
        connection.execute(
            """
            INSERT INTO ontology.object_link
                (tenant_id, link_id, link_type, source_object_id, target_object_id,
                 valid_from, valid_to)
            VALUES ('tenant-a', %s, 'campaign_active_in_region',
                    'campaign:summer-2026', %s, DATE '2026-07-01', DATE '2026-07-31')
            """,
            (link_id, governed_region),
        )
    change_id = None
    try:
        service = OntologyChangeService(gateway, member_exists=cube_member_exists)
        source = await gateway.get_source("link", link_id, principal=regional_author)
        draft = await service.create_draft(
            CreateOntologyChange(
                target_kind="link",
                target_id=link_id,
                base_version=source.version,
                proposed_payload=source.payload | {"target_object_id": "region:cn-east"},
                reason="尝试引用作者不可见的华东对象",
            ),
            principal=regional_author,
        )
        change_id = draft.change_id

        with pytest.raises(LookupError, match="source"):
            await service.submit(
                draft.change_id,
                expected_version=draft.version,
                principal=regional_author,
            )

        assert (await service.get(draft.change_id, principal=regional_author)).status == "draft"
        with pytest.raises(LookupError):
            await gateway.get_change(draft.change_id, principal=reviewer)
    finally:
        with psycopg.connect(ADMIN_DSN, autocommit=True) as connection:
            if change_id is not None:
                connection.execute(
                    "DELETE FROM ontology.change_audit WHERE change_id = %s",
                    (change_id,),
                )
                connection.execute(
                    "DELETE FROM ontology.change_request WHERE change_id = %s",
                    (change_id,),
                )
            connection.execute(
                "DELETE FROM ontology.object_link WHERE link_id = %s",
                (link_id,),
            )


async def test_duplicate_change_request_maps_constraint_to_sanitized_conflict(
    gateway: PostgresOntologyGateway,
    pending_east_change,
    editor: Principal,
) -> None:
    """Breaks if a known uniqueness conflict leaks PostgreSQL exception details."""
    _, _, pending = pending_east_change

    with pytest.raises(StaleChangeVersionError) as error:
        await gateway.create_change(pending, principal=editor)

    assert str(error.value) == "ontology change conflicts with current data"


async def test_deleting_change_request_cannot_cascade_delete_audit(
    pending_east_change,
) -> None:
    """Breaks if deleting a request silently destroys its append-only history."""
    _, _, pending = pending_east_change

    with psycopg.connect(ADMIN_DSN, autocommit=True) as connection:
        before = connection.execute(
            """
            SELECT count(*) FROM ontology.change_audit
            WHERE tenant_id = 'tenant-a' AND change_id = %s
            """,
            (pending.change_id,),
        ).fetchone()[0]
        with pytest.raises(ForeignKeyViolation):
            connection.execute(
                """
                DELETE FROM ontology.change_request
                WHERE tenant_id = 'tenant-a' AND change_id = %s
                """,
                (pending.change_id,),
            )
        after = connection.execute(
            """
            SELECT count(*) FROM ontology.change_audit
            WHERE tenant_id = 'tenant-a' AND change_id = %s
            """,
            (pending.change_id,),
        ).fetchone()[0]

    assert before == after == 2


async def test_publish_trigger_violation_rolls_back_target_request_and_audit(
    gateway: PostgresOntologyGateway,
    governed_region: str,
    editor: Principal,
    reviewer: Principal,
) -> None:
    """Breaks if a target trigger failure commits any part of publish."""
    link_id = f"link:governance-rollback-{uuid4().hex}"
    with psycopg.connect(ADMIN_DSN, autocommit=True) as connection:
        connection.execute(
            """
            INSERT INTO ontology.object_link
                (tenant_id, link_id, link_type, source_object_id, target_object_id,
                 valid_from, valid_to)
            VALUES ('tenant-a', %s, 'campaign_active_in_region',
                    'campaign:summer-2026', %s, DATE '2026-07-01', DATE '2026-07-31')
            """,
            (link_id, governed_region),
        )
    try:
        service = OntologyChangeService(gateway, member_exists=cube_member_exists)
        before = await gateway.get_source("object", governed_region, principal=editor)
        invalid_payload = RegionObject(
            object_type="region",
            object_id=governed_region,
            name="不应发布",
            valid_from=date(2026, 8, 1),
            valid_to=None,
        ).model_dump()
        draft = await service.create_draft(
            CreateOntologyChange(
                target_kind="object",
                target_id=governed_region,
                base_version=before.version,
                proposed_payload=invalid_payload,
                reason="验证数据库触发器回滚",
            ),
            principal=editor,
        )
        pending = await service.submit(draft.change_id, expected_version=1, principal=editor)

        with pytest.raises(ValueError) as error:
            await service.approve(
                pending.change_id,
                expected_request_version=2,
                expected_target_version=before.version,
                principal=reviewer,
            )

        assert str(error.value) == "Ontology change violates published constraints"

        unchanged = await gateway.get_source("object", governed_region, principal=editor)
        stored_request = await gateway.get_change(pending.change_id, principal=editor)
        with psycopg.connect(ADMIN_DSN) as connection:
            audit_count = connection.execute(
                """
                SELECT count(*) FROM ontology.change_audit
                WHERE tenant_id = 'tenant-a' AND change_id = %s
                """,
                (pending.change_id,),
            ).fetchone()[0]
        assert (unchanged.payload["name"], unchanged.version) == ("待治理区域", 1)
        assert (stored_request.status, stored_request.version) == ("pending_review", 2)
        assert audit_count == 2
    finally:
        with psycopg.connect(ADMIN_DSN, autocommit=True) as connection:
            connection.execute(
                "DELETE FROM ontology.object_link WHERE tenant_id = 'tenant-a' AND link_id = %s",
                (link_id,),
            )


async def test_visible_object_update_checks_rls_hidden_dependency_and_rolls_back(
    gateway: PostgresOntologyGateway,
    governed_region: str,
    editor: Principal,
    south_reviewer: Principal,
) -> None:
    """Breaks if the object trigger evaluates dependencies through caller-filtered RLS."""
    suffix = uuid4().hex
    campaign_id = f"campaign:hidden-dependency-{suffix}"
    link_id = f"link:hidden-dependency-{suffix}"
    with psycopg.connect(ADMIN_DSN, autocommit=True) as connection:
        connection.execute(
            """
            INSERT INTO ontology.business_object
                (tenant_id, object_id, object_type, name, valid_from, valid_to)
            VALUES ('tenant-a', %s, 'campaign', '隐藏活动',
                    DATE '2026-07-01', DATE '2026-07-31')
            """,
            (campaign_id,),
        )
        connection.execute(
            """
            INSERT INTO ontology.object_link
                (tenant_id, link_id, link_type, source_object_id, target_object_id,
                 valid_from, valid_to)
            VALUES ('tenant-a', %s, 'campaign_active_in_region', %s, %s,
                    DATE '2026-07-01', DATE '2026-07-31')
            """,
            (link_id, campaign_id, governed_region),
        )
    try:
        service = OntologyChangeService(gateway, member_exists=cube_member_exists)
        before = await gateway.get_source("object", governed_region, principal=editor)
        draft = await service.create_draft(
            CreateOntologyChange(
                target_kind="object",
                target_id=governed_region,
                base_version=before.version,
                proposed_payload=RegionObject(
                    object_type="region",
                    object_id=governed_region,
                    name="不应发布",
                    valid_from=date(2026, 8, 1),
                    valid_to=None,
                ).model_dump(),
                reason="隐藏依赖也必须受完整性保护",
            ),
            principal=editor,
        )
        pending = await service.submit(draft.change_id, expected_version=1, principal=editor)
        assert await gateway.list_links(governed_region, principal=south_reviewer) == []

        with pytest.raises(ValueError) as error:
            await service.approve(
                pending.change_id,
                expected_request_version=2,
                expected_target_version=before.version,
                principal=south_reviewer,
            )

        assert str(error.value) == "Ontology change violates published constraints"
        unchanged = await gateway.get_source("object", governed_region, principal=editor)
        stored_request = await gateway.get_change(pending.change_id, principal=editor)
        assert (unchanged.payload["name"], unchanged.version) == ("待治理区域", 1)
        assert (stored_request.status, stored_request.version) == ("pending_review", 2)
    finally:
        with psycopg.connect(ADMIN_DSN, autocommit=True) as connection:
            connection.execute(
                "DELETE FROM ontology.object_link WHERE tenant_id = 'tenant-a' AND link_id = %s",
                (link_id,),
            )
            connection.execute(
                "DELETE FROM ontology.business_object WHERE tenant_id = 'tenant-a' AND object_id = %s",
                (campaign_id,),
            )


async def test_hidden_proposed_link_endpoint_maps_no_data_found_to_safe_not_found(
    gateway: PostgresOntologyGateway,
    governed_region: str,
    editor: Principal,
    south_reviewer: Principal,
) -> None:
    """Breaks if a semantic trigger leaks PL/pgSQL NoDataFound details."""
    link_id = f"link:hidden-proposed-endpoint-{uuid4().hex}"
    with psycopg.connect(ADMIN_DSN, autocommit=True) as connection:
        connection.execute(
            """
            INSERT INTO ontology.object_link
                (tenant_id, link_id, link_type, source_object_id, target_object_id,
                 valid_from, valid_to)
            VALUES ('tenant-a', %s, 'campaign_active_in_region',
                    'campaign:summer-2026', %s, DATE '2026-07-01', DATE '2026-07-31')
            """,
            (link_id, governed_region),
        )
    try:
        service = OntologyChangeService(gateway, member_exists=cube_member_exists)
        before = await gateway.get_source("link", link_id, principal=editor)
        draft = await service.create_draft(
            CreateOntologyChange(
                target_kind="link",
                target_id=link_id,
                base_version=before.version,
                proposed_payload=before.payload | {"target_object_id": "region:cn-east"},
                reason="验证隐藏端点错误净化",
            ),
            principal=editor,
        )
        pending = await service.submit(draft.change_id, expected_version=1, principal=editor)

        with pytest.raises(LookupError) as error:
            await service.approve(
                pending.change_id,
                expected_request_version=2,
                expected_target_version=before.version,
                principal=south_reviewer,
            )

        assert str(error.value) == "Ontology change references an unavailable source"
        unchanged = await gateway.get_source("link", link_id, principal=editor)
        stored_request = await gateway.get_change(pending.change_id, principal=editor)
        assert (unchanged.payload["target_object_id"], unchanged.version) == (
            governed_region,
            1,
        )
        assert (stored_request.status, stored_request.version) == ("pending_review", 2)
    finally:
        with psycopg.connect(ADMIN_DSN, autocommit=True) as connection:
            connection.execute(
                "DELETE FROM ontology.object_link WHERE tenant_id = 'tenant-a' AND link_id = %s",
                (link_id,),
            )


async def test_change_audit_is_complete_and_append_only_for_application_role(
    gateway: PostgresOntologyGateway,
    governed_region: str,
    editor: Principal,
    reviewer: Principal,
) -> None:
    """Breaks if audit transitions are missing, cross-tenant, or mutable by the app role."""
    service = OntologyChangeService(gateway, member_exists=cube_member_exists)
    before = await gateway.get_source("object", governed_region, principal=editor)
    draft = await service.create_draft(region_name_change(before), principal=editor)
    pending = await service.submit(draft.change_id, expected_version=1, principal=editor)
    await service.approve(
        pending.change_id,
        expected_request_version=2,
        expected_target_version=before.version,
        principal=reviewer,
    )

    async with gateway._principal_transaction(editor) as connection:
        rows = await (
            await PostgresOntologyGateway._execute_dict(
                connection,
                """
                SELECT transition, actor_subject, request_version, target_version,
                       before_payload, after_payload
                FROM ontology.change_audit
                WHERE change_id = %s
                ORDER BY request_version
                """,
                (draft.change_id,),
            )
        ).fetchall()

    assert [(row["transition"], row["actor_subject"]) for row in rows] == [
        ("draft", "ontology-editor"),
        ("pending_review", "ontology-editor"),
        ("approved", "ontology-reviewer"),
    ]
    assert rows[-1]["target_version"] == 2
    assert rows[-1]["before_payload"]["name"] == "待治理区域"
    assert rows[-1]["after_payload"]["name"] == "华南大区"

    for statement in (
        "UPDATE ontology.change_audit SET transition = 'draft' WHERE change_id = %s",
        "DELETE FROM ontology.change_audit WHERE change_id = %s",
    ):
        with pytest.raises(InsufficientPrivilege):
            async with gateway._principal_transaction(editor) as connection:
                await connection.execute(statement, (draft.change_id,))


async def test_campaign_review_is_idempotent_and_reconcilable(
    gateway: PostgresOntologyGateway,
    admin: Principal,
    alternate_campaign: str,
    campaign_review_key: str,
) -> None:
    """Breaks if concurrent or conflicting requests reuse an idempotency key unsafely."""
    key = campaign_review_key
    operation_ids = await asyncio.gather(
        *(
            gateway.execute_campaign_review("campaign:summer-2026", "需要复核", key, admin)
            for _ in range(8)
        )
    )

    assert len(set(operation_ids)) == 1
    first = operation_ids[0]
    with psycopg.connect(ADMIN_DSN) as connection:
        count = connection.execute(
            "SELECT count(*) FROM ontology.campaign_review WHERE tenant_id = 'tenant-a' AND idempotency_key = %s",
            (key,),
        ).fetchone()[0]
    assert count == 1

    result = await gateway.get_campaign_review_result(key, principal=admin)
    assert (result.status, result.external_action_id) == ("succeeded", first)
    with pytest.raises(DefinitiveOntologyActionError):
        await gateway.execute_campaign_review("campaign:summer-2026", "不同理由", key, admin)
    with pytest.raises(DefinitiveOntologyActionError):
        await gateway.execute_campaign_review(alternate_campaign, "需要复核", key, admin)
    with pytest.raises(DefinitiveOntologyActionError):
        await gateway.execute_campaign_review(
            "campaign:summer-2026",
            "需要复核",
            key,
            Principal(role="admin", region=None, subject="another-user", tenant="tenant-a"),
        )


async def test_ontology_role_cannot_read_cube_analytics_tables(
    app_pool: AsyncConnectionPool,
) -> None:
    """Breaks if the dedicated role receives analytical-table privileges."""
    async with app_pool.connection() as connection:
        async with connection.transaction():
            with pytest.raises(InsufficientPrivilege):
                await connection.execute("SELECT * FROM analytics.sales_wide LIMIT 1")
        async with connection.transaction():
            with pytest.raises(InsufficientPrivilege):
                await connection.execute("SELECT * FROM analytics.inventory_wide LIMIT 1")


async def test_probe_rejects_any_effective_analytics_table_select_privilege(
    gateway: PostgresOntologyGateway,
) -> None:
    """Breaks if probe checks only one analytics table or cannot detect effective grants."""
    with psycopg.connect(ADMIN_DSN, autocommit=True) as connection:
        connection.execute("GRANT SELECT ON analytics.inventory_wide TO ontology_app")
    try:
        with pytest.raises(RuntimeError, match="analytics privileges"):
            await gateway.probe()
    finally:
        with psycopg.connect(ADMIN_DSN, autocommit=True) as connection:
            connection.execute("REVOKE SELECT ON analytics.inventory_wide FROM ontology_app")


async def test_probe_rejects_bypassrls_and_role_owns_no_ontology_relations(
    gateway: PostgresOntologyGateway,
    app_pool: AsyncConnectionPool,
) -> None:
    """Breaks if the application role can bypass or own away the RLS boundary."""
    async with app_pool.connection() as connection:
        row = await (
            await connection.execute(
                """
                SELECT role.rolname, role.rolsuper, role.rolbypassrls,
                       count(relation.oid) FILTER (WHERE schema.oid IS NOT NULL)
                FROM pg_roles AS role
                LEFT JOIN pg_class AS relation ON relation.relowner = role.oid
                LEFT JOIN pg_namespace AS schema
                       ON schema.oid = relation.relnamespace
                      AND schema.nspname = 'ontology'
                WHERE role.rolname = current_user
                GROUP BY role.rolname, role.rolsuper, role.rolbypassrls
                """
            )
        ).fetchone()
    assert row == ("ontology_app", False, False, 0)

    with psycopg.connect(ADMIN_DSN, autocommit=True) as connection:
        connection.execute("ALTER ROLE ontology_app BYPASSRLS")
    try:
        with pytest.raises(RuntimeError, match="role security"):
            await gateway.probe()
    finally:
        with psycopg.connect(ADMIN_DSN, autocommit=True) as connection:
            connection.execute("ALTER ROLE ontology_app NOBYPASSRLS")

    await gateway.probe()


async def test_execute_maps_deterministic_permission_denial_without_database_detail(
    gateway: PostgresOntologyGateway, admin: Principal
) -> None:
    """Breaks if a definite database rejection leaks driver details to callers."""
    with psycopg.connect(ADMIN_DSN, autocommit=True) as connection:
        connection.execute("REVOKE INSERT ON ontology.campaign_review FROM ontology_app")
    try:
        with pytest.raises(DefinitiveOntologyActionError) as error:
            await gateway.execute_campaign_review(
                "campaign:summer-2026", "需要复核", f"permission-denied-{uuid4()}", admin
            )
        assert "permission denied" not in str(error.value).lower()
    finally:
        with psycopg.connect(ADMIN_DSN, autocommit=True) as connection:
            connection.execute("GRANT INSERT ON ontology.campaign_review TO ontology_app")


class _CommitFailureConnection:
    _row: dict[str, str] | tuple[int] | None = None

    def cursor(self, **_kwargs):
        return self

    async def execute(self, statement: str, _parameters=None) -> None:
        if "SELECT operation_id" in statement:
            self._row = None
        elif "SELECT 1 FROM ontology.business_object" in statement:
            self._row = (1,)
        elif "INSERT INTO ontology.campaign_review" in statement:
            self._row = {"operation_id": "local-review:uncommitted"}
        else:
            self._row = None

    async def fetchone(self):
        return self._row

    @asynccontextmanager
    async def transaction(self):
        yield
        raise OperationalError("connection lost during commit")


class _CommitFailurePool:
    @asynccontextmanager
    async def connection(self):
        yield _CommitFailureConnection()


async def test_execute_maps_commit_uncertainty_to_a_sanitized_retryable_error(
    admin: Principal,
) -> None:
    """Breaks if a commit-time connection loss is reported as a definitive outcome."""
    gateway = PostgresOntologyGateway(_CommitFailurePool())

    with pytest.raises(UncertainOntologyActionError) as error:
        await gateway.execute_campaign_review(
            "campaign:summer-2026", "需要复核", "commit-uncertain", admin
        )

    assert "connection lost" not in str(error.value).lower()


class _ProgrammingFailureConnection:
    def cursor(self, **_kwargs):
        return self

    async def execute(self, statement: str, _parameters=None) -> None:
        if "set_config" not in statement:
            raise UndefinedTable("ontology.campaign_review is missing")

    @asynccontextmanager
    async def transaction(self):
        yield


class _ProgrammingFailurePool:
    @asynccontextmanager
    async def connection(self):
        yield _ProgrammingFailureConnection()


async def test_execute_does_not_reclassify_programming_errors_as_business_rejections(
    admin: Principal,
) -> None:
    """Breaks if migration defects make ActionService record a definite business failure."""
    gateway = PostgresOntologyGateway(_ProgrammingFailurePool())

    with pytest.raises(UndefinedTable):
        await gateway.execute_campaign_review(
            "campaign:summer-2026", "需要复核", "programming-error", admin
        )


class _RecordingPool:
    instance: "_RecordingPool | None" = None

    def __init__(self, conninfo: str, *, min_size: int, max_size: int, open: bool):
        self.conninfo = conninfo
        self.min_size = min_size
        self.max_size = max_size
        self.open_argument = open
        self.opened = False
        self.closed = False
        type(self).instance = self

    async def open(self) -> None:
        self.opened = True

    async def close(self) -> None:
        self.closed = True


async def test_infrastructure_runtime_factory_owns_pool_construction_and_close(monkeypatch) -> None:
    """Breaks if a caller must import psycopg_pool to create or close the gateway runtime."""
    monkeypatch.setattr(postgres_gateway_module, "AsyncConnectionPool", _RecordingPool)

    runtime = await postgres_gateway_module.create_postgres_ontology_runtime(
        "postgresql://ontology_app:ontology_app@localhost:5432/analytics",
        min_size=3,
        max_size=7,
    )

    pool = _RecordingPool.instance
    assert pool is not None
    assert (pool.conninfo, pool.min_size, pool.max_size, pool.open_argument, pool.opened) == (
        "postgresql://ontology_app:ontology_app@localhost:5432/analytics",
        3,
        7,
        False,
        True,
    )
    assert runtime.gateway._pool is pool
    await runtime.close()
    assert pool.closed


class _OpenAndCloseFailurePool(_RecordingPool):
    async def open(self) -> None:
        self.opened = True
        raise RuntimeError("open failed")

    async def close(self) -> None:
        self.closed = True
        raise RuntimeError("close failed")


async def test_infrastructure_runtime_factory_preserves_open_error_when_close_fails(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        postgres_gateway_module,
        "AsyncConnectionPool",
        _OpenAndCloseFailurePool,
    )

    with pytest.raises(RuntimeError, match="open failed"):
        await postgres_gateway_module.create_postgres_ontology_runtime(
            "postgresql://ontology_app:ontology_app@localhost:5432/analytics"
        )

    pool = _OpenAndCloseFailurePool.instance
    assert pool is not None
    assert pool.opened
    assert pool.closed
