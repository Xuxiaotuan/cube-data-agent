from pathlib import Path

import pytest

from app.agent.skills import SkillRegistry
from app.cube.catalog import SemanticCatalog
from app.cube.contracts import AnalysisPlan


def test_registry_loads_skill_metadata_and_patterns():
    registry = SkillRegistry.from_directory(Path("skills"))
    skill = registry.get("sales_analytics")
    assert "sales" in skill.allowed_views
    assert "metric_lookup" in skill.supported_intents
    assert "metric_lookup" in skill.patterns
    assert skill.version == "0.2.0"
    assert skill.executor_type == "generic_query"
    assert "不直接查询" in skill.instructions


def test_registry_exposes_allowed_views_from_skill_configuration():
    registry = SkillRegistry.from_directory(Path("skills"))
    assert registry.allowed_views() == {"inventory", "sales"}


def test_registry_selects_inventory_skill_from_plan():
    registry = SkillRegistry.from_directory(Path("skills"))
    plan = AnalysisPlan(subject="inventory", intent="metric_lookup", metric_concept="可用库存")
    assert registry.select(plan).name == "inventory_analytics"


def test_registry_rejects_intent_not_supported_by_skill():
    registry = SkillRegistry.from_directory(Path("skills"))
    plan = AnalysisPlan(subject="inventory", intent="root_cause", metric_concept="可用库存")
    with pytest.raises(ValueError, match="does not support intent"):
        registry.validate_plan("inventory_analytics", plan)


def test_registry_rejects_too_many_dimensions_for_skill():
    registry = SkillRegistry.from_directory(Path("skills"))
    plan = AnalysisPlan(
        subject="sales",
        intent="breakdown",
        metric_concept="销售额",
        dimension_concepts=["区域", "渠道", "类目"],
    )
    with pytest.raises(ValueError, match="maximum dimensions"):
        registry.validate_plan("sales_analytics", plan)


def test_registry_validates_defaults_against_cube_catalog():
    registry = SkillRegistry.from_directory(Path("skills"))
    catalog = SemanticCatalog.from_meta({"cubes": [{
        "name": "sales", "type": "view",
        "measures": [{"name": "sales.net_revenue"}],
        "dimensions": [{"name": "sales.order_date"}],
    }]})
    registry.validate_against_catalog(catalog, {"sales"})


def test_registry_rejects_skill_intent_not_allowed_by_cube_ai_context():
    registry = SkillRegistry.from_directory(Path("skills"))
    catalog = SemanticCatalog.from_meta({"cubes": [{
        "name": "sales",
        "type": "view",
        "meta": {"ai_context": {"supported_intents": ["metric_lookup"]}},
        "measures": [{"name": "sales.net_revenue"}],
        "dimensions": [{"name": "sales.order_date"}],
    }]})

    with pytest.raises(ValueError, match="Cube does not allow intent"):
        registry.validate_against_catalog(catalog, {"sales"})


def test_registry_rejects_default_measure_that_disagrees_with_cube_ai_context():
    registry = SkillRegistry.from_directory(Path("skills"))
    catalog = SemanticCatalog.from_meta({"cubes": [{
        "name": "sales",
        "type": "view",
        "meta": {"ai_context": {
            "default_measure": "sales.gross_revenue",
            "default_time_dimension": "sales.order_date",
        }},
        "measures": [
            {"name": "sales.net_revenue"},
            {"name": "sales.gross_revenue"},
        ],
        "dimensions": [{"name": "sales.order_date"}],
    }]})

    with pytest.raises(ValueError, match="default measure disagrees with Cube"):
        registry.validate_against_catalog(catalog, {"sales"})
