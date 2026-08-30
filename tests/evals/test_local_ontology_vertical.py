from __future__ import annotations

import os
from datetime import date
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest

from app.auth import Principal
from app.config import Settings
from app.ontology.runtime import build_local_ontology_action_services
from app.ontology.verification import (
    LocalReadInputs,
    verify_local_action,
    verify_local_read_slice,
)


pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        os.getenv("RUN_LOCAL_ONTOLOGY_EVALS") != "1",
        reason="set RUN_LOCAL_ONTOLOGY_EVALS=1 to run the real Local Ontology vertical",
    ),
]

ROOT = Path(__file__).resolve().parents[2]
ADMIN_DSN = os.getenv(
    "LOCAL_ONTOLOGY_ADMIN_DSN",
    "postgresql://analytics:analytics@localhost:5432/analytics",
)


@pytest.fixture(scope="module", autouse=True)
def apply_local_ontology_schema() -> None:
    with psycopg.connect(ADMIN_DSN, autocommit=True) as connection:
        connection.execute((ROOT / "data" / "local_ontology.sql").read_text(encoding="utf-8"))


@pytest.mark.asyncio
async def test_standard_local_runtime_reads_governed_slice_and_persists_one_review(
    tmp_path,
) -> None:
    key = f"local-vertical-{uuid4().hex}"
    principal = Principal(
        role="admin",
        region=None,
        subject="local-vertical-user",
        tenant="tenant-a",
        scopes=frozenset({"action:confirm"}),
    )
    settings = Settings(
        _env_file=None,
        action_store_path=str(tmp_path / "actions.sqlite"),
    )
    services = await build_local_ontology_action_services(settings)
    gateway = services.lifecycle.gateway
    try:
        await services.probe()
        read_result = await verify_local_read_slice(
            gateway,
            principal=principal,
            inputs=LocalReadInputs(
                region_object_id="region:cn-south",
                campaign_object_id="campaign:summer-2026",
                expected_event_id="event:summer-2026-ended-early",
                expected_cube_filter_value="华南",
                valid_on=date(2026, 7, 20),
                start_date=date(2026, 7, 1),
                end_date=date(2026, 7, 31),
            ),
        )
        metric = await gateway.get_metric_reference("sales.net_revenue", principal=principal)

        other_tenant = Principal(
            role="admin",
            region=None,
            subject="other-user",
            tenant="tenant-b",
        )
        south_manager = Principal(
            role="regional_manager",
            region="华南",
            subject="south-manager",
            tenant="tenant-a",
        )
        assert await gateway.search_objects("夏季", principal=other_tenant) == []
        assert {
            item.object_id for item in await gateway.search_objects("", principal=south_manager)
        } == {"region:cn-south", "campaign:summer-2026"}

        result = await verify_local_action(
            gateway,
            principal=principal,
            campaign_object_id="campaign:summer-2026",
            reason="复核夏季促销提前结束",
            idempotency_key=key,
            max_attempts=1,
            delay_seconds=0,
            probe_idempotency=True,
        )

        assert read_result.region_object_id == "region:cn-south"
        assert read_result.campaign_object_id == "campaign:summer-2026"
        assert read_result.event_id == "event:summer-2026-ended-early"
        assert read_result.binding_id == "binding:region-cn-south"
        assert metric.metric_id == "metric:net-revenue"
        assert result.status == "succeeded"

        with psycopg.connect(ADMIN_DSN) as connection:
            rows = connection.execute(
                """
                SELECT tenant_id, subject, campaign_id, reason, operation_id
                FROM ontology.campaign_review
                WHERE tenant_id = 'tenant-a' AND idempotency_key = %s
                """,
                (key,),
            ).fetchall()
        assert rows == [
            (
                "tenant-a",
                "local-vertical-user",
                "campaign:summer-2026",
                "复核夏季促销提前结束",
                result.external_action_id,
            )
        ]
    finally:
        await services.close()
        with psycopg.connect(ADMIN_DSN, autocommit=True) as connection:
            connection.execute(
                "DELETE FROM ontology.campaign_review WHERE tenant_id = 'tenant-a' AND idempotency_key = %s",
                (key,),
            )
