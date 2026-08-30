from __future__ import annotations

from datetime import date

import pytest

from app.auth import Principal
from app.ontology.contracts import (
    CampaignEndedEarlyEvent,
    CampaignObject,
    DimensionBinding,
    MetricReference,
    OntologyLink,
    RegionObject,
)
from app.ontology.gateway import CampaignReviewResult
from app.ontology.verification import (
    LocalReadInputs,
    validate_campaign_review_target,
    verify_local_action,
    verify_local_read_slice,
)


PRINCIPAL = Principal(
    role="admin",
    region=None,
    subject="local-user",
    tenant="tenant-a",
    scopes=frozenset({"action:confirm"}),
)


class RecordingGateway:
    def __init__(self):
        self.calls = []

    async def get_object(self, object_id, *, principal):
        self.calls.append(("get_object", object_id, principal))
        if object_id.startswith("region:"):
            return RegionObject(
                object_type="region",
                object_id=object_id,
                name="华南",
                valid_from=date(2020, 1, 1),
                valid_to=None,
            )
        return CampaignObject(
            object_type="campaign",
            object_id=object_id,
            name="夏季促销",
            valid_from=date(2026, 7, 1),
            valid_to=date(2026, 7, 31),
        )

    async def list_links(self, object_id, *, valid_on, principal):
        self.calls.append(("list_links", object_id, valid_on, principal))
        return [
            OntologyLink(
                link_id="link:summer-2026-south",
                link_type="campaign_active_in_region",
                source_object_id="campaign:summer-2026",
                target_object_id="region:cn-south",
                valid_from=date(2026, 7, 1),
                valid_to=date(2026, 7, 31),
            )
        ]

    async def list_events(self, object_id, *, start_date, end_date, principal):
        self.calls.append(("list_events", object_id, start_date, end_date, principal))
        return [
            CampaignEndedEarlyEvent(
                event_type="campaign_ended_early",
                event_id="event:summer-2026-ended-early",
                campaign_id="campaign:summer-2026",
                occurred_at="2026-07-20T12:00:00+08:00",
                planned_end_on=date(2026, 7, 31),
                actual_end_on=date(2026, 7, 20),
                valid_from=date(2026, 7, 1),
                valid_to=date(2026, 7, 31),
            )
        ]

    async def get_dimension_bindings(self, object_ids, *, principal):
        self.calls.append(("get_dimension_bindings", object_ids, principal))
        return [
            DimensionBinding(
                binding_id="binding:region-cn-south",
                object_id="region:cn-south",
                object_type="region",
                cube_member_id="sales.region",
                cube_filter_value="华南",
                valid_from=date(2020, 1, 1),
                valid_to=None,
            )
        ]

    async def get_metric_reference(self, cube_member_id, *, principal):
        self.calls.append(("get_metric_reference", cube_member_id, principal))
        return MetricReference(
            metric_id="metric:net-revenue",
            cube_member_id="sales.net_revenue",
            display_name="销售额",
            owner="sales-analytics",
            certification_status="certified",
            valid_from=date(2026, 1, 1),
            valid_to=None,
        )

    async def execute_campaign_review(self, campaign_id, reason, idempotency_key, principal):
        self.calls.append(
            ("execute_campaign_review", campaign_id, reason, idempotency_key, principal)
        )
        return "local-review:1"

    async def get_campaign_review_result(self, idempotency_key, principal):
        self.calls.append(("get_campaign_review_result", idempotency_key, principal))
        return CampaignReviewResult(status="succeeded", external_action_id="local-review:1")


class InconsistentIdempotencyGateway(RecordingGateway):
    def __init__(self):
        super().__init__()
        self.operation_ids = iter(("local-review:1", "local-review:2"))

    async def execute_campaign_review(self, campaign_id, reason, idempotency_key, principal):
        self.calls.append(
            ("execute_campaign_review", campaign_id, reason, idempotency_key, principal)
        )
        return next(self.operation_ids)


def read_inputs(**updates):
    values = {
        "region_object_id": "region:cn-south",
        "campaign_object_id": "campaign:summer-2026",
        "expected_event_id": "event:summer-2026-ended-early",
        "expected_cube_filter_value": "华南",
        "valid_on": date(2026, 7, 20),
        "start_date": date(2026, 7, 1),
        "end_date": date(2026, 7, 31),
    }
    values.update(updates)
    return LocalReadInputs(**values)


@pytest.mark.asyncio
async def test_local_read_verifier_covers_objects_relationship_event_binding_and_metric():
    gateway = RecordingGateway()

    result = await verify_local_read_slice(gateway, principal=PRINCIPAL, inputs=read_inputs())

    assert result.model_dump() == {
        "region_object_id": "region:cn-south",
        "campaign_object_id": "campaign:summer-2026",
        "link_id": "link:summer-2026-south",
        "event_id": "event:summer-2026-ended-early",
        "binding_id": "binding:region-cn-south",
        "metric_id": "metric:net-revenue",
    }
    assert {call[0] for call in gateway.calls} == {
        "get_object",
        "list_links",
        "list_events",
        "get_dimension_bindings",
        "get_metric_reference",
    }


@pytest.mark.asyncio
async def test_local_action_verifier_checks_idempotency_and_reconciliation():
    gateway = RecordingGateway()

    result = await verify_local_action(
        gateway,
        principal=PRINCIPAL,
        campaign_object_id="campaign:summer-2026",
        reason="复核活动提前结束",
        idempotency_key="local-verification-1",
        max_attempts=1,
        delay_seconds=0,
        probe_idempotency=True,
    )

    assert result.status == "succeeded"
    assert result.external_action_id == "local-review:1"
    assert [call[0] for call in gateway.calls].count("execute_campaign_review") == 2
    assert [call[0] for call in gateway.calls].count("get_campaign_review_result") == 1


@pytest.mark.asyncio
async def test_local_action_verifier_rejects_different_idempotent_operation_ids():
    gateway = InconsistentIdempotencyGateway()

    with pytest.raises(ValueError, match="idempotency probe returned another operation"):
        await verify_local_action(
            gateway,
            principal=PRINCIPAL,
            campaign_object_id="campaign:summer-2026",
            reason="复核活动提前结束",
            idempotency_key="local-verification-conflict",
            max_attempts=1,
            delay_seconds=0,
            probe_idempotency=True,
        )


@pytest.mark.parametrize("value", ["", "campaign:", "summer-2026", " region:cn-south "])
def test_campaign_review_target_requires_a_typed_campaign_id(value):
    with pytest.raises(ValueError, match="typed campaign ID"):
        validate_campaign_review_target(value)


def test_campaign_review_target_accepts_canonical_campaign_id():
    assert validate_campaign_review_target(" campaign:summer-2026 ") == (
        "campaign:summer-2026"
    )
