from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import date
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph

from app.cube.catalog import SemanticCatalog
from app.cube.client import CubeClient
from app.cube.contracts import AnalysisPlan, AnalysisQuerySpec, BusinessFilter, CubeFilter, CubeQuery, EvidencePack, ResolvedPlan, ResolvedFilter, SemanticFrame, TurnPatch
from app.cube.query import CubeQueryCompiler, CubeQueryValidator
from app.cube.tools import CubeTools
from app.analysis.root_cause import build_root_cause_query_specs
from app.analysis.executors import ExecutorRegistry
from app.state import AgentState
from app.agent.turn_operations import classify_turn_operation
from app.agent.skills import SkillRegistry
from app.streaming import stream_llm_text


PLANNER_SYSTEM = """你是一个受治理的数据分析计划器。只输出符合 schema 的 AnalysisPlan。
不要生成 SQL、表名、Cube Query 或任何底层字段。
如果用户没有明确时间范围，根据对话上下文补全；无法补全时仍使用上下文中的已确认时间。
"""


def _default_resolve(plan: AnalysisPlan, catalog: SemanticCatalog) -> ResolvedPlan:
    view = plan.subject
    measure = catalog.resolve_concept(view, plan.metric_concept, "measure")
    dimensions = [catalog.resolve_concept(view, item, "dimension") for item in plan.dimension_concepts]
    time_dimension = catalog.resolve_concept(view, plan.time_dimension_concept, "dimension")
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


