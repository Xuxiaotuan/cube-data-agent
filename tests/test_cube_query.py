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
                {"name": "sales.order_date", "type": "time"},
                {"name": "sales.region", "type": "string"},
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
