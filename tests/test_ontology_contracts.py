from datetime import date, datetime, timezone
from inspect import signature
from typing import get_args

import pytest
from pydantic import TypeAdapter, ValidationError

from app.ontology.contracts import (
    BusinessObject,
    CampaignEndedEarlyEvent,
    CampaignObject,
    MetricReference,
    OntologyLink,
    ProductCategoryObject,
    RegionObject,
)
from app.ontology.gateway import CampaignReviewResult, OntologyGateway


def test_business_object_discriminator_selects_region_model():
    adapter = TypeAdapter(BusinessObject)

    parsed = adapter.validate_python(
        {
            "object_type": "region",
            "object_id": "region:cn-south",
            "name": "华南",
            "valid_from": "2020-01-01",
            "valid_to": None,
        }
    )

    assert isinstance(parsed, RegionObject)
    assert parsed.object_id == "region:cn-south"


@pytest.mark.parametrize(
    ("model", "payload"),
    [
        (
            RegionObject,
            {
                "object_type": "region",
                "object_id": "region:cn-south",
                "name": "华南",
                "valid_from": "2026-07-31",
                "valid_to": "2026-07-01",
            },
        ),
        (
            ProductCategoryObject,
            {
                "object_type": "product_category",
                "object_id": "category:apparel",
                "name": "服饰",
                "valid_from": "2026-07-31",
                "valid_to": "2026-07-01",
            },
        ),
        (
            CampaignObject,
            {
                "object_type": "campaign",
                "object_id": "campaign:summer-2026",
                "name": "夏季促销",
                "valid_from": "2026-07-31",
                "valid_to": "2026-07-01",
            },
        ),
    ],
)
def test_ontology_objects_reject_reversed_validity(model, payload):
    with pytest.raises(ValidationError, match="valid_to must not precede valid_from"):
        model.model_validate(payload)


def test_link_and_event_require_valid_intervals():
    with pytest.raises(ValidationError):
        OntologyLink(
            link_id="link:campaign-region",
            link_type="campaign_active_in_region",
            source_object_id="campaign:summer-2026",
            target_object_id="region:cn-south",
        )

    with pytest.raises(ValidationError):
        CampaignEndedEarlyEvent(
            event_id="event:campaign-ended-early",
            event_type="campaign_ended_early",
            campaign_id="campaign:summer-2026",
            occurred_at=datetime(2026, 7, 20, 12, 0, tzinfo=timezone.utc),
            planned_end_on=date(2026, 7, 31),
            actual_end_on=date(2026, 7, 20),
        )


def test_contracts_forbid_unknown_fields():
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        RegionObject(
            object_type="region",
            object_id="region:cn-south",
            name="华南",
            valid_from=date(2020, 1, 1),
            valid_to=None,
            secret="must-not-leak",
        )


@pytest.mark.parametrize("forbidden_field", ["formula", "filter", "filters", "sql", "aggregation"])
def test_metric_reference_rejects_copied_cube_semantics(forbidden_field):
    payload = {
        "metric_id": "metric:net-revenue",
        "cube_member_id": "sales.net_revenue",
        "display_name": "销售额",
        "owner": "sales-analytics",
        "certification_status": "certified",
        "valid_from": "2026-01-01",
        "valid_to": None,
        forbidden_field: "forbidden",
    }

    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        MetricReference.model_validate(payload)


def test_metric_reference_only_points_to_the_certified_slice_measure():
    with pytest.raises(ValidationError, match="sales.net_revenue"):
        MetricReference(
            metric_id="metric:orders",
            cube_member_id="sales.order_count",
            display_name="订单数",
            owner="sales-analytics",
            certification_status="certified",
            valid_from=date(2026, 1, 1),
            valid_to=None,
        )


def test_contract_strings_are_trimmed_and_cannot_be_blank():
    metric = MetricReference(
        metric_id="  metric:net-revenue  ",
        cube_member_id="  sales.net_revenue  ",
        display_name="  销售额  ",
        owner="  sales-analytics  ",
        certification_status="certified",
        valid_from=date(2026, 1, 1),
        valid_to=None,
    )

    assert metric.metric_id == "metric:net-revenue"
    assert metric.cube_member_id == "sales.net_revenue"
    assert metric.display_name == "销售额"
    assert metric.owner == "sales-analytics"

    with pytest.raises(ValidationError, match="at least 1 character"):
        RegionObject(
            object_type="region",
            object_id="   ",
            name="华南",
            valid_from=date(2020, 1, 1),
            valid_to=None,
        )


def test_campaign_event_timestamp_must_fall_inside_its_validity_interval():
    with pytest.raises(ValidationError, match="occurred_at must fall within validity interval"):
        CampaignEndedEarlyEvent(
            event_id="event:campaign-ended-early",
            event_type="campaign_ended_early",
            campaign_id="campaign:summer-2026",
            occurred_at=datetime(2026, 7, 20, 12, 0, tzinfo=timezone.utc),
            planned_end_on=date(2026, 7, 31),
            actual_end_on=date(2026, 7, 20),
            valid_from=date(2026, 7, 21),
            valid_to=date(2026, 7, 31),
        )


def test_campaign_event_uses_explicit_asia_shanghai_business_date():
    event = CampaignEndedEarlyEvent(
        event_id="event:campaign-ended-early",
        event_type="campaign_ended_early",
        campaign_id="campaign:summer-2026",
        occurred_at=datetime(2026, 7, 19, 16, 30, tzinfo=timezone.utc),
        planned_end_on=date(2026, 7, 31),
        actual_end_on=date(2026, 7, 20),
        valid_from=date(2026, 7, 20),
        valid_to=date(2026, 7, 20),
    )

    assert event.actual_end_on == date(2026, 7, 20)


def test_gateway_contract_requires_principal_and_exposes_semantic_references():
    read_methods = {
        "search_objects",
        "get_object",
        "list_links",
        "list_events",
        "get_dimension_bindings",
        "get_metric_reference",
    }

    for method_name in read_methods:
        parameters = signature(getattr(OntologyGateway, method_name)).parameters
        assert "principal" in parameters

    execute_parameters = signature(OntologyGateway.execute_campaign_review).parameters
    assert list(execute_parameters) == [
        "self",
        "campaign_id",
        "reason",
        "idempotency_key",
        "principal",
    ]

    reconcile_parameters = signature(OntologyGateway.get_campaign_review_result).parameters
    assert list(reconcile_parameters) == [
        "self",
        "idempotency_key",
        "principal",
    ]


def test_campaign_review_result_requires_success_identifier_only_for_success():
    with pytest.raises(ValidationError, match="external_action_id"):
        CampaignReviewResult(status="succeeded")

    assert CampaignReviewResult(status="failed").external_action_id is None
    assert CampaignReviewResult(status="unknown").external_action_id is None
    assert CampaignReviewResult(status="not_found").external_action_id is None


def test_business_object_union_contains_only_vertical_slice_objects():
    union = get_args(get_args(BusinessObject)[0])

    assert set(union) == {RegionObject, ProductCategoryObject, CampaignObject}
