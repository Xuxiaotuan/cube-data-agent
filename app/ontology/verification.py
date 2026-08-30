from __future__ import annotations

import asyncio
from datetime import date

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.auth import Principal
from app.ontology.gateway import CampaignReviewResult, OntologyGateway


class LocalReadInputs(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    region_object_id: str = Field(min_length=1, pattern=r"^region:")
    campaign_object_id: str = Field(min_length=1, pattern=r"^campaign:")
    expected_event_id: str = Field(min_length=1, pattern=r"^event:")
    expected_cube_filter_value: str = Field(min_length=1)
    valid_on: date
    start_date: date
    end_date: date

    @model_validator(mode="after")
    def validate_dates(self):
        if self.end_date < self.start_date:
            raise ValueError("end_date must not precede start_date")
        if not self.start_date <= self.valid_on <= self.end_date:
            raise ValueError("valid_on must fall within the event window")
        return self


class LocalReadResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    region_object_id: str
    campaign_object_id: str
    link_id: str
    event_id: str
    binding_id: str
    metric_id: str


def validate_campaign_review_target(campaign_object_id: str) -> str:
    normalized = campaign_object_id.strip()
    if not normalized.startswith("campaign:") or not normalized.removeprefix(
        "campaign:"
    ).strip():
        raise ValueError("campaign_object_id must be a typed campaign ID")
    return normalized


async def verify_local_read_slice(
    gateway: OntologyGateway,
    *,
    principal: Principal,
    inputs: LocalReadInputs,
) -> LocalReadResult:
    region = await gateway.get_object(inputs.region_object_id, principal=principal)
    campaign = await gateway.get_object(inputs.campaign_object_id, principal=principal)
    if region.object_id != inputs.region_object_id or region.object_type != "region":
        raise ValueError("Local Ontology region did not match the expected identity")
    if campaign.object_id != inputs.campaign_object_id or campaign.object_type != "campaign":
        raise ValueError("Local Ontology campaign did not match the expected identity")
    if not _contains(region.valid_from, region.valid_to, inputs.valid_on):
        raise ValueError("Local Ontology region was not valid on the acceptance date")
    if not _contains(campaign.valid_from, campaign.valid_to, inputs.valid_on):
        raise ValueError("Local Ontology campaign was not valid on the acceptance date")

    links = await gateway.list_links(
        inputs.campaign_object_id,
        valid_on=inputs.valid_on,
        principal=principal,
    )
    matching_links = [
        link
        for link in links
        if link.link_type == "campaign_active_in_region"
        and link.source_object_id == inputs.campaign_object_id
        and link.target_object_id == inputs.region_object_id
        and _contains(link.valid_from, link.valid_to, inputs.valid_on)
    ]
    if len(matching_links) != 1:
        raise ValueError("Local Ontology campaign-to-region link was missing or ambiguous")

    events = await gateway.list_events(
        inputs.campaign_object_id,
        start_date=inputs.start_date,
        end_date=inputs.end_date,
        principal=principal,
    )
    matching_events = [
        event
        for event in events
        if event.event_id == inputs.expected_event_id
        and event.campaign_id == inputs.campaign_object_id
    ]
    if len(matching_events) != 1:
        raise ValueError("Local Ontology campaign event was missing or ambiguous")

    bindings = await gateway.get_dimension_bindings(
        {inputs.region_object_id},
        principal=principal,
    )
    matching_bindings = [
        binding
        for binding in bindings
        if binding.object_id == inputs.region_object_id
        and binding.object_type == "region"
        and binding.cube_member_id == "sales.region"
        and binding.cube_filter_value == inputs.expected_cube_filter_value
        and _contains(binding.valid_from, binding.valid_to, inputs.valid_on)
    ]
    if len(matching_bindings) != 1:
        raise ValueError("Local Ontology Cube dimension binding was missing or ambiguous")

    metric = await gateway.get_metric_reference("sales.net_revenue", principal=principal)
    if (
        metric.cube_member_id != "sales.net_revenue"
        or metric.certification_status != "certified"
        or not _contains(metric.valid_from, metric.valid_to, inputs.valid_on)
    ):
        raise ValueError("Local Ontology metric was not certified for the acceptance date")

    return LocalReadResult(
        region_object_id=region.object_id,
        campaign_object_id=campaign.object_id,
        link_id=matching_links[0].link_id,
        event_id=matching_events[0].event_id,
        binding_id=matching_bindings[0].binding_id,
        metric_id=metric.metric_id,
    )


async def verify_local_action(
    gateway: OntologyGateway,
    *,
    principal: Principal,
    campaign_object_id: str,
    reason: str,
    idempotency_key: str,
    max_attempts: int = 10,
    delay_seconds: float = 1.0,
    probe_idempotency: bool = False,
) -> CampaignReviewResult:
    campaign_object_id = validate_campaign_review_target(campaign_object_id)
    normalized_reason = reason.strip()
    normalized_key = idempotency_key.strip()
    if not normalized_reason or not normalized_key:
        raise ValueError("reason and idempotency_key must not be blank")
    if max_attempts < 1:
        raise ValueError("max_attempts must be positive")
    if not 0 <= delay_seconds <= 60:
        raise ValueError("delay_seconds must be between 0 and 60")

    operation_id = await gateway.execute_campaign_review(
        campaign_id=campaign_object_id,
        reason=normalized_reason,
        idempotency_key=normalized_key,
        principal=principal,
    )
    if probe_idempotency:
        repeated_operation_id = await gateway.execute_campaign_review(
            campaign_id=campaign_object_id,
            reason=normalized_reason,
            idempotency_key=normalized_key,
            principal=principal,
        )
        if repeated_operation_id != operation_id:
            raise ValueError("Local Ontology idempotency probe returned another operation")

    for attempt in range(max_attempts):
        result = await gateway.get_campaign_review_result(
            idempotency_key=normalized_key,
            principal=principal,
        )
        if result.status == "succeeded":
            if result.external_action_id != operation_id:
                raise ValueError("Local Ontology reconciliation returned another operation")
            return result
        if result.status == "failed":
            raise ValueError("Local Ontology action was definitively rejected")
        if attempt + 1 < max_attempts and delay_seconds:
            await asyncio.sleep(delay_seconds)
    raise TimeoutError("Local Ontology action remained unknown after the acceptance window")


def _contains(valid_from: date, valid_to: date | None, value: date) -> bool:
    return valid_from <= value <= (valid_to or date.max)
