"""Project query semantics onto charts without inferring metrics from row order."""

from math import isfinite
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class VisualizationSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["bar", "line", "table"]
    title: str
    dimension: str | None = None
    measure: str | None = None
    granularity: str | None = None
    unit: str | None = None
    allowed_types: list[Literal["bar", "line", "pie"]] = Field(default_factory=list)
    data: list[dict[str, Any]] = Field(default_factory=list)
    source_refs: list[str] = Field(default_factory=list)
    row_source_refs: list[str] = Field(default_factory=list)


def chart_for_query(reference: Any) -> VisualizationSpec | None:
    rows, query = reference.rows, reference.query
    measures = query.get("measures", [])
    if reference.kind != "cube_query" or len(rows) < 2 or len(measures) != 1:
        return None
    measure = measures[0]
    try:
        values = [float(row[measure]) for row in rows]
    except (KeyError, TypeError, ValueError):
        return None
    if not all(isfinite(value) for value in values):
        return None
    if any(isinstance(row[measure], bool) for row in rows):
        return None
    time_axes = {
        f"{item['dimension']}.{item['granularity']}": item["granularity"]
        for item in query.get("timeDimensions", [])
        if item.get("dimension") and item.get("granularity")
    }
    # A single series cannot represent two varying grouping dimensions.
    axes = list(dict.fromkeys([*query.get("dimensions", []), *time_axes]))
    if not axes or any(row.get(axis) is None for axis in axes for row in rows):
        return None
    varying = [axis for axis in axes if len({str(row[axis]) for row in rows}) > 1]
    if len(varying) != 1:
        return None
    dimension = varying[0]
    if len({str(row[dimension]) for row in rows}) != len(rows):
        return None
    granularity = time_axes.get(dimension)
    indexed = list(enumerate(rows))
    if granularity:
        # Cube's ISO bucket starts sort chronologically. Keep original source indices.
        indexed.sort(key=lambda item: str(item[1][dimension]))
    context = reference.semantic_context
    if context.get("measure") != measure:
        context = {}
    allowed = ["bar", "line"] if granularity else ["bar"]
    # Ratios, distinct counts and snapshots must not silently become parts of a total.
    if not granularity and context.get("additive") is True and min(values) >= 0 and sum(values) > 0:
        allowed.append("pie")
    return VisualizationSpec(
        type="line" if granularity else "bar",
        title=reference.purpose,
        dimension=dimension,
        measure=measure,
        granularity=granularity,
        unit=context.get("unit"),
        allowed_types=allowed,
        data=[row for _, row in indexed],
        source_refs=[reference.id],
        row_source_refs=[f"{reference.id}:row:{index}" for index, _ in indexed],
    )
