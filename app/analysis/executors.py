from __future__ import annotations

from collections.abc import Callable
from typing import Any

from app.analysis.calculations import decimal, percent_change
from app.analysis.root_cause import calculate_driver_contributions
from app.cube.contracts import ResultEvidence

Executor = Callable[[dict[str, Any]], dict[str, Any]]


def _intent(state: dict[str, Any]) -> str:
    plan = state.get("analysis_plan")
    return plan.get("intent") if isinstance(plan, dict) else plan.intent


def _generic_query(state: dict[str, Any]) -> dict[str, Any]:
    if _intent(state) == "period_comparison":
        result_sets = []
        for spec in state["query_specs"]:
            rows = state["cube_results"][spec["name"]].get("data", [])
            result_sets.append(ResultEvidence(
                query_id=spec["name"], purpose=spec["period"],
                columns=list(rows[0]) if rows else [], rows=rows, row_count=len(rows),
            ))
        return {
            "evidence": {"query": state["cube_queries"],
                "row_count": sum(item.row_count for item in result_sets),
                # Unqualified key values always describe the current period;
                # the previous period remains in its own dated result set.
                "data": result_sets[0].rows},
            "result_sets": result_sets,
        }
    rows = state["cube_result"].get("data", [])
    evidence = {"query": state["cube_query"], "row_count": len(rows), "data": rows}
    result_set = ResultEvidence(
        query_id="main",
        purpose=_intent(state),
        columns=list(rows[0].keys()) if rows else [],
        rows=rows,
        row_count=len(rows),
    )
    return {"evidence": evidence, "result_sets": [result_set]}


def _driver_decomposition(state: dict[str, Any]) -> dict[str, Any]:
    results = state["cube_results"]
    current = (results.get("current", {}).get("data") or [{}])[0]
    previous = (results.get("previous", {}).get("data") or [{}])[0]
    rules = state.get("skill_definition", {}).get("rules", [])
    query_specs = state.get("query_specs", state["cube_queries"])
    recipe = rules[0] if rules else {}
    baseline_specs = [spec for spec in query_specs if spec.get("role") == "baseline"]
    primary_measure = recipe.get("primary_measure") or next(
        (spec.get("measure") for spec in baseline_specs if spec.get("period") == "current"),
        None,
    )
    if not primary_measure:
        raise ValueError("driver decomposition requires a primary measure")
    current_value = current.get(primary_measure, "0")
    previous_value = previous.get(primary_measure, "0")
    total_delta = decimal(current_value) - decimal(previous_value)
    selection = recipe.get("driver_selection", {})
    result_sets = []
    for spec in query_specs:
        rows = results.get(spec["name"], {}).get("data", [])
        result_sets.append(ResultEvidence(
            query_id=spec["name"],
            purpose=spec.get("role", "breakdown"),
            columns=list(rows[0].keys()) if rows else [],
            rows=rows,
            row_count=len(rows),
        ))
    drivers = []
    breakdown_specs = [spec for spec in query_specs if spec.get("role") == "breakdown"]
    for breakdown_id in sorted({spec.get("breakdown_id") for spec in breakdown_specs}):
        current_spec = next(
            spec for spec in breakdown_specs
            if spec.get("breakdown_id") == breakdown_id and spec["period"] == "current"
        )
        previous_spec = next(
            spec for spec in breakdown_specs
            if spec.get("breakdown_id") == breakdown_id and spec["period"] == "previous"
        )
        drivers.extend({
            "dimension": breakdown_id,
            **driver,
        } for driver in calculate_driver_contributions(
            current_rows=results.get(current_spec["name"], {}).get("data", []),
            previous_rows=results.get(previous_spec["name"], {}).get("data", []),
            member_key=current_spec["breakdown_member"],
            measure_key=current_spec["measure"],
            total_delta=total_delta,
            driver_selection=selection,
        ))
    evidence = {
        "type": "root_cause",
        "query": state["cube_queries"],
        "row_count": sum(item.row_count for item in result_sets),
        "data": {
            "current": current,
            "previous": previous,
            "measure": primary_measure,
            "change_percent": percent_change(current_value, previous_value),
            "drivers": drivers,
        },
    }
    return {"evidence": evidence, "result_sets": result_sets}


class ExecutorRegistry:
    def __init__(self, executors: dict[str, Executor] | None = None):
        self.executors = executors or {}

    @classmethod
    def default(cls) -> "ExecutorRegistry":
        return cls({
            "generic_query": _generic_query,
            "driver_decomposition": _driver_decomposition,
        })

    def execute(self, executor_type: str, state: dict[str, Any]) -> dict[str, Any]:
        try:
            executor = self.executors[executor_type]
        except KeyError as exc:
            raise ValueError(f"unknown executor: {executor_type}") from exc
        return executor(state)
