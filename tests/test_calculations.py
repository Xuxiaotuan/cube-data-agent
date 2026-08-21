from datetime import date
from decimal import Decimal

from app.analysis.calculations import contribution, percent_change, top_contributors
from app.analysis.root_cause import previous_period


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
