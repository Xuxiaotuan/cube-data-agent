from datetime import date

import pytest

from app.cube.catalog import SemanticCatalog
from app.cube.contracts import CubeQuery, ResolvedPlan
from app.cube.query import CubeQueryCompiler, CubeQueryValidator, QueryValidationError


def catalog():
    return SemanticCatalog.from_meta({
        "cubes": [{
            "name": "sales",
            "type": "view",
            "measures": [{"name": "sales.net_revenue", "type": "number"}],
            "dimensions": [
                {"name": "sales.order_date", "type": "time", "meta": {"ai_context": {"aliases": ["订单日期"]}}},
                {"name": "sales.region", "type": "string", "meta": {"ai_context": {"aliases": ["地区"]}}},
                {"name": "sales.product_category", "type": "string", "meta": {"ai_context": {"aliases": ["商品类目"]}}},
            ],
        }],
    })


def test_compiler_emits_cube_rest_query():
    plan = ResolvedPlan(
        view="sales",
        measures=["sales.net_revenue"],
        dimensions=["sales.region"],
        time_dimension="sales.order_date",
        date_range=(date(2026, 7, 1), date(2026, 7, 31)),
    )
    query = CubeQueryCompiler().compile(plan)
    assert query.model_dump(by_alias=True)["timeDimensions"][0]["dateRange"] == ["2026-07-01", "2026-07-31"]


def test_catalog_resolves_di_qu_to_region():
    assert catalog().resolve_concept("sales", "地区", "dimension") == "sales.region"


def test_catalog_resolves_inventory_snapshot_synonym():
    inventory = SemanticCatalog.from_meta({"cubes": [{
        "name": "inventory", "type": "view",
        "measures": [{"name": "inventory.stock_available", "meta": {"ai_context": {"aliases": ["可用库存"]}}}],
        "dimensions": [{"name": "inventory.snapshot_date", "meta": {"ai_context": {"aliases": ["快照日期"]}}}],
    }]})
    assert inventory.resolve_concept("inventory", "快照日期", "dimension") == "inventory.snapshot_date"


def test_catalog_rejects_mixing_end_of_period_snapshot_and_additive_measures():
    semantic = SemanticCatalog.from_meta({
        "cubes": [{
            "name": "inventory",
            "type": "view",
            "measures": [
                {
                    "name": "inventory.stock_available",
                    "meta": {"ai_context": {"time_aggregation": "end_of_period"}},
                },
                {"name": "inventory.receipts"},
            ],
            "dimensions": [],
        }],
    })

    with pytest.raises(ValueError, match="end-of-period snapshot"):
        semantic.date_range_for_measures(
            "inventory",
            ["inventory.stock_available", "inventory.receipts"],
            (date(2026, 7, 1), date(2026, 7, 31)),
        )


def test_catalog_resolves_product_category_synonym():
    assert catalog().resolve_concept("sales", "商品类目", "dimension") == "sales.product_category"


def test_catalog_resolves_order_date_synonym():
    assert catalog().resolve_concept("sales", "订单日期", "dimension") == "sales.order_date"


def test_catalog_resolves_member_alias_from_cube_ai_context():
    semantic = SemanticCatalog.from_meta({
        "cubes": [{
            "name": "sales", "type": "view",
            "measures": [{
                "name": "sales.net_revenue",
                "meta": {"ai_context": {"use_when": ["毛利额", "经营收入"]}},
            }],
            "dimensions": [],
        }],
    })
    assert semantic.resolve_concept("sales", "毛利额", "measure") == "sales.net_revenue"


def test_catalog_resolves_precise_measure_name_from_cube_ai_context():
    semantic = SemanticCatalog.from_meta({
        "cubes": [{
            "name": "sales", "type": "view",
            "measures": [{
                "name": "sales.net_revenue",
                "meta": {"ai_context": {"use_when": ["销售额", "净销售额"]}},
            }],
            "dimensions": [],
        }],
    })

    assert semantic.resolve_concept("sales", "净销售额", "measure") == "sales.net_revenue"


