from datetime import date
from decimal import Decimal

from app.analysis.root_cause import (
    build_root_cause_query_specs,
    calculate_driver_contributions,
)
from app.cube.contracts import ResolvedPlan


def sales_plan():
    return ResolvedPlan(
        view="sales",
        measures=["sales.net_revenue"],
        time_dimension="sales.order_date",
        date_range=(date(2026, 7, 1), date(2026, 7, 31)),
    )


def test_root_cause_recipe_builds_query_specs_for_configured_region():
    specs = build_root_cause_query_specs(sales_plan(), {
        "measures": ["sales.net_revenue"],
        "breakdowns": ["sales.region"],
    })
    region_specs = [spec for spec in specs if spec.breakdown_member == "sales.region"]
    assert {spec.period for spec in region_specs} == {"current", "previous"}
    assert {spec.breakdown_id for spec in region_specs} == {"region"}


def test_root_cause_period_queries_force_month_granularity():
    plan = sales_plan().model_copy(update={"granularity": "day"})
    specs = build_root_cause_query_specs(plan)
    baseline = [spec for spec in specs if spec.role == "baseline"]
    assert all(spec.query.time_dimensions[0].granularity == "month" for spec in baseline)


def test_driver_contributions_include_previous_only_members():
    rows = calculate_driver_contributions(
        current_rows=[{"sales.region": "华东", "sales.net_revenue": "110"}],
        previous_rows=[
            {"sales.region": "华东", "sales.net_revenue": "100"},
            {"sales.region": "华南", "sales.net_revenue": "50"},
        ],
        member_key="sales.region",
        measure_key="sales.net_revenue",
        total_delta=Decimal("-40"),
    )
    by_member = {row["member"]: row for row in rows}
    assert by_member["华南"]["delta"] == Decimal("-50")


def test_driver_selection_applies_min_abs_contribution_and_top_k():
    rows = calculate_driver_contributions(
        current_rows=[
            {"sales.region": "A", "sales.net_revenue": "70"},
            {"sales.region": "B", "sales.net_revenue": "25"},
            {"sales.region": "C", "sales.net_revenue": "5"},
        ],
        previous_rows=[
            {"sales.region": "A", "sales.net_revenue": "100"},
            {"sales.region": "B", "sales.net_revenue": "20"},
            {"sales.region": "C", "sales.net_revenue": "0"},
        ],
        member_key="sales.region",
        measure_key="sales.net_revenue",
        total_delta=Decimal("-20"),
        driver_selection={"top_k": 1, "min_abs_contribution": 0.1},
    )
    assert [row["member"] for row in rows] == ["A"]
