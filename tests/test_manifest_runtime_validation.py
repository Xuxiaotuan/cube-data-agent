from __future__ import annotations

import pytest

from app.ontology.manifest import load_bundled_semantic_manifest
from app.ontology.manifest_validation import ManifestRuntimeValidator


@pytest.fixture(scope="module")
def validator() -> ManifestRuntimeValidator:
    return ManifestRuntimeValidator(load_bundled_semantic_manifest())


def test_generic_object_validation_uses_manifest_properties(validator):
    validated = validator.validate_object(
        "sales_channel",
        {"sales_channel_id": "online", "name": "线上"},
    )

    assert validated == {"sales_channel_id": "online", "name": "线上"}
    with pytest.raises(ValueError, match="unknown properties"):
        validator.validate_object(
            "sales_channel",
            {"sales_channel_id": "online", "name": "线上", "sql": "select 1"},
        )


def test_generic_relation_validation_enforces_declared_endpoints(validator):
    validator.validate_relation(
        "campaign_uses_sales_channel",
        source_object_type_id="campaign",
        target_object_type_id="sales_channel",
        properties={},
    )

    with pytest.raises(ValueError, match="endpoints"):
        validator.validate_relation(
            "campaign_uses_sales_channel",
            source_object_type_id="sales_channel",
            target_object_type_id="campaign",
            properties={},
        )


def test_generic_event_validation_enforces_subject_and_required_properties(validator):
    validator.validate_event(
        "campaign_ended_early",
        subject_object_type_id="campaign",
        properties={
            "occurred_at": "2026-07-20T04:00:00Z",
            "planned_end_on": "2026-07-31",
            "actual_end_on": "2026-07-20",
        },
    )

    with pytest.raises(ValueError, match="missing required"):
        validator.validate_event(
            "campaign_ended_early",
            subject_object_type_id="campaign",
            properties={"occurred_at": "2026-07-20T04:00:00Z"},
        )


def test_action_permission_includes_declared_capability_dependencies(validator):
    validator.require_action("campaign_review", "campaign_review_proposal")

    with pytest.raises(ValueError, match="does not allow action"):
        validator.require_action("sales_lookup", "campaign_review_proposal")