def test_catalog_resolves_member_description_returned_by_planner():
    semantic = SemanticCatalog.from_meta({
        "cubes": [{
            "name": "inventory",
            "type": "view",
            "measures": [{
                "name": "inventory.stock_available",
                "description": "可用库存量",
            }],
            "dimensions": [],
        }],
    })

    assert (
        semantic.resolve_concept("inventory", "可用库存量", "measure")
        == "inventory.stock_available"
    )


def test_catalog_does_not_use_python_business_alias_fallback():
    semantic = SemanticCatalog.from_meta({
        "cubes": [{
            "name": "sales",
            "type": "view",
            "measures": [{"name": "sales.net_revenue"}],
            "dimensions": [],
        }],
    })
    with pytest.raises(KeyError, match="unknown measure member"):
        semantic.resolve_concept("sales", "销售额", "measure")


def test_catalog_keeps_aliases_for_multiple_members_in_one_view():
    semantic = SemanticCatalog.from_meta({
        "cubes": [{
            "name": "sales",
            "type": "view",
            "measures": [
                {"name": "sales.net_revenue", "meta": {"ai_context": {"aliases": ["销售额"]}}},
                {"name": "sales.order_count", "meta": {"ai_context": {"aliases": ["订单量"]}}},
            ],
            "dimensions": [],
        }],
    })
    assert semantic.resolve_concept("sales", "销售额", "measure") == "sales.net_revenue"
    assert semantic.resolve_concept("sales", "订单量", "measure") == "sales.order_count"


def test_catalog_rejects_ambiguous_member_aliases():
    with pytest.raises(ValueError, match="ambiguous semantic alias"):
        SemanticCatalog.from_meta({
            "cubes": [{
                "name": "sales",
                "type": "view",
                "measures": [
                    {"name": "sales.net_revenue", "meta": {"ai_context": {"aliases": ["收入"]}}},
                    {"name": "sales.order_count", "meta": {"ai_context": {"aliases": ["收入"]}}},
                ],
                "dimensions": [],
            }],
        })


def test_catalog_resolves_view_alias_from_cube_ai_context():
    semantic = SemanticCatalog.from_meta({
        "cubes": [{
            "name": "sales", "type": "view",
            "meta": {"ai_context": {"aliases": ["经营销售"]}},
            "measures": [],
            "dimensions": [],
        }],
    })
    assert semantic.resolve_view("经营销售") == "sales"


def test_validator_rejects_unknown_member():
    validator = CubeQueryValidator(catalog(), {"sales"})
    query = CubeQuery(measures=["sales.unknown"])
    with pytest.raises(QueryValidationError, match="member does not exist"):
        validator.validate(query)


def test_validator_rejects_non_allowed_view():
    validator = CubeQueryValidator(catalog(), {"inventory"})
    query = CubeQuery(measures=["sales.net_revenue"])
    with pytest.raises(QueryValidationError, match="non-allowed view"):
        validator.validate(query)


def test_validator_rejects_large_date_range():
    validator = CubeQueryValidator(catalog(), {"sales"})
    query = CubeQuery(
        measures=["sales.net_revenue"],
        timeDimensions=[{"dimension": "sales.order_date", "dateRange": ["2020-01-01", "2023-01-01"]}],
    )
    with pytest.raises(QueryValidationError, match="exceeds 2 years"):
        validator.validate(query)


def test_validator_rejects_high_cardinality_dimension():
    meta = {"cubes": [{
        "name": "sales", "type": "view",
        "measures": [{"name": "sales.net_revenue"}],
        "dimensions": [{"name": "sales.product_name", "type": "string"}],
    }]}
    validator = CubeQueryValidator(SemanticCatalog.from_meta(meta), {"sales"})
    with pytest.raises(QueryValidationError, match="high-cardinality"):
        validator.validate(CubeQuery(measures=["sales.net_revenue"], dimensions=["sales.product_name"]))


