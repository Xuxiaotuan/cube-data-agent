from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from app.cube.contracts import CubeQuery, ResolvedPlan
from app.cube.query import CubeQueryCompiler


def previous_period(start: date, end: date) -> tuple[date, date]:
    previous_end = start - timedelta(days=1)
    if start.day == 1:
        return previous_end.replace(day=1), previous_end
    days = (end - start).days + 1
    return previous_end - timedelta(days=days - 1), previous_end


def build_root_cause_queries(
    plan: ResolvedPlan,
    decomposition_rule: dict[str, Any] | None = None,
) -> list[tuple[str, CubeQuery]]:
    if plan.date_range is None or plan.time_dimension is None:
        raise ValueError("root cause analysis requires a date range and time dimension")
    current_start, current_end = plan.date_range
    if (current_start.year, current_start.month) != (current_end.year, current_end.month):
        current_start = current_end.replace(day=1)
    previous_start, previous_end = previous_period(current_start, current_end)
    rule = decomposition_rule or {}
    measures = rule.get("measures") or [
        "sales.net_revenue", "sales.order_count", "sales.average_order_value"
    ]
    breakdowns = rule.get("breakdowns") or ["sales.product_category", "sales.channel"]
    queries: list[tuple[str, CubeQuery]] = []
    compiler = CubeQueryCompiler()
    for label, date_range in (("current", (current_start, current_end)), ("previous", (previous_start, previous_end))):
        query_plan = plan.model_copy(update={"measures": measures, "dimensions": [], "date_range": date_range})
        queries.append((label, compiler.compile(query_plan)))
    for dimension in breakdowns:
        name = dimension.rsplit(".", 1)[-1].replace("product_", "")
        for period_name, date_range in (("current", (current_start, current_end)), ("previous", (previous_start, previous_end))):
            query_plan = plan.model_copy(update={
                "measures": ["sales.net_revenue"],
                "dimensions": [dimension],
                "date_range": date_range,
            })
            queries.append((f"{name}_{period_name}", compiler.compile(query_plan)))
    return queries
