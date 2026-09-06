from __future__ import annotations

from typing import Any, Literal
from urllib.parse import quote

from pydantic import BaseModel, ConfigDict, Field

from app.evidence.contracts import Claim, SemanticAuditContext
from app.evidence.rendering import render_hybrid_claims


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


def _as_dict(value: Any) -> dict[str, Any]:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    return value if isinstance(value, dict) else {}


def _normalize_ontology_evidence(
    ontology_evidence: Any,
    hybrid_evidence: Any,
) -> dict[str, list[Any]]:
    ontology = _as_dict(ontology_evidence)
    hybrid = _as_dict(hybrid_evidence)

    def merge_group(
        primary: Any,
        secondary: Any,
        identifier_field: str,
    ) -> list[Any]:
        merged: list[Any] = []
        seen_identifiers: set[str] = set()
        for value in (primary, secondary):
            if not isinstance(value, (list, tuple)):
                continue
            for item in value:
                if isinstance(item, dict):
                    identifier = item.get(identifier_field)
                    if identifier:
                        normalized_identifier = str(identifier)
                        if normalized_identifier in seen_identifiers:
                            continue
                        seen_identifiers.add(normalized_identifier)
                merged.append(item)
        return merged

    metric_sources = ontology.get("metric_reference")
    if metric_sources is None:
        metric_sources = hybrid.get("metric_reference")
    metric_sources = [metric_sources] if isinstance(metric_sources, dict) else []

    return {
        "ontology_objects": merge_group(
            ontology.get("objects"), hybrid.get("ontology_objects"), "object_id"
        ),
        "ontology_links": merge_group(
            ontology.get("links"), hybrid.get("ontology_links"), "link_id"
        ),
        "ontology_events": merge_group(
            ontology.get("events"), hybrid.get("ontology_events"), "event_id"
        ),
        "dimension_bindings": merge_group(
            ontology.get("dimension_bindings"), hybrid.get("dimension_bindings"), "binding_id"
        ),
        "metric_reference": metric_sources,
    }


def _semantic_summary(value: Any) -> str:
    data = _as_dict(value)
    intent = data.get("intent", "")
    measure = data.get("measure") or data.get("metric_concept") or "指标"
    dimensions = data.get("dimensions") or data.get("dimension_concepts") or []
    date_range = data.get("date_range") or []
    summary = f"识别为{intent or '业务分析'}，指标：{measure}"
    if dimensions:
        summary += f"，分析维度：{'、'.join(str(item) for item in dimensions)}"
    if date_range:
        summary += f"，时间：{date_range[0]} 至 {date_range[-1]}"
    return summary


def _query_summary(queries: list[dict[str, Any]]) -> str:
    if not queries:
        return "已生成查询计划"
    first = queries[0]
    query = first.get("query", {})
    measures = query.get("measures", [])
    dimensions = query.get("dimensions", [])
    return f"生成 {len(queries)} 个 Cube 查询，指标：{', '.join(measures) or '未指定'}" + (
        f"，维度：{', '.join(dimensions)}" if dimensions else ""
    )


def _query_period(query: dict[str, Any]) -> tuple[str, str] | None:
    time_dimensions = query.get("timeDimensions") or query.get("time_dimensions") or []
    if not isinstance(time_dimensions, (list, tuple)) or not time_dimensions:
        return None
    first = time_dimensions[0]
    if not isinstance(first, dict):
        return None
    date_range = first.get("dateRange") or first.get("date_range") or []
    if not isinstance(date_range, (list, tuple)) or len(date_range) != 2:
        return None
    return str(date_range[0]), str(date_range[1])


def _source_purpose(
    purpose: object,
    query_id: str,
    spec: dict[str, Any],
) -> str:
    parts = [str(purpose or "结果")]
    period_name = {"current": "本期", "previous": "上期"}.get(spec.get("period"))
    period = _query_period(_as_dict(spec.get("query")))
    if period_name and period:
        parts.append(f"{period_name} {period[0]} 至 {period[1]}")
    elif period_name:
        parts.append(period_name)
    parts.append(f"查询 {query_id}")
    return " · ".join(parts)