def test_validator_rejects_unknown_time_dimension_and_order_member():
    validator = CubeQueryValidator(catalog(), {"sales"})
    with pytest.raises(QueryValidationError, match="member does not exist"):
        validator.validate(CubeQuery(
            measures=["sales.net_revenue"],
            timeDimensions=[{"dimension": "sales.unknown", "dateRange": ["2026-07-01", "2026-07-31"]}],
        ))
    with pytest.raises(QueryValidationError, match="member does not exist"):
        validator.validate(CubeQuery(
            measures=["sales.net_revenue"],
            order=[("sales.unknown", "desc")],
        ))


def test_validator_enforces_cube_forbidden_dimension_policy():
    semantic = SemanticCatalog.from_meta({
        "cubes": [{
            "name": "sales", "type": "view",
            "meta": {"ai_context": {"forbidden_dimensions": ["sales.region"]}},
            "measures": [{"name": "sales.net_revenue"}],
            "dimensions": [{"name": "sales.region", "type": "string"}],
        }],
    })
    with pytest.raises(QueryValidationError, match="forbidden dimension"):
        CubeQueryValidator(semantic, {"sales"}).validate(
            CubeQuery(measures=["sales.net_revenue"], dimensions=["sales.region"])
        )


def test_validator_requires_time_range_from_cube_ai_context():
    semantic = SemanticCatalog.from_meta({
        "cubes": [{
            "name": "sales",
            "type": "view",
            "meta": {"ai_context": {"required_time_range": True}},
            "measures": [{"name": "sales.net_revenue"}],
            "dimensions": [{"name": "sales.order_date", "type": "time"}],
        }],
    })

    with pytest.raises(QueryValidationError, match="time range is required"):
        CubeQueryValidator(semantic, {"sales"}).validate(
            CubeQuery(measures=["sales.net_revenue"])
        )


def test_time_range_must_belong_to_the_view_that_requires_it():
    semantic = SemanticCatalog.from_meta({
        "cubes": [
            {
                "name": "sales",
                "type": "view",
                "meta": {"ai_context": {"required_time_range": True}},
                "measures": [{"name": "sales.net_revenue"}],
                "dimensions": [{"name": "sales.order_date", "type": "time"}],
            },
            {
                "name": "inventory",
                "type": "view",
                "measures": [],
                "dimensions": [{"name": "inventory.snapshot_date", "type": "time"}],
            },
        ],
    })

    with pytest.raises(QueryValidationError, match="time range is required"):
        CubeQueryValidator(semantic, {"sales", "inventory"}).validate(
            CubeQuery(
                measures=["sales.net_revenue"],
                timeDimensions=[{
                    "dimension": "inventory.snapshot_date",
                    "dateRange": ["2026-07-01", "2026-07-31"],
                }],
            )
        )


def test_validator_rejects_granularity_not_allowed_by_cube_ai_context():
    semantic = SemanticCatalog.from_meta({
        "cubes": [{
            "name": "inventory",
            "type": "view",
            "meta": {"ai_context": {"allowed_granularities": ["day", "week", "month"]}},
            "measures": [{"name": "inventory.stock_available"}],
            "dimensions": [{"name": "inventory.snapshot_date", "type": "time"}],
        }],
    })

    with pytest.raises(QueryValidationError, match="granularity is not allowed"):
        CubeQueryValidator(semantic, {"inventory"}).validate(
            CubeQuery(
                measures=["inventory.stock_available"],
                timeDimensions=[{
                    "dimension": "inventory.snapshot_date",
                    "dateRange": ["2026-01-01", "2026-03-31"],
                    "granularity": "quarter",
                }],
            )
        )


def test_validator_rejects_member_marked_non_selectable_in_cube_ai_context():
    semantic = SemanticCatalog.from_meta({
        "cubes": [{
            "name": "sales",
            "type": "view",
            "measures": [{
                "name": "sales.internal_margin",
                "meta": {"ai_context": {"agent_policy": {"selectable": False}}},
            }],
            "dimensions": [],
        }],
    })

    with pytest.raises(QueryValidationError, match="member is not selectable"):
        CubeQueryValidator(semantic, {"sales"}).validate(
            CubeQuery(measures=["sales.internal_margin"])
        )
