from __future__ import annotations

from datetime import date, timedelta

from app.cube.contracts import CubeQuery, ResolvedPlan
from app.cube.query import CubeQueryCompiler


def previous_period(start: date, end: date) -> tuple[date, date]:
    previous_end = start - timedelta(days=1)
    if start.day == 1:
        return previous_end.replace(day=1), previous_end
    days = (end - start).days + 1
    return previous_end - timedelta(days=days - 1), previous_end


def build_root_cause_queries(plan: ResolvedPlan) -> list[tuple[str, CubeQuery]]:
    if plan.date_range is None or plan.time_dimension is None:
        raise ValueError("root cause analysis requires a date range and time dimension")
    current_start, current_end = plan.date_range
    if (current_start.year, current_start.month) != (current_end.year, current_end.month):
        current_start = current_end.replace(day=1)
    previous_start, previous_end = previous_period(current_start, current_end)
    measures = [
        "sales.net_revenue",
        "sales.order_count",
        "sales.average_order_value",
    ]
    queries: list[tuple[str, CubeQuery]] = []
    compiler = CubeQueryCompiler()
    for label, date_range in (("current", (current_start, current_end)), ("previous", (previous_start, previous_end))):
        query_plan = plan.model_copy(update={"measures": measures, "dimensions": [], "date_range": date_range})
        queries.append((label, compiler.compile(query_plan)))
    for name, dimension in (("category", "sales.product_category"), ("channel", "sales.channel")):
        for period_name, date_range in (("current", (current_start, current_end)), ("previous", (previous_start, previous_end))):
            query_plan = plan.model_copy(update={
                "measures": ["sales.net_revenue"],
                "dimensions": [dimension],
                "date_range": date_range,
            })
            queries.append((f"{name}_{period_name}", compiler.compile(query_plan)))
    return queries
