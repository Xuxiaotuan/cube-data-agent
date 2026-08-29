from datetime import date
from decimal import Decimal

from app.analysis.calculations import contribution, percent_change, top_contributors
from app.analysis.root_cause import build_root_cause_queries, previous_period
from app.cube.contracts import ResolvedPlan


def test_percent_change_handles_zero_baseline():
    assert percent_change("10", "0") is None
    assert percent_change("110", "100") == Decimal("10.0")


def test_contribution_and_top_contributors_are_deterministic():
    assert contribution("25", "100") == Decimal("0.25")
    rows = top_contributors(
        [{"name": "A", "delta": "20"}, {"name": "B", "delta": "80"}],
        "delta",
        "100",
    )
    assert rows[0]["name"] == "B"
    assert rows[0]["contribution"] == Decimal("0.8")


def test_previous_period_keeps_calendar_month_boundaries():
    assert previous_period(date(2026, 7, 1), date(2026, 7, 31)) == (
        date(2026, 6, 1),
        date(2026, 6, 30),
    )


def test_root_cause_preserves_two_month_question_and_compares_previous_two_months():
    plan = ResolvedPlan(
        view="sales",
        measures=["sales.net_revenue"],
        dimensions=["sales.order_date"],
        time_dimension="sales.order_date",
        date_range=(date(2026, 6, 1), date(2026, 7, 31)),
    )
    queries = dict(build_root_cause_queries(plan))
    assert queries["current"].time_dimensions[0].date_range == ["2026-06-01", "2026-07-31"]
    assert queries["previous"].time_dimensions[0].date_range == ["2026-04-01", "2026-05-31"]
    assert queries["current"].dimensions == []


def test_root_cause_queries_use_skill_decomposition_rule():
    plan = ResolvedPlan(
        view="sales",
        measures=["sales.net_revenue"],
        time_dimension="sales.order_date",
        date_range=(date(2026, 7, 1), date(2026, 7, 31)),
    )
    queries = dict(build_root_cause_queries(plan, {
        "measures": ["sales.net_revenue"],
        "breakdowns": ["sales.channel"],
    }))
    assert queries["current"].measures == ["sales.net_revenue"]
    assert "channel_current" in queries
