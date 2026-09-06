from __future__ import annotations

import pytest

from app.cube.catalog import SemanticCatalog
from app.ontology.manifest import (
    SemanticManifest,
    load_bundled_semantic_manifest,
    semantic_manifest_content_hash,
    semantic_manifest_document,
    validate_manifest_cube_contract,
)


def cube_catalog(*, updates: dict | None = None) -> SemanticCatalog:
    view = {
        "name": "sales",
        "type": "view",
        "meta": {
            "ai_context": {
                "default_measure": "sales.net_revenue",
                "default_time_dimension": "sales.order_date",
                "required_time_range": True,
                "allowed_granularities": ["day", "week", "month", "quarter", "year"],
                "preferred_dimensions": [
                    "sales.region",
                    "sales.channel",
                    "sales.product_category",
                ],
                "forbidden_dimensions": ["sales.product_name"],
                "supported_intents": [
                    "metric_lookup",
                    "trend",
                    "breakdown",
                    "period_comparison",
                    "root_cause",
                ],
            }
        },
        "measures": [
            {
                "name": "sales.net_revenue",
                "type": "number",
                "meta": {
                    "ai_context": {
                        "constraints": {
                            "aggregation": "sum",
                            "currency": "CNY",
                            "required_filter": "order_status = completed",
                            "timezone": "Asia/Shanghai",
                        }
                    }
                },
            },
            {
                "name": "sales.order_count",
                "type": "number",
                "meta": {
                    "ai_context": {
                        "constraints": {
                            "aggregation": "count_distinct",
                            "required_filter": "order_status = completed",
                        }
                    }
                },
            },
            {
                "name": "sales.average_order_value",
                "type": "number",
                "meta": {"ai_context": {}},
            },
        ],
        "dimensions": [
            {"name": "sales.order_date", "type": "time"},
            {"name": "sales.region", "type": "string"},
            {"name": "sales.channel", "type": "string"},
            {"name": "sales.product_category", "type": "string"},
            {"name": "sales.product_name", "type": "string"},
        ],
    }
    if updates:
        view.update(updates)
    return SemanticCatalog.from_meta({"version": "cube-v1", "cubes": [view]})


def changed_manifest(mutator) -> SemanticManifest:
    payload = semantic_manifest_document(load_bundled_semantic_manifest())
    mutator(payload)
    payload["content_hash"] = semantic_manifest_content_hash(payload)
    return SemanticManifest.model_validate(payload)


def test_bundled_manifest_matches_every_cube_member_kind_type_and_view_constraint():
    validate_manifest_cube_contract(load_bundled_semantic_manifest(), cube_catalog())


@pytest.mark.parametrize(
    ("mutator", "message"),
    [
        (
            lambda payload: payload["cube_semantics"]["measures"][2].update(
                {"cube_member_id": "sales.missing"}
            ),
            "unknown Cube measure: sales.missing",
        ),
        (
            lambda payload: (
                payload["cube_semantics"]["dimensions"][4].update(
                    {"cube_member_id": "sales.net_revenue"}
                ),
                payload["cube_semantics"]["constraints"].update(
                    {"forbidden_dimensions": ["sales.net_revenue"]}
                ),
            ),
            "Cube dimension has wrong kind: sales.net_revenue",
        ),
        (
            lambda payload: payload["cube_semantics"]["dimensions"][1].update(
                {"data_type": "boolean"}
            ),
            "Cube dimension type mismatch: sales.region",
        ),
        (
            lambda payload: payload["cube_semantics"]["constraints"].update(
                {"default_measure": "sales.order_count"}
            ),
            "Cube constraint mismatch: default_measure",
        ),
    ],
)
def test_manifest_cube_validation_rejects_member_and_constraint_drift(mutator, message):
    manifest = changed_manifest(mutator)

    with pytest.raises(ValueError, match=message):
        validate_manifest_cube_contract(manifest, cube_catalog())


def test_manifest_cube_validation_requires_declared_types_for_every_member():
    manifest = changed_manifest(
        lambda payload: payload["cube_semantics"]["measures"][0].pop("aggregation")
    )

    with pytest.raises(
        ValueError,
        match="Cube measure aggregation is required: sales.net_revenue",
    ):
        validate_manifest_cube_contract(manifest, cube_catalog())


def test_manifest_cube_validation_requires_measure_data_type_separately_from_aggregation():
    manifest = changed_manifest(
        lambda payload: payload["cube_semantics"]["measures"][0].pop("data_type")
    )

    with pytest.raises(ValueError, match="Cube measure data type is required: sales.net_revenue"):
        validate_manifest_cube_contract(manifest, cube_catalog())


def test_manifest_cube_validation_rejects_measure_constraint_drift():
    manifest = changed_manifest(
        lambda payload: payload["cube_semantics"]["measures"][0].update(
            {"required_filter": "order_status = pending"}
        )
    )

    with pytest.raises(
        ValueError,
        match="Cube measure required_filter mismatch: sales.net_revenue",
    ):
        validate_manifest_cube_contract(manifest, cube_catalog())


def test_manifest_cube_validation_rejects_non_time_default_dimension():
    manifest = changed_manifest(
        lambda payload: payload["cube_semantics"]["dimensions"][0].update(
            {"data_type": "string"}
        )
    )
    catalog = cube_catalog(
        updates={
            "dimensions": [
                {"name": "sales.order_date", "type": "string"},
                {"name": "sales.region", "type": "string"},
                {"name": "sales.channel", "type": "string"},
                {"name": "sales.product_category", "type": "string"},
                {"name": "sales.product_name", "type": "string"},
            ]
        }
    )

    with pytest.raises(ValueError, match="default_time_dimension must be a Cube time dimension"):
        validate_manifest_cube_contract(manifest, catalog)