class EvidenceReference(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    canonical_id: str = ""
    kind: Literal[
        "cube_query",
        "cube_row",
        "ontology_object",
        "ontology_link",
        "ontology_event",
        "dimension_binding",
        "metric_reference",
        "cube_key",
        "cube_calculation",
    ] = "cube_query"
    purpose: str = ""
    query: dict[str, Any] = Field(default_factory=dict)
    rows: list[dict[str, Any]] = Field(default_factory=list)
    row_count: int = 0
    semantic_context: dict[str, Any] = Field(default_factory=dict)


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
    row_source_refs: list[str] = Field(default_factory=list)


class TraceStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    title: str
    summary: str = ""
    input: Any = None
    output: Any = None


class ClaimReference(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    type: Literal["fact", "association", "hypothesis", "recommendation"]
    display_text: str
    source_refs: list[str] = Field(default_factory=list)
    depends_on_claim_ids: list[str] = Field(default_factory=list)
    requires_confirmation: bool = False
    fact_kind: Literal["cube_observation", "ontology_observation"] | None = None
    relationship_kind: (
        Literal[
            "temporal_association",
            "dimension_association",
            "temporal_dimension_association",
        ]
        | None
    ) = None
    statement: str | None = None


class AnswerCard(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = ""
    metrics: list[MetricValue] = Field(default_factory=list)
    visualizations: list[VisualizationSpec] = Field(default_factory=list)
    tables: list[VisualizationSpec] = Field(default_factory=list)
    evidence: list[EvidenceReference] = Field(default_factory=list)
    claims: list[ClaimReference] = Field(default_factory=list)
    trace: list[TraceStep] = Field(default_factory=list)
    semantic_audit: dict[str, Any] | None = None

    @classmethod
    def from_state(
        cls,
        state: dict[str, Any],
        *,
        source_namespace: str | None = None,
    ) -> AnswerCard:
        state = dict(state)
        hybrid = _as_dict(state.get("hybrid_evidence"))
        ontology = _normalize_ontology_evidence(
            state.get("ontology_evidence"),
            hybrid,
        )
        pack = state.get("evidence_pack")
        if not pack and hybrid:
            pack = hybrid.get("cube_evidence")
        payload = pack.model_dump() if hasattr(pack, "model_dump") else (pack or {})
        evidence = state.get("evidence", {})
        query = (evidence.get("query") or {}) if isinstance(evidence, dict) else {}
        query_spec_by_id = {
            item.get("name", ""): item
            for item in state.get("cube_queries", [])
            if isinstance(item, dict)
        }
        result_sets = payload.get("result_sets", [])
        semantic_context = payload.get("semantic_context", {})
        bundled_queries = payload.get("query_summary", {}).get("query")
        if isinstance(bundled_queries, (list, tuple)):
            for item in bundled_queries:
                if not isinstance(item, dict):
                    continue
                query_id = item.get("name") or item.get("query_id")
                if query_id:
                    query_spec_by_id.setdefault(str(query_id), item)

        def public_id(identifier: str) -> str:
            return f"{source_namespace}:{identifier}" if source_namespace else identifier

        source_ids: dict[str, str] = {}
        references: list[EvidenceReference] = []
        for index, item in enumerate(result_sets):
            query_id = str(item.get("query_id", f"result_{index}"))
            query_spec = query_spec_by_id.get(query_id, {})
            canonical_id = f"cube:{quote(query_id, safe='')}"
            reference_id = public_id(canonical_id)
            source_ids[canonical_id] = reference_id
            references.append(
                EvidenceReference(
                    id=reference_id,
                    canonical_id=canonical_id,
                    kind="cube_query",
                    purpose=_source_purpose(item.get("purpose"), query_id, query_spec),
                    query=query_spec.get("query", query if index == 0 else {}),
                    rows=item.get("rows", []),
                    row_count=item.get("row_count", len(item.get("rows", []))),
                    semantic_context=query_spec.get("semantic_context", semantic_context),
                )
            )
        row_references: list[EvidenceReference] = []
        for reference in references:
            for index, row in enumerate(reference.rows):
                canonical_id = f"{reference.canonical_id}:row:{index}"
                reference_id = f"{reference.id}:row:{index}"
                source_ids[canonical_id] = reference_id
                row_references.append(
                    EvidenceReference(
                        id=reference_id,
                        canonical_id=canonical_id,
                        kind="cube_row",
                        purpose=f"{reference.purpose or '结果'} · 第 {index + 1} 行",
                        query=reference.query,
                        rows=[row],
                        row_count=1,
                        semantic_context=reference.semantic_context,
                    )
                )
        references.extend(row_references)

        # Multi-query presentation retains the selected hybrid pack's canonical
        # fallback sources without pretending its values apply to every query.
        value_packs = [payload]
        if payload.get("intent") == "multi_query" and hybrid:
            value_packs.insert(0, _as_dict(hybrid.get("cube_evidence")))
        for value_pack in value_packs:
            for field, prefix, kind, purpose in (
                ("key_values", "key", "cube_key", "Cube 关键指标值"),
                ("calculations", "calculation", "cube_calculation", "确定性计算结果"),
            ):
                for key, value in value_pack.get(field, {}).items():
                    canonical_id = f"cube:{prefix}:{quote(str(key), safe='')}"
                    if canonical_id in source_ids:
                        continue
                    reference_id = public_id(canonical_id)
                    source_ids[canonical_id] = reference_id
                    references.append(
                        EvidenceReference(
                            id=reference_id,
                            canonical_id=canonical_id,
                            kind=kind,
                            purpose=purpose,
                            query=value_pack.get("query_summary", {}),
                            rows=[{"name": str(key), "value": value}],
                            row_count=1,
                            semantic_context=value_pack.get("semantic_context", {}),
                        )
                    )

        ontology_groups = (
            ("ontology_objects", "ontology:object", "ontology_object", "业务对象", "object_id"),
            ("ontology_links", "ontology:link", "ontology_link", "对象关系", "link_id"),
            ("ontology_events", "ontology:event", "ontology_event", "业务事件", "event_id"),
            (
                "dimension_bindings",
                "ontology:binding",
                "dimension_binding",
                "Cube 维度绑定",
                "binding_id",
            ),
            ("metric_reference", "ontology:metric", "metric_reference", "指标定义", "metric_id"),
        )
        for group, prefix, kind, purpose, identifier_field in ontology_groups:
            for item in ontology.get(group, []):
                if not isinstance(item, dict) or not item.get(identifier_field):
                    continue
                canonical_id = f"{prefix}:{quote(str(item[identifier_field]), safe='')}"
                reference_id = public_id(canonical_id)
                source_ids[canonical_id] = reference_id
                references.append(
                    EvidenceReference(
                        id=reference_id,
                        canonical_id=canonical_id,
                        kind=kind,
                        purpose=purpose,
                        rows=[item],
                        row_count=1,
                    )
                )

        claim_items = [
            Claim.model_validate(item)
            for item in hybrid.get("claims", [])
            if isinstance(item, dict)
        ]
        claims_by_id: dict[str, Claim] = {}
        for item in claim_items:
            claims_by_id.setdefault(item.id, item)
        rendered_claims = render_hybrid_claims(hybrid)

        def resolved_claim_sources(claim_id: str) -> list[str]:
            resolved: list[str] = []
            seen_sources: set[str] = set()
            visited_claims: set[str] = set()
            pending = [claim_id]
            while pending:
                current_id = pending.pop()
                if current_id in visited_claims:
                    continue
                visited_claims.add(current_id)
                current = claims_by_id.get(current_id)
                if current is None:
                    continue
                for reference in current.evidence_refs:
                    public_reference = source_ids.get(str(reference))
                    if public_reference is None:
                        raise ValueError(f"claim evidence source is not present: {reference}")
                    if public_reference not in seen_sources:
                        resolved.append(public_reference)
                        seen_sources.add(public_reference)
                dependencies = list(current.depends_on_claim_ids)
                pending.extend(reversed(dependencies))
            return resolved

        claims = [
            ClaimReference(
                id=item.id,
                type=item.type,
                display_text=rendered_claims[index],
                source_refs=resolved_claim_sources(item.id),
                depends_on_claim_ids=list(item.depends_on_claim_ids),
                requires_confirmation=item.requires_confirmation,
                fact_kind=item.fact_kind,
                relationship_kind=item.relationship_kind,
                statement=item.statement,
            )
            for index, item in enumerate(claim_items)
        ]
        key_values = payload.get("key_values", {})
        metrics = [
            MetricValue(
                label=str(key),
                value=value,
                source_ref=source_ids.get(f"cube:key:{quote(str(key), safe='')}"),
            )
            for key, value in key_values.items()
            if _is_numeric(value)
        ]
        visualizations: list[VisualizationSpec] = []
        tables: list[VisualizationSpec] = []
        for reference in references:
            if reference.kind in {"cube_key", "cube_calculation"}:
                continue
            if ":row:" in reference.id:
                continue
            rows = reference.rows
            row_source_refs = [f"{reference.id}:row:{index}" for index in range(len(rows))]
            if rows:
                tables.append(
                    VisualizationSpec(
                        type="table",
                        title=reference.purpose or "明细数据",
                        data=rows,
                        source_refs=[reference.id],
                        row_source_refs=row_source_refs,
                    )
                )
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
                        row_source_refs=row_source_refs,
                    )
                )
                break
        if visualizations:
            metrics = []
        trace: list[TraceStep] = []
        semantic_audit = None
        if state.get("semantic_audit") is not None:
            semantic_audit = SemanticAuditContext.model_validate(
                state["semantic_audit"]
            ).model_dump(mode="json")
            trace.append(
                TraceStep(
                    id="manifest",
                    title="业务语义版本",
                    summary=(
                        f"使用 {semantic_audit['manifest_id']} v"
                        f"{semantic_audit['manifest_version']} 的 "
                        f"{semantic_audit['capability_id']} 能力"
                    ),
                    input=state.get("question"),
                    output=semantic_audit,
                )
            )
        if state.get("semantic_frame") or state.get("analysis_plan"):
            trace.append(
                TraceStep(
                    id="semantic",
                    title="语义理解",
                    summary=_semantic_summary(
                        state.get("semantic_frame") or state.get("analysis_plan")
                    ),
                    input=state.get("question"),
                    output=(state.get("semantic_frame") or state.get("analysis_plan")),
                )
            )
        if state.get("cube_queries"):
            trace.append(
                TraceStep(
                    id="query",
                    title="查询计划",
                    summary=_query_summary(state.get("cube_queries", [])),
                    input=state.get("semantic_frame") or state.get("analysis_plan"),
                    output=state.get("cube_queries"),
                )
            )
        if state.get("evidence_pack"):
            trace.append(
                TraceStep(
                    id="result",
                    title="数据结果",
                    summary=f"Cube 返回 {payload.get('row_count', 0)} 行结构化结果",
                    input=state.get("cube_queries"),
                    output={"row_count": payload.get("row_count", 0), "result_sets": result_sets},
                )
            )
        if state.get("answer"):
            trace.append(
                TraceStep(
                    id="answer",
                    title="分析回答",
                    summary=(
                        "基于已验证的数据结果生成回答"
                        if state.get("evidence_pack")
                        else "根据对话上下文生成回答"
                    ),
                    input=payload if payload else state.get("question"),
                    output=state.get("answer"),
                )
            )
        return cls(
            text=state.get("answer", ""),
            metrics=metrics,
            visualizations=visualizations,
            tables=tables,
            evidence=references,
            claims=claims,
            trace=trace,
            semantic_audit=semantic_audit,
        )
