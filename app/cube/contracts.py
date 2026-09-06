from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

CubeOperator = Literal[
    "equals", "notEquals", "contains", "notContains", "startsWith", "endsWith",
    "gt", "gte", "lt", "lte", "set", "notSet", "inDateRange", "notInDateRange",
]


class BusinessFilter(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: str
    operator: CubeOperator
    values: list[str] = Field(default_factory=list)


class AnalysisPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    subject: Literal["sales", "inventory"] = "sales"
    intent: Literal["metric_lookup", "trend", "breakdown", "period_comparison", "root_cause"]
    metric_concept: str | None = None
    dimension_concepts: list[str] = Field(default_factory=list)
    time_dimension_concept: str | None = None
    date_range: tuple[date, date] | None = None
    granularity: str | None = None
    filters: list[BusinessFilter] = Field(default_factory=list)
    limit: int = 100
    reason: str = ""


class TurnOperation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["new_query", "replace_time", "replace_filter", "extend_filter", "drilldown", "reset", "clarify"]
    field: str | None = None
    values: list[str] = Field(default_factory=list)
    intent: str | None = None


class CubeAnalysisRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    analysis_plan: AnalysisPlan | None = None
    binding_ids: list[str] = Field(default_factory=list, max_length=20)


class AnalysisResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    facts: list[dict] = Field(default_factory=list)
    calculations: dict = Field(default_factory=dict)
    evidence: dict = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)


class ResultEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query_id: str
    purpose: str
    columns: list[str] = Field(default_factory=list)
    rows: list[dict[str, Any]] = Field(default_factory=list)
    row_count: int = 0


class EvidencePack(BaseModel):
    model_config = ConfigDict(extra="forbid")

    intent: str
    query_summary: dict[str, Any] = Field(default_factory=dict)
    row_count: int = 0
    result_sets: list[ResultEvidence] = Field(default_factory=list)
    key_values: dict[str, Any] = Field(default_factory=dict)
    calculations: dict[str, Any] = Field(default_factory=dict)
    time_range: list[str] = Field(default_factory=list)
    semantic_context: dict[str, Any] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)


class CubeFilter(BaseModel):
    model_config = ConfigDict(extra="forbid")

    member: str
    operator: CubeOperator
    values: list[str] = Field(default_factory=list)


class CubeTimeDimension(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    dimension: str
    date_range: list[str] = Field(alias="dateRange")
    granularity: str | None = None

    @field_validator("date_range")
    @classmethod
    def validate_date_range(cls, value: list[str]) -> list[str]:
        if len(value) != 2:
            raise ValueError("dateRange must contain exactly two dates")
        return value


class CubeQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    measures: list[str] = Field(default_factory=list)
    dimensions: list[str] = Field(default_factory=list)
    filters: list[CubeFilter] = Field(default_factory=list)
    time_dimensions: list[CubeTimeDimension] = Field(default_factory=list, alias="timeDimensions")
    order: list[tuple[str, Literal["asc", "desc"]]] = Field(default_factory=list)
    limit: int = 100
    timezone: str = "Asia/Shanghai"


class AnalysisQuerySpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query_id: str
    role: Literal["baseline", "breakdown"]
    period: Literal["current", "previous"]
    measure: str
    breakdown_id: str | None = None
    breakdown_member: str | None = None
    query: CubeQuery


class ResolvedFilter(BaseModel):
    model_config = ConfigDict(extra="forbid")

    member: str
    operator: CubeOperator
    values: list[str] = Field(default_factory=list)


class SemanticFrame(BaseModel):
    model_config = ConfigDict(extra="forbid")

    domain: str
    intent: str
    measure: str | None = None
    dimensions: list[str] = Field(default_factory=list)
    time_dimension: str | None = None
    date_range: tuple[date, date] | None = None
    granularity: str | None = None
    filters: list[ResolvedFilter] = Field(default_factory=list)
    selected_skill: str | None = None
    skill_version: str | None = None
    cube_model_digest: str | None = None


class TurnPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["new_query", "replace_time", "replace_filter", "extend_filter", "drilldown", "reset", "clarify"]
    member: str | None = None
    values: list[str] = Field(default_factory=list)


class ResolvedPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    view: str
    measures: list[str]
    dimensions: list[str] = Field(default_factory=list)
    time_dimension: str | None = None
    date_range: tuple[date, date] | None = None
    granularity: str | None = None
    filters: list[CubeFilter] = Field(default_factory=list)
    order: list[tuple[str, Literal["asc", "desc"]]] = Field(default_factory=list)
    limit: int = 100
    timezone: str = "Asia/Shanghai"
