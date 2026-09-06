from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable
from datetime import date
from typing import Any

from app.agent.skills import SkillRegistry
from app.agent.turn_operations import classify_turn_operation
from app.analysis.executors import ExecutorRegistry
from app.analysis.root_cause import build_root_cause_query_specs, previous_period
from app.cube.catalog import SemanticCatalog
from app.cube.client import CubeClient
from app.cube.contracts import (
    AnalysisPlan,
    AnalysisQuerySpec,
    BusinessFilter,
    CubeFilter,
    CubeQuery,
    EvidencePack,
    ResolvedFilter,
    ResolvedPlan,
    SemanticFrame,
    TurnPatch,
)
from app.cube.query import CubeQueryCompiler, CubeQueryValidator
from app.cube.tools import CubeTools
from app.cube.member_guard import validate_query_members, require_members, result_members_for_query
from app.state import AgentState
from app.streaming import stream_llm_text

PLANNER_SYSTEM = """你是一个受治理的数据分析计划器。只输出符合 schema 的 AnalysisPlan。
不要生成 SQL、表名、Cube Query 或任何底层字段。
如果用户没有明确时间范围，根据对话上下文补全；无法补全时仍使用上下文中的已确认时间。
"""


def _default_resolve(plan: AnalysisPlan, catalog: SemanticCatalog) -> ResolvedPlan:
    view = plan.subject
    context = catalog.view_ai_context(view)
    measure_concept = plan.metric_concept or context.get("default_measure")
    if not measure_concept:
        raise ValueError(f"view has no default measure: {view}")
    measure = catalog.resolve_concept(view, measure_concept, "measure")
    dimensions = [
        catalog.resolve_concept(view, item, "dimension")
        for item in plan.dimension_concepts
    ]
    time_dimension_concept = (
        plan.time_dimension_concept or context.get("default_time_dimension")
    )
    if not time_dimension_concept:
        raise ValueError(f"view has no default time dimension: {view}")
    time_dimension = catalog.resolve_concept(view, time_dimension_concept, "dimension")
    filters = [
        CubeFilter(
            member=catalog.resolve_concept(view, item.field, "dimension"),
            operator=item.operator,
            values=item.values,
        )
        for item in plan.filters
    ]
    return ResolvedPlan(
        view=view,
        measures=[measure],
        dimensions=dimensions,
        time_dimension=time_dimension,
        date_range=plan.date_range,
        granularity=plan.granularity,
        filters=filters,
        limit=plan.limit,
    )


