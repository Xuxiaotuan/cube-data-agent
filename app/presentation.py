from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


def _is_numeric(value: Any) -> bool:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return True
    if isinstance(value, str):
        try:
            float(value)
            return True
        except ValueError:
            return False
    return False


class EvidenceReference(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    purpose: str = ""
    query: dict[str, Any] = Field(default_factory=dict)
    rows: list[dict[str, Any]] = Field(default_factory=list)
    row_count: int = 0


class MetricValue(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str
    value: Any
    source_ref: str | None = None


class VisualizationSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["bar", "line", "table"]
    title: str
    dimension: str | None = None
    measure: str | None = None
    data: list[dict[str, Any]] = Field(default_factory=list)
    source_refs: list[str] = Field(default_factory=list)


class AnswerCard(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = ""
    metrics: list[MetricValue] = Field(default_factory=list)
    visualizations: list[VisualizationSpec] = Field(default_factory=list)
    evidence: list[EvidenceReference] = Field(default_factory=list)

    @classmethod
    def from_state(cls, state: dict[str, Any]) -> "AnswerCard":
        pack = state.get("evidence_pack")
        payload = pack.model_dump() if hasattr(pack, "model_dump") else (pack or {})
        evidence = state.get("evidence", {})
        query = evidence.get("query") if isinstance(evidence, dict) else {}
        query_by_id = {
            item.get("name", ""): item.get("query", {})
            for item in state.get("cube_queries", [])
            if isinstance(item, dict)
        }
        result_sets = payload.get("result_sets", [])
        references = [
            EvidenceReference(
                id=item.get("query_id", f"result_{index}"),
                purpose=item.get("purpose", ""),
                query=query_by_id.get(item.get("query_id", ""), query if index == 0 else {}),
                rows=item.get("rows", []),
                row_count=item.get("row_count", len(item.get("rows", []))),
            )
            for index, item in enumerate(result_sets)
        ]
        source_ref = references[0].id if references else None
        key_values = payload.get("key_values", {})
        metrics = [
            MetricValue(label=str(key), value=value, source_ref=source_ref)
            for key, value in key_values.items()
            if _is_numeric(value)
        ]
        visualizations: list[VisualizationSpec] = []
        for reference in references:
            rows = reference.rows
            if len(rows) < 2:
                continue
            columns = list(rows[0])
            numeric = next((column for column in columns if _is_numeric(rows[0].get(column))), None)
            dimension = next((column for column in columns if column != numeric), None)
            if numeric and dimension:
                visualizations.append(
                    VisualizationSpec(
                        type="bar",
                        title=reference.purpose or "分析结果",
                        dimension=dimension,
                        measure=numeric,
                        data=rows,
                        source_refs=[reference.id],
                    )
                )
                break
        if visualizations:
            metrics = []
        return cls(
            text=state.get("answer", ""),
            metrics=metrics,
            visualizations=visualizations,
            evidence=references,
        )
