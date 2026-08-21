from __future__ import annotations

from datetime import date
from typing import Literal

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
    metric_concept: str = "销售额"
    dimension_concepts: list[str] = Field(default_factory=list)
    time_dimension_concept: str = "日期"
    date_range: tuple[date, date] | None = None
    granularity: str | None = None
    filters: list[BusinessFilter] = Field(default_factory=list)
    limit: int = 100
    reason: str = ""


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