class CubeDataWorkflow:
    """Run the governed Cube analysis stages without a graph runtime."""

    def __init__(
        self,
        *,
        llm: Any,
        cube_client: CubeClient,
        catalog: SemanticCatalog,
        allowed_views: set[str] | None = None,
        planner: Callable[[str, dict[str, Any]], AnalysisPlan] | None = None,
        answerer: Any | None = None,
        skill_registry: SkillRegistry | None = None,
        executor_registry: ExecutorRegistry | None = None,
        max_query_concurrency: int = 3,
        text_emitter: Callable[[str], Awaitable[None]] | None = None,
    ):
        self.llm = llm
        self.catalog = catalog
        self.allowed_views = set(catalog.views) if allowed_views is None else allowed_views
        self.planner = planner
        self.answerer = answerer
        self.skill_registry = skill_registry or SkillRegistry.from_directory()
        self.executor_registry = executor_registry or ExecutorRegistry.default()
        self.max_query_concurrency = max_query_concurrency
        self.text_emitter = text_emitter
        self.skill_registry.validate_against_catalog(catalog, self.allowed_views)
        self.compiler = CubeQueryCompiler()
        self.validator = CubeQueryValidator(catalog, self.allowed_views)
        self.cube_tools = CubeTools(cube_client, catalog, self.allowed_views)

    async def __call__(self, initial_state: AgentState) -> AgentState:
        state: AgentState = dict(initial_state)
        state.update(self._classify_turn(state))
        if state["turn_operation"].kind == "reset":
            return self._reset(state)
        state.update(await self._understand_question(state))
        if state.get("requested_analysis_plan") is None:
            state.update(self._apply_turn_operation(state))
        if state.get("verified_business_filters"):
            plan = state["analysis_plan"]
            filters = {item.field: item for item in plan.filters}
            for raw in state["verified_business_filters"]:
                item = BusinessFilter.model_validate(raw)
                if item.field in filters and filters[item.field] != item:
                    raise ValueError("analysis filter conflicts with verified business binding")
                filters[item.field] = item
            state["analysis_plan"] = plan.model_copy(update={"filters": list(filters.values())})
        if state["analysis_plan"].date_range is None:
            state.update(self._clarify())
            return state
        try:
            state.update(self._select_skill(state))
        except ValueError as exc:
            if not str(exc).startswith("no skill supports "):
                raise
            state.update(self._unsupported_intent())
            return state
        state.update(self._resolve_members(state))
        state.update(self._compile_and_validate(state))
        state.update(await self._execute_cube_query(state))
        state.update(self._analyze_results(state))
        state.update(await self._compose_answer(state))
        return state

    def _classify_turn(self, state: AgentState) -> AgentState:
        frame = state.get("semantic_frame")
        context = dict(state.get("semantic_context", {}))
        if frame:
            context.update(frame.model_dump(mode="json"))
        view = context.get("view")
        if view:
            context["dimension_aliases"] = self.catalog.dimension_aliases(view)
        operation = classify_turn_operation(state["question"], context)
        return {
            "turn_operation": operation,
            "turn_patch": TurnPatch(
                kind=operation.kind,
                member=operation.field,
                values=operation.values,
            ),
        }

    @staticmethod
    def _reset(state: AgentState) -> AgentState:
        preserved = {
            key: state[key]
            for key in (
                "question",
                "request_principal",
                "turn_operation",
                "turn_patch",
            )
            if key in state
        }
        return {
            **preserved,
            "semantic_context": {},
            "semantic_frame": None,
            "needs_clarification": True,
            "answer": "已清空当前分析上下文。请提供新的分析问题和时间范围。",
            "evidence": {"query": None, "row_count": 0, "data": []},
        }

    async def _understand_question(self, state: AgentState) -> AgentState:
        if state.get("requested_analysis_plan") is not None:
            return {"analysis_plan": AnalysisPlan.model_validate(state["requested_analysis_plan"])}
        planner_context = self._planner_context(state)
        if self.planner:
            plan = self.planner(
                state["question"],
                planner_context,
            )
        else:
            messages = [
                (
                    "system",
                    PLANNER_SYSTEM
                    + "\n当前 Cube Semantic Context：\n"
                    + self.catalog.build_prompt_context(self.allowed_views)
                    + "\n当前 Skill Instructions：\n"
                    + self.skill_registry.instructions_for_views(self.allowed_views),
                ),
                (
                    "human",
                    (
                        f"当前问题：{state['question']}\n"
                        f"已确认上下文：{planner_context}"
                    ),
                ),
            ]
            plan = await self.llm.ainvoke_structured(AnalysisPlan, messages)
        return {"analysis_plan": plan}

    def _planner_context(self, state: AgentState) -> dict[str, Any]:
        context = dict(state.get("semantic_context", {}))
        question = state["question"].casefold()
        has_explicit_time = bool(
            re.search(r"\d{4}\s*年\s*\d{1,2}\s*月", question)
            or re.search(r"最近\s*\d+\s*个?月", question)
            or re.search(r"近\s*\d+\s*天", question)
            or any(
                token in question
                for token in ("上个月", "本月", "本季度", "今年以来")
            )
        )
        aliases = {
            alias
            for (view, _kind), members in self.catalog.semantic_index.member_aliases.items()
            if view in self.allowed_views
            for alias in members
            if len(alias) >= 2
        }
        if has_explicit_time and any(alias in question for alias in aliases):
            return {}
        return context

    @staticmethod
    def _apply_turn_operation(state: AgentState) -> AgentState:
        operation = state.get("turn_operation")
        plan = state["analysis_plan"]
        if operation is None or operation.kind in {"new_query", "clarify"}:
            return {}
        if operation.intent == "root_cause":
            plan = plan.model_copy(update={"intent": "root_cause"})
        if operation.kind == "replace_filter" and operation.field:
            aliases = {
                "region": {"region", "地区", "区域"},
                "channel": {"channel", "渠道"},
                "product_category": {"product_category", "类目"},
            }
            removable = aliases.get(operation.field, {operation.field})
            filters = [
                item
                for item in plan.filters
                if item.field not in removable
                and item.field.rsplit(".", 1)[-1] not in removable
            ]
            filters.append(
                BusinessFilter(
                    field=operation.field,
                    operator="equals",
                    values=operation.values,
                )
            )
            plan = plan.model_copy(update={"filters": filters})
        if operation.kind == "drilldown" and operation.values:
            dimensions = list(plan.dimension_concepts)
            for value in operation.values:
                if value not in dimensions:
                    dimensions.append(value)
            plan = plan.model_copy(update={"dimension_concepts": dimensions})
        return {"analysis_plan": plan}

    def _select_skill(self, state: AgentState) -> AgentState:
        definition = self.skill_registry.select(state["analysis_plan"])
        plan = state["analysis_plan"]
        pattern = definition.patterns.get(plan.intent, {})
        updates: dict[str, Any] = {}
        if pattern.get("dimensions") and not plan.dimension_concepts:
            updates["dimension_concepts"] = pattern["dimensions"]
        if pattern.get("default_granularity") and not plan.granularity:
            updates["granularity"] = pattern["default_granularity"]
        return {
            "selected_skill": definition.name,
            "skill_definition": definition.model_dump(),
            "analysis_plan": plan.model_copy(update=updates) if updates else plan,
        }

    @staticmethod
    def _clarify() -> AgentState:
        return {
            "needs_clarification": True,
            "answer": "请补充查询时间范围，例如‘2026年7月’或‘最近三个月’。",
            "evidence": {"query": None, "row_count": 0, "data": []},
        }

    @staticmethod
    def _unsupported_intent() -> AgentState:
        return {
            "needs_clarification": True,
            "answer": "当前数据域不支持该分析方式，请改为查询指定期间或按维度拆分。",
            "evidence": {"query": None, "row_count": 0, "data": []},
        }

    def _resolve_members(self, state: AgentState) -> AgentState:
        self.skill_registry.validate_plan(
            state["selected_skill"],
            state["analysis_plan"],
        )
        resolved = _default_resolve(state["analysis_plan"], self.catalog)
        skill = state["skill_definition"]
        frame = SemanticFrame(
            domain=resolved.view,
            intent=state["analysis_plan"].intent,
            measure=resolved.measures[0] if resolved.measures else None,
            dimensions=resolved.dimensions,
            time_dimension=resolved.time_dimension,
            date_range=resolved.date_range,
            granularity=resolved.granularity,
            filters=[
                ResolvedFilter(
                    member=item.member,
                    operator=item.operator,
                    values=item.values,
                )
                for item in resolved.filters
            ],
            selected_skill=state["selected_skill"],
            skill_version=skill.get("version"),
            cube_model_digest=self.catalog.model_version,
        )
        return {"resolved_plan": resolved, "semantic_frame": frame}

    def _compile_and_validate(self, state: AgentState) -> AgentState:
        plan = state["resolved_plan"]
        pattern = state.get("skill_definition", {}).get("patterns", {}).get(
            state["analysis_plan"].intent,
            {},
        )
        if pattern.get("measures") and not state["analysis_plan"].metric_concept:
            measures = [
                self.catalog.resolve_concept(plan.view, member, "measure")
                for member in pattern["measures"]
            ]
            plan = plan.model_copy(update={"measures": measures})
        if state["analysis_plan"].intent in {"metric_lookup", "breakdown"}:
            date_range = self.catalog.date_range_for_measures(
                plan.view,
                plan.measures,
                plan.date_range,
            )
            plan = plan.model_copy(
                update={
                    "date_range": date_range,
                    "granularity": (
                        None
                        if self.catalog.measures_use_end_of_period(
                            plan.view,
                            plan.measures,
                        )
                        else plan.granularity
                    ),
                },
            )
        if state["analysis_plan"].intent == "root_cause":
            rules = state.get("skill_definition", {}).get("rules", [])
            specs = build_root_cause_query_specs(
                plan,
                rules[0] if rules else None,
            )
        elif state["analysis_plan"].intent == "period_comparison":
            if plan.date_range is None or plan.time_dimension is None:
                raise ValueError("period comparison requires a date range and time dimension")
            specs = [
                AnalysisQuerySpec(
                    query_id=period, role="baseline", period=period,
                    measure=plan.measures[0],
                    query=self.compiler.compile(plan.model_copy(update={
                        "date_range": date_range, "granularity": None,
                    })),
                )
                for period, date_range in (
                    ("current", plan.date_range),
                    ("previous", previous_period(*plan.date_range)),
                )
            ]
        else:
            specs = [
                AnalysisQuerySpec(
                    query_id="main",
                    role="breakdown" if plan.dimensions else "baseline",
                    period="current",
                    measure=plan.measures[0],
                    breakdown_id=(
                        plan.dimensions[0].rsplit(".", 1)[-1]
                        if plan.dimensions
                        else None
                    ),
                    breakdown_member=(
                        plan.dimensions[0] if plan.dimensions else None
                    ),
                    query=self.compiler.compile(plan),
                )
            ]
        compiled = [
            {
                **spec.model_dump(exclude={"query"}),
                "name": spec.query_id,
                "query": self.validator.validate_and_dump(spec.query),
            }
            for spec in specs
        ]
        allowed = state.get("allowed_cube_members")
        for item in compiled:
            validate_query_members(item["query"], set(allowed) if allowed is not None else None)
            for validity in state.get("verified_binding_validity", []):
                for dimension in item["query"].get("timeDimensions", []):
                    start, end = (date.fromisoformat(value) for value in dimension["dateRange"])
                    if start < date.fromisoformat(validity["valid_from"]) or (
                        validity.get("valid_to") and end > date.fromisoformat(validity["valid_to"])
                    ):
                        raise ValueError("business binding does not cover compiled query time range")
        return {
            "cube_query": compiled[0]["query"],
            "cube_queries": compiled,
            "query_specs": compiled,
        }

    async def _execute_cube_query(self, state: AgentState) -> AgentState:
        semaphore = asyncio.Semaphore(self.max_query_concurrency)

        async def run_one(item: dict[str, Any]) -> tuple[str, dict[str, Any]]:
            async with semaphore:
                query = CubeQuery.model_validate(item["query"])
                result = await self.cube_tools.execute_cube_query(query)
                permitted = result_members_for_query(item["query"])
                for row in result.get("data", []):
                    require_members(set(row), permitted)
                return item["name"], result

        pairs = await asyncio.gather(
            *(run_one(item) for item in state["cube_queries"])
        )
        results = dict(pairs)
        return {
            "cube_result": (
                results["main"] if "main" in results else results.get("current", {})
            ),
            "cube_results": results,
        }

    def _analyze_results(self, state: AgentState) -> AgentState:
        executor_type = state.get("skill_definition", {}).get(
            "executor_type",
            "generic_query",
        )
        execution = self.executor_registry.execute(executor_type, dict(state))
        evidence = execution["evidence"]
        result_sets = execution["result_sets"]
        plan = state["analysis_plan"]
        if plan.date_range:
            time_range = [
                plan.date_range[0].isoformat(),
                plan.date_range[1].isoformat(),
            ]
        else:
            time_range = []
        raw_data = evidence.get("data", [])
        if isinstance(raw_data, list):
            key_values = raw_data[0] if raw_data else {}
            calculations = {}
        else:
            key_values = (
                raw_data.get("current", {}) if isinstance(raw_data, dict) else {}
            )
            calculations = raw_data if isinstance(raw_data, dict) else {}
        resolved = state["resolved_plan"]
        measure_name = resolved.measures[0]
        measure = self.catalog.member(resolved.view, measure_name)
        measure_context = self.catalog.member_ai_context(
            resolved.view,
            measure_name,
        )
        view_context = self.catalog.view_ai_context(resolved.view)
        evidence_pack = EvidencePack(
            intent=plan.intent,
            query_summary={"query": evidence.get("query")},
            row_count=evidence.get("row_count", 0),
            result_sets=result_sets,
            key_values=key_values,
            calculations=calculations,
            time_range=time_range,
            semantic_context={
                "view": resolved.view,
                "measure": measure_name,
                "description": measure.description if measure else None,
                "definition": measure_context.get("definition"),
                "formula": measure_context.get("formula"),
                "unit": measure_context.get("unit"),
                "additive": measure_context.get("additive") is True,
                "constraints": measure_context.get("constraints", {}),
                "caveats": measure_context.get("caveats", []),
                "do_not_use_when": measure_context.get("do_not_use_when", []),
                "business_domain": view_context.get("business_domain"),
                "query_notes": view_context.get("query_notes", []),
                "model_version": self.catalog.model_version,
            },
        )
        return {"evidence": evidence, "evidence_pack": evidence_pack}

    async def _compose_answer(self, state: AgentState) -> AgentState:
        data = state["evidence"]["data"]
        if self.answerer:
            evidence_pack = state["evidence_pack"].model_dump()
            messages = [
                (
                    "system",
                    "你是业务数据分析助手。只能依据给定 evidence 回答，不得编造数据。"
                    "用中文一至三句说明有证据的结论、口径和时间范围。"
                    "界面已展示图表和原始表格，除非用户明确要求，否则不复述逐行数据或输出表格。"
                    "不得对均值、比率、去重计数或库存快照擅自求和。\nSkill Instructions："
                    + state.get("skill_definition", {}).get("instructions", ""),
                ),
                (
                    "human",
                    f"问题：{state['question']}\nEvidencePack：{evidence_pack}",
                ),
            ]
            answer = await stream_llm_text(
                self.answerer,
                messages,
                on_text=self.text_emitter,
            )
        elif state["analysis_plan"].intent == "period_comparison":
            counts = {item.query_id: item.row_count for item in state["evidence_pack"].result_sets}
            answer = (
                f"查询完成，本期返回 {counts['current']} 行，上期返回 {counts['previous']} 行；"
                "各期数据及日期见对应结果表。"
            )
        elif not data:
            answer = "查询成功，但当前时间范围没有数据。"
        else:
            answer = f"查询完成，共返回 {len(data)} 行。结果：{data}"
        plan = state["analysis_plan"]
        member_values: dict[str, list[str]] = {}
        for row in data:
            if not isinstance(row, dict):
                continue
            for key, value in row.items():
                if "." not in key or not isinstance(value, (str, int, float)):
                    continue
                member_values.setdefault(key, [])
                if str(value) not in member_values[key]:
                    member_values[key].append(str(value))
        return {
            "answer": answer,
            "semantic_context": {
                "view": plan.subject,
                "metric_concept": plan.metric_concept or state["resolved_plan"].measures[0],
                "dimension_concepts": (
                    plan.dimension_concepts or state["resolved_plan"].dimensions
                ),
                "date_range": [
                    plan.date_range[0].isoformat(),
                    plan.date_range[1].isoformat(),
                ],
                "filters": [item.model_dump() for item in plan.filters],
                "member_values": member_values,
            },
        }


def build_cube_data_workflow(**kwargs: Any) -> CubeDataWorkflow:
    return CubeDataWorkflow(**kwargs)


def default_july_plan(question: str, context: dict[str, Any]) -> AnalysisPlan:
    """Small deterministic fixture used by tests and local smoke runs."""
    return AnalysisPlan(
        intent="metric_lookup",
        metric_concept="销售额",
        date_range=(date(2026, 7, 1), date(2026, 7, 31)),
        reason=f"fixture plan for: {question}",
    )
