from __future__ import annotations

from copy import deepcopy
from pathlib import Path

import pytest
import yaml

from app.actions.contracts import ActionStatus
from app.actions.service import ActionService
from app.actions.store import ActionStore
from app.auth import Principal
from app.cube.contracts import EvidencePack
from app.evidence.composer import compose_hybrid_evidence
from app.evidence.contracts import Claim
from app.ontology.contracts import (
    CampaignEndedEarlyEvent,
    CampaignObject,
    DimensionBinding,
    OntologyLink,
    RegionObject,
)


CASES = yaml.safe_load(
    Path(__file__).with_name("l5_vertical_slice_cases.yaml").read_text(encoding="utf-8")
)


class DeterministicActionGateway:
    def __init__(self):
        self.calls = []

    async def execute_campaign_review(self, **kwargs):
        self.calls.append(kwargs)
        return "local-review:deterministic-1"


def _compose(scenario: dict):
    objects = [
        (RegionObject if item["object_type"] == "region" else CampaignObject).model_validate(item)
        for item in scenario["ontology_objects"]
    ]
    return compose_hybrid_evidence(
        cube_evidence=EvidencePack.model_validate(scenario["cube_evidence"]),
        ontology_objects=objects,
        ontology_links=[OntologyLink.model_validate(item) for item in scenario["ontology_links"]],
        ontology_events=[
            CampaignEndedEarlyEvent.model_validate(item) for item in scenario["ontology_events"]
        ],
        dimension_bindings=[
            DimensionBinding.model_validate(item) for item in scenario["dimension_bindings"]
        ],
        claims=[Claim.model_validate(item) for item in scenario["claims"]],
    )


@pytest.mark.asyncio
async def test_l5_vertical_slice_validates_evidence_and_confirmed_action(tmp_path):
    scenario = CASES["scenario"]
    expected = scenario["expected"]
    pack = _compose(scenario)
    gateway = DeterministicActionGateway()
    service = ActionService(
        store=ActionStore(tmp_path / "actions.sqlite"),
        gateway=gateway,
        authorize=lambda principal, action: "action:confirm" in principal.scopes,
    )
    principal = Principal(
        role="admin",
        region=None,
        subject="user-42",
        tenant="tenant-a",
        scopes=frozenset({"action:confirm"}),
    )

    assert (
        pack.cube_evidence.result_sets[0].rows[0][expected["cube_member"]] == expected["cube_value"]
    )
    assert [claim.type for claim in pack.claims] == expected["claim_types"]

    action = service.propose(
        evidence_pack=pack,
        recommendation_claim_id="recommendation-1",
        principal=principal,
        idempotency_key="l5-eval-review-1",
    )
    result = await service.confirm(
        action.action_id,
        principal=principal,
        expected_version=action.version,
    )
    duplicate = await service.confirm(
        action.action_id,
        principal=principal,
        expected_version=action.version,
    )

    assert result.action.campaign_id == expected["campaign_id"]
    assert result.action.status is ActionStatus(expected["action_status"])
    assert duplicate.action == result.action
    assert len(gateway.calls) == 1


@pytest.mark.parametrize("case", CASES["adversarial_cases"], ids=lambda case: case["id"])
def test_l5_vertical_slice_rejects_invalid_cross_system_claims(case):
    scenario = deepcopy(CASES["scenario"])
    if case["mutation"] == "binding_value":
        scenario["dimension_bindings"][0]["cube_filter_value"] = case["value"]
    elif case["mutation"] == "association_cube_only":
        scenario["claims"][0]["evidence_refs"] = ["cube:sales-july:row:0"]
    elif case["mutation"] == "hypothesis_confirmation":
        scenario["claims"][1]["requires_confirmation"] = case["value"]

    with pytest.raises(ValueError, match=case["error"]):
        _compose(scenario)
