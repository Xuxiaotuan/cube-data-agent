import pytest

from app.presentation import AnswerCard


def make_card(query, rows, context=None):
    return AnswerCard.from_state({
        "cube_queries": [{"name": "main", "query": query}],
        "evidence_pack": {
            "semantic_context": context or {},
            "result_sets": [{"query_id": "main", "rows": rows}],
        },
    })


def test_week_axis_ignores_constant_region_and_preserves_original_row_sources():
    card = make_card(
        {"measures": ["sales.net_revenue"], "dimensions": ["sales.region"],
         "timeDimensions": [{"dimension": "sales.order_date", "granularity": "week"}]},
        [{"sales.region": "华南", "sales.order_date.week": "2026-07-06T00:00:00.000",
          "sales.net_revenue": "48020"},
         {"sales.region": "华南", "sales.order_date.week": "2026-06-29T00:00:00.000",
          "sales.net_revenue": "31180"}],
    )
    chart = card.visualizations[0]
    assert chart.dimension == "sales.order_date.week"
    assert chart.type == "line"
    assert chart.granularity == "week"
    assert chart.data[0][chart.measure] == "31180"
    assert chart.row_source_refs == ["cube:main:row:1", "cube:main:row:0"]
    assert card.tables[0].data[0][chart.measure] == "48020"


def test_requested_measure_is_not_first_numeric_column():
    card = make_card(
        {"measures": ["finance.margin"], "dimensions": ["finance.team"]},
        [{"id": 1, "finance.team": "A", "finance.margin": .2},
         {"id": 2, "finance.team": "B", "finance.margin": .3}],
    )
    assert card.visualizations[0].measure == "finance.margin"
    assert "pie" not in card.visualizations[0].allowed_types


@pytest.mark.parametrize("rows", [
    [{"d": "a", "m": "NaN"}, {"d": "b", "m": 1}],
    [{"d": "a", "m": None}, {"d": "b", "m": 1}],
    [{"d": "a", "m": 1}, {"d": "a", "m": 2}],
])
def test_ambiguous_or_invalid_series_remains_table_only(rows):
    card = make_card({"measures": ["m"], "dimensions": ["d"]}, rows)
    assert card.visualizations == []
    assert card.tables[0].data == rows


def test_unknown_columns_do_not_become_a_chart():
    card = make_card({}, [{"name": "a", "value": 1}, {"name": "b", "value": 2}])
    assert card.visualizations == []


def test_pie_requires_explicit_additivity_and_propagates_unit():
    card = make_card({"measures": ["m"], "dimensions": ["d"]},
                     [{"d": "a", "m": 10}, {"d": "b", "m": 20}],
                     {"measure": "m", "additive": True, "unit": "元"})
    assert card.visualizations[0].allowed_types == ["bar", "pie"]
    assert card.visualizations[0].unit == "元"


def test_metric_metadata_cannot_leak_from_another_measure():
    card = make_card({"measures": ["ratio"], "dimensions": ["d"]},
                     [{"d": "a", "ratio": .2}, {"d": "b", "ratio": .3}],
                     {"measure": "revenue", "additive": True, "unit": "元"})
    assert card.visualizations[0].unit is None
    assert card.visualizations[0].allowed_types == ["bar"]


def test_each_result_keeps_its_table_even_when_first_result_has_chart():
    card = AnswerCard.from_state({
        "cube_queries": [{"name": "a", "query": {"measures": ["m"], "dimensions": ["d"]}}],
        "evidence_pack": {"result_sets": [
            {"query_id": "a", "rows": [{"d": "a", "m": 1}, {"d": "b", "m": 2}]},
            {"query_id": "b", "rows": [{"note": "second result"}]},
        ]},
    })
    assert len(card.tables) == 2
