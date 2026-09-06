from __future__ import annotations

import importlib
from datetime import date, datetime, timezone

import pytest

from app.auth import Principal
from app.ontology.contracts import (
    CampaignObject,
    CampaignEndedEarlyEvent,
    DimensionBinding,
    OntologyLink,
    RegionObject,
)


def capability_module():
    return importlib.import_module("app.ontology.capability")


class RecordingGateway:
    def __init__(self):
        self.principals: list[Principal] = []
        self.binding_requests: list[set[str]] = []

    async def search_objects(self, query, *, object_types, principal):
        self.principals.append(principal)
        return [
            RegionObject(
                object_type="region",
                object_id="region:cn-south",
                name="华南",
                valid_from=date(2020, 1, 1),
                valid_to=None,
            )
        ]

    async def get_object(self, object_id, *, principal):
        self.principals.append(principal)
        if object_id.startswith("campaign:"):
            return CampaignObject(
                object_type="campaign",
                object_id=object_id,
                name="夏季活动",
                valid_from=date(2026, 6, 1),
                valid_to=date(2026, 7, 31),
            )
        return RegionObject(
            object_type="region",
            object_id=object_id,
            name="华南",
            valid_from=date(2020, 1, 1),
            valid_to=None,
        )

    async def list_links(self, object_id, *, valid_on=None, principal):
        self.principals.append(principal)
        return [
            OntologyLink(
                link_id="link:campaign-region",
                link_type="campaign_active_in_region",
                source_object_id="campaign:summer-2026",
                target_object_id=object_id,
                valid_from=date(2026, 7, 1),
                valid_to=date(2026, 7, 20),
            )
        ]

    async def list_events(self, object_id, *, start_date, end_date, principal):
        self.principals.append(principal)
        return [
            CampaignEndedEarlyEvent(
                event_type="campaign_ended_early",
                event_id="event:ended-early",
                campaign_id=object_id,
                occurred_at=datetime(2026, 7, 20, 8, 0, tzinfo=timezone.utc),
                planned_end_on=date(2026, 7, 31),
                actual_end_on=date(2026, 7, 20),
                valid_from=date(2026, 7, 20),
                valid_to=date(2026, 7, 20),
            )
        ]

    async def get_dimension_bindings(self, object_ids, *, principal):
        self.principals.append(principal)
        self.binding_requests.append(set(object_ids))
        if "region:cn-south" not in object_ids:
            return []
        return [
            DimensionBinding(
                binding_id="binding:south",
                object_id="region:cn-south",
                object_type="region",
                cube_member_id="sales.region",
                cube_filter_value="华南",
                valid_from=date(2020, 1, 1),
                valid_to=None,
            )
        ]


@pytest.mark.asyncio
async def test_capability_exposes_only_whitelisted_read_results_and_propagates_principal():
    module = capability_module()
    gateway = RecordingGateway()
    capability = module.OntologyCapability(gateway)
    principal = Principal(role="regional_manager", region="华南")

    search = await capability.search_objects("华南", object_types={"region"}, principal=principal)
    found = await capability.get_object("region:cn-south", principal=principal)
    context = await capability.get_object_context(
        "region:cn-south", valid_on=date(2026, 7, 15), principal=principal
    )
    events = await capability.get_related_events(
        "campaign:summer-2026",
        start_date=date(2026, 7, 1),
        end_date=date(2026, 7, 31),
        principal=principal,
    )

    assert search == {
        "objects": [
            {
                "object_type": "region",
                "object_id": "region:cn-south",
                "name": "华南",
                "valid_from": "2020-01-01",
                "valid_to": None,
            }
        ]
    }
    assert found["object"]["object_id"] == "region:cn-south"
    assert {item["object_id"] for item in context["objects"]} == {
        "campaign:summer-2026",
        "region:cn-south",
    }
    assert context["links"][0]["link_id"] == "link:campaign-region"
    assert context["dimension_bindings"][0]["cube_filter_value"] == "华南"
    assert gateway.binding_requests == [
        {"region:cn-south", "campaign:summer-2026"}
    ]
    assert events["events"][0]["event_type"] == "campaign_ended_early"
    assert gateway.principals == [principal] * 7


def test_capability_has_no_action_execution_or_confirmation_surface():
    module = capability_module()
    capability = module.OntologyCapability(RecordingGateway())

    assert not hasattr(capability, "execute_campaign_review")
    assert not hasattr(capability, "confirm_campaign_review")