def build_cube_data_graph(
    *,
    llm: BaseChatModel,
    cube_client: CubeClient,
    catalog: SemanticCatalog,
    allowed_views: set[str] | None = None,
    planner: Callable[[str, dict[str, Any]], AnalysisPlan] | None = None,
    checkpointer: Any | None = None,
    answerer: BaseChatModel | None = None,
    skill_registry: SkillRegistry | None = None,
    executor_registry: ExecutorRegistry | None = None,
    max_query_concurrency: int = 3,
    text_emitter: Callable[[str], Awaitable[None]] | None = None,
):
    allowed_views = set(catalog.views) if allowed_views is None else allowed_views
    skill_registry = skill_registry or SkillRegistry.from_directory()
    executor_registry = executor_registry or ExecutorRegistry.default()
    skill_registry.validate_against_catalog(catalog, allowed_views)
    # DeepSeek's current API supports tool/function calling for structured output;
    # its OpenAI JSON-schema response_format is not enabled for this model.
    structured_llm = None if planner else llm.with_structured_output(AnalysisPlan, method="function_calling")
    compiler = CubeQueryCompiler()
    validator = CubeQueryValidator(catalog, allowed_views)
    cube_tools = CubeTools(cube_client, catalog, allowed_views)

    def classify_turn(state: AgentState) -> AgentState:
        frame = state.get("semantic_frame")
        context = dict(state.get("semantic_context", {}))
        if frame:
            context.update(frame.model_dump(mode="json"))
        view = context.get("view")
        if view:
            context["dimension_aliases"] = catalog.dimension_aliases(view)
        operation = classify_turn_operation(state["question"], context)
        return {
            "turn_operation": operation,
            "turn_patch": TurnPatch(kind=operation.kind, member=operation.field, values=operation.values),
        }

    def understand_question(state: AgentState) -> AgentState:
        if planner:
            plan = planner(state["question"], state.get("semantic_context", {}))
        else:
            messages = [
                (
                    "system",
                    PLANNER_SYSTEM
                    + "\n当前 Cube Semantic Context：\n"
                    + catalog.build_prompt_context(allowed_views)
                    + "\n当前 Skill Instructions：\n"
                    + skill_registry.instructions_for_views(allowed_views),
                ),
                ("human", f"当前问题：{state['question']}\n已确认上下文：{state.get('semantic_frame') or state.get('semantic_context', {})}"),
            ]
            plan = structured_llm.invoke(messages)
        return {"analysis_plan": plan}

    def apply_turn_operation(state: AgentState) -> AgentState:
        operation = state.get("turn_operation")
        plan = state["analysis_plan"]
        if operation is None or operation.kind in {"new_query", "clarify"}:
            return {}
        if operation.kind == "reset":
            return {"semantic_context": {}, "semantic_frame": None}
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
                item for item in plan.filters
                if item.field not in removable and item.field.rsplit(".", 1)[-1] not in removable
            ]
            filters.append(BusinessFilter(field=operation.field, operator="equals", values=operation.values))
            plan = plan.model_copy(update={"filters": filters})
        if operation.kind == "drilldown" and operation.values:
            dimensions = list(plan.dimension_concepts)
            for value in operation.values:
                if value not in dimensions:
                    dimensions.append(value)
            plan = plan.model_copy(update={"dimension_concepts": dimensions})
        return {"analysis_plan": plan}

    def select_skill(state: AgentState) -> AgentState:
        definition = skill_registry.select(state["analysis_plan"])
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

    def clarify(state: AgentState) -> AgentState:
        return {
            "needs_clarification": True,
            "answer": "请补充查询时间范围，例如‘2026年7月’或‘最近三个月’。",
            "evidence": {"query": None, "row_count": 0, "data": []},
        }

    def route_after_understand(state: AgentState) -> str:
        return "clarify" if state["analysis_plan"].date_range is None else "select_skill"

    def resolve_members(state: AgentState) -> AgentState:
        skill_registry.validate_plan(state["selected_skill"], state["analysis_plan"])
        resolved = _default_resolve(state["analysis_plan"], catalog)
        skill = state["skill_definition"]
        frame = SemanticFrame(
            domain=resolved.view,
            intent=state["analysis_plan"].intent,
            measure=resolved.measures[0] if resolved.measures else None,
            dimensions=resolved.dimensions,
            time_dimension=resolved.time_dimension,
            date_range=resolved.date_range,
            granularity=resolved.granularity,
            filters=[ResolvedFilter(
                member=item.member,
                operator=item.operator,
                values=item.values,
            ) for item in resolved.filters],
            selected_skill=state["selected_skill"],
            skill_version=skill.get("version"),
            cube_model_digest=catalog.model_version,
        )
        return {"resolved_plan": resolved, "semantic_frame": frame}

    def compile_and_validate(state: AgentState) -> AgentState:
        plan = state["resolved_plan"]
        pattern = state.get("skill_definition", {}).get("patterns", {}).get(
            state["analysis_plan"].intent, {}
        )
        if pattern.get("measures"):
            measures = [catalog.resolve_concept(
                plan.view,
                member,
                "measure",
            ) for member in pattern["measures"]]
            plan = plan.model_copy(update={"measures": measures})
        if state["analysis_plan"].intent == "root_cause":
            rules = state.get("skill_definition", {}).get("rules", [])
            specs = build_root_cause_query_specs(plan, rules[0] if rules else None)
        else:
            specs = [AnalysisQuerySpec(
                query_id="main",
                role="breakdown" if plan.dimensions else "baseline",
                period="current",
                measure=plan.measures[0],
                breakdown_id=plan.dimensions[0].rsplit(".", 1)[-1] if plan.dimensions else None,
                breakdown_member=plan.dimensions[0] if plan.dimensions else None,
                query=compiler.compile(plan),
            )]
        compiled = [
            {
                **spec.model_dump(exclude={"query"}),
                "name": spec.query_id,
                "query": validator.validate_and_dump(spec.query),
            }
            for spec in specs
        ]
        return {"cube_query": compiled[0]["query"], "cube_queries": compiled, "query_specs": compiled}

    async def execute_cube_query(state: AgentState) -> AgentState:
        semaphore = asyncio.Semaphore(max_query_concurrency)

        async def run_one(item: dict[str, Any]) -> tuple[str, dict[str, Any]]:
            async with semaphore:
                query = CubeQuery.model_validate(item["query"])
                return item["name"], await cube_tools.execute_cube_query(query)

        pairs = await asyncio.gather(*(run_one(item) for item in state["cube_queries"]))
        results = dict(pairs)
        return {"cube_result": results["main"] if "main" in results else results.get("current", {}), "cube_results": results}

    def analyze_results(state: AgentState) -> AgentState:
        executor_type = state.get("skill_definition", {}).get("executor_type", "generic_query")
        execution = executor_registry.execute(executor_type, dict(state))
        evidence = execution["evidence"]
        result_sets = execution["result_sets"]
        plan = state["analysis_plan"]
        if plan.date_range:
            time_range = [plan.date_range[0].isoformat(), plan.date_range[1].isoformat()]
        else:
            time_range = []
        raw_data = evidence.get("data", [])
        if isinstance(raw_data, list):
            key_values = raw_data[0] if raw_data else {}
            calculations = {}
        else:
            key_values = raw_data.get("current", {}) if isinstance(raw_data, dict) else {}
            calculations = raw_data if isinstance(raw_data, dict) else {}
        evidence_pack = EvidencePack(
            intent=plan.intent,
            query_summary={"query": evidence.get("query")},
            row_count=evidence.get("row_count", 0),
            result_sets=result_sets,
            key_values=key_values,
            calculations=calculations,
            time_range=time_range,
        )
        return {"evidence": evidence, "evidence_pack": evidence_pack}

    async def compose_answer(state: AgentState, config: RunnableConfig) -> AgentState:
        data = state["evidence"]["data"]
        if answerer:
            evidence_pack = state["evidence_pack"].model_dump()
            messages = [
                ("system", "你是业务数据分析助手。只能依据给定 evidence 回答，不得编造数据。用中文简洁说明结果、口径和时间范围。\nSkill Instructions：" + state.get("skill_definition", {}).get("instructions", "")),
                ("human", f"问题：{state['question']}\nEvidencePack：{evidence_pack}"),
            ]
            answer = await stream_llm_text(
                answerer,
                messages,
                config=config,
                on_text=text_emitter,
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
                "metric_concept": plan.metric_concept,
                "dimension_concepts": plan.dimension_concepts,
                "date_range": [plan.date_range[0].isoformat(), plan.date_range[1].isoformat()],
                "filters": [item.model_dump() for item in plan.filters],
                "member_values": member_values,
            },
        }

    builder = StateGraph(AgentState)
    builder.add_node("classify_turn", classify_turn)
    builder.add_node("understand_question", understand_question)
    builder.add_node("apply_turn_operation", apply_turn_operation)
    builder.add_node("select_skill", select_skill)
    builder.add_node("clarify", clarify)
    builder.add_node("resolve_members", resolve_members)
    builder.add_node("compile_and_validate", compile_and_validate)
    builder.add_node("execute_cube_query", execute_cube_query)
    builder.add_node("analyze_results", analyze_results)
    builder.add_node("compose_answer", compose_answer)
    builder.add_edge(START, "classify_turn")
    builder.add_edge("classify_turn", "understand_question")
    builder.add_edge("understand_question", "apply_turn_operation")
    builder.add_conditional_edges(
        "apply_turn_operation",
        route_after_understand,
        {"clarify": "clarify", "select_skill": "select_skill"},
    )
    builder.add_edge("clarify", END)
    builder.add_edge("select_skill", "resolve_members")
    builder.add_edge("resolve_members", "compile_and_validate")
    builder.add_edge("compile_and_validate", "execute_cube_query")
    builder.add_edge("execute_cube_query", "analyze_results")
    builder.add_edge("analyze_results", "compose_answer")
    builder.add_edge("compose_answer", END)
    return builder.compile(checkpointer=checkpointer)


def default_july_plan(question: str, context: dict[str, Any]) -> AnalysisPlan:
    """Small deterministic fixture used by tests and local smoke runs."""
    return AnalysisPlan(
        intent="metric_lookup",
        metric_concept="销售额",
        date_range=(date(2026, 7, 1), date(2026, 7, 31)),
        reason=f"fixture plan for: {question}",
    )
