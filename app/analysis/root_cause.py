from __future__ import annotations

from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from app.analysis.calculations import contribution, decimal
from app.cube.contracts import AnalysisQuerySpec, CubeQuery, ResolvedPlan
from app.cube.query import CubeQueryCompiler


def previous_period(start: date, end: date) -> tuple[date, date]:
    previous_end = start - timedelta(days=1)
    if start.day == 1 and end.day == monthrange(end.year, end.month)[1]:
        month_count = (end.year - start.year) * 12 + end.month - start.month + 1
        previous_start_month = start.year * 12 + start.month - 1 - month_count
        previous_start = date(
            previous_start_month // 12,
            previous_start_month % 12 + 1,
            1,
        )
        return previous_start, previous_end
    days = (end - start).days + 1
    return previous_end - timedelta(days=days - 1), previous_end


def build_root_cause_queries(
    plan: ResolvedPlan,
    decomposition_rule: dict[str, Any] | None = None,
) -> list[tuple[str, CubeQuery]]:
    return [(spec.query_id, spec.query) for spec in build_root_cause_query_specs(plan, decomposition_rule)]


def build_root_cause_query_specs(
    plan: ResolvedPlan,
    decomposition_rule: dict[str, Any] | None = None,
) -> list[AnalysisQuerySpec]:
    if plan.date_range is None or plan.time_dimension is None:
        raise ValueError("root cause analysis requires a date range and time dimension")
    current_start, current_end = plan.date_range
    previous_start, previous_end = previous_period(current_start, current_end)
    rule = decomposition_rule or {}
    configured_measures = rule.get("measures") or plan.measures
    primary_measure = rule.get("primary_measure") or (configured_measures[0] if configured_measures else None)
    if not primary_measure:
        raise ValueError("root cause analysis requires a primary measure")
    measures = configured_measures or [primary_measure]
    breakdowns = rule.get("breakdowns") or []
    specs: list[AnalysisQuerySpec] = []
    compiler = CubeQueryCompiler()
    for label, date_range in (("current", (current_start, current_end)), ("previous", (previous_start, previous_end))):
        query_plan = plan.model_copy(update={
            "measures": measures,
            "dimensions": [],
            "date_range": date_range,
            "granularity": None,
        })
        specs.append(AnalysisQuerySpec(
            query_id=label,
            role="baseline",
            period=label,
            measure=measures[0],
            query=compiler.compile(query_plan),
        ))
    for breakdown in breakdowns:
        if isinstance(breakdown, dict):
            dimension = breakdown["member"]
            breakdown_id = breakdown.get("id") or dimension.rsplit(".", 1)[-1]
        else:
            dimension = breakdown
            breakdown_id = dimension.rsplit(".", 1)[-1].replace("product_", "")
        for period_name, date_range in (("current", (current_start, current_end)), ("previous", (previous_start, previous_end))):
            query_plan = plan.model_copy(update={
                "measures": [primary_measure],
                "dimensions": [dimension],
                "date_range": date_range,
                "granularity": None,
            })
            specs.append(AnalysisQuerySpec(
                query_id=f"{breakdown_id}_{period_name}",
                role="breakdown",
                period=period_name,
                measure=primary_measure,
                breakdown_id=breakdown_id,
                breakdown_member=dimension,
                query=compiler.compile(query_plan),
            ))
    return specs


def calculate_driver_contributions(
    *,
    current_rows: list[dict[str, Any]],
    previous_rows: list[dict[str, Any]],
    member_key: str,
    measure_key: str,
    total_delta: object,
    driver_selection: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Calculate drivers over the union of current and previous members."""
    current_by_member = {row.get(member_key): row for row in current_rows}
    previous_by_member = {row.get(member_key): row for row in previous_rows}
    rows: list[dict[str, Any]] = []
    for member in set(current_by_member) | set(previous_by_member):
        current_value = decimal(current_by_member.get(member, {}).get(measure_key, "0"))
        previous_value = decimal(previous_by_member.get(member, {}).get(measure_key, "0"))
        delta = current_value - previous_value
        rows.append({
            "member": member,
            "delta": delta,
            "contribution": contribution(delta, total_delta),
        })
    rows.sort(key=lambda row: abs(row["contribution"] or Decimal(0)), reverse=True)
    selection = driver_selection or {}
    minimum = Decimal(str(selection.get("min_abs_contribution", 0)))
    rows = [row for row in rows if abs(row["contribution"] or Decimal(0)) >= minimum]
    top_k = selection.get("top_k")
    coverage = selection.get("cumulative_coverage")
    if coverage is not None:
        target = Decimal(str(coverage))
        selected: list[dict[str, Any]] = []
        total_abs = sum((abs(row["contribution"] or Decimal(0)) for row in rows), Decimal(0))
        running = Decimal(0)
        for row in rows:
            if top_k is not None and len(selected) >= int(top_k):
                break
            selected.append(row)
            running += abs(row["contribution"] or Decimal(0))
            if total_abs == 0 or running / total_abs >= target:
                break
        rows = selected
    elif top_k is not None:
        rows = rows[: int(top_k)]
    return rows
