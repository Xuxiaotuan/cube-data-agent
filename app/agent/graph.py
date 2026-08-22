from __future__ import annotations

from datetime import date
from typing import Any, Callable

from langchain_core.language_models import BaseChatModel
from langgraph.graph import END, START, StateGraph

from app.cube.catalog import SemanticCatalog
from app.cube.client import CubeClient
from app.cube.contracts import AnalysisPlan, AnalysisQuerySpec, BusinessFilter, CubeFilter, CubeQuery, EvidencePack, ResolvedPlan, ResultEvidence
from app.cube.query import CubeQueryCompiler, CubeQueryValidator
from app.cube.tools import CubeTools
from app.analysis.calculations import decimal, percent_change
from app.analysis.root_cause import build_root_cause_query_specs, calculate_driver_contributions
from app.state import AgentState
from app.agent.turn_operations import classify_turn_operation
from app.agent.skills import SkillRegistry
from app.agent.subgraphs.inventory import build_inventory_subgraph
from app.agent.subgraphs.root_cause import build_root_cause_subgraph
from app.agent.subgraphs.sales import build_sales_subgraph


PLANNER_SYSTEM = """你是一个受治理的数据分析计划器。只输出符合 schema 的 AnalysisPlan。
不要生成 SQL、表名、Cube Query 或任何底层字段。销售问题默认使用净销售额；库存问题默认使用可用库存。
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


def build_sales_graph(
    *,
    llm: BaseChatModel,
    cube_client: CubeClient,
    catalog: SemanticCatalog,
    allowed_views: set[str] | None = None,
    planner: Callable[[str, dict[str, Any]], AnalysisPlan] | None = None,
    checkpointer: Any | None = None,
    answerer: BaseChatModel | None = None,
    skill_registry: SkillRegistry | None = None,
):
    allowed_views = set(catalog.views) if allowed_views is None else allowed_views
    skill_registry = skill_registry or SkillRegistry.from_directory()
    skill_registry.validate_against_catalog(catalog, allowed_views)
    # DeepSeek's current API supports tool/function calling for structured output;
    # its OpenAI JSON-schema response_format is not enabled for this model.
    structured_llm = None if planner else llm.with_structured_output(AnalysisPlan, method="function_calling")
    compiler = CubeQueryCompiler()
    validator = CubeQueryValidator(catalog, allowed_views)
    cube_tools = CubeTools(cube_client, catalog, allowed_views)
    sales_subgraph = build_sales_subgraph()
    inventory_subgraph = build_inventory_subgraph()
    root_cause_subgraph = build_root_cause_subgraph()

    def classify_turn(state: AgentState) -> AgentState:
        context = state.get("semantic_context", {})
        return {"turn_operation": classify_turn_operation(state["question"], context)}

    def understand_question(state: AgentState) -> AgentState:
        if planner:
            plan = planner(state["question"], state.get("semantic_context", {}))
        else:
            messages = [
                ("system", PLANNER_SYSTEM + "\n当前 Cube Semantic Context：\n" + catalog.build_prompt_context(allowed_views)),
                ("human", f"当前问题：{state['question']}\n已确认上下文：{state.get('semantic_context', {})}"),
            ]
            plan = structured_llm.invoke(messages)
        return {"analysis_plan": plan}

    def apply_turn_operation(state: AgentState) -> AgentState:
        operation = state.get("turn_operation")
        plan = state["analysis_plan"]
        if operation is None or operation.kind in {"new_query", "clarify"}:
            return {}
        if operation.kind == "reset":
            return {"semantic_context": {}}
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
        return {
            "selected_skill": definition.name,
            "skill_definition": definition.model_dump(),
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
        return {"resolved_plan": _default_resolve(state["analysis_plan"], catalog)}

    def compile_and_validate(state: AgentState) -> AgentState:
        plan = state["resolved_plan"]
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
        results = {}
        for item in state["cube_queries"]:
            query = CubeQuery.model_validate(item["query"])
            results[item["name"]] = await cube_tools.execute_cube_query(query)
        return {"cube_result": results["main"] if "main" in results else results.get("current", {}), "cube_results": results}

    def analyze_results(state: AgentState) -> AgentState:
        if state["analysis_plan"].intent != "root_cause":
            rows = state["cube_result"].get("data", [])
            evidence = {"query": state["cube_query"], "row_count": len(rows), "data": rows}
            result_sets = [ResultEvidence(
                query_id="main",
                purpose=state["analysis_plan"].intent,
                columns=list(rows[0].keys()) if rows else [],
                rows=rows,
                row_count=len(rows),
            )]
        else:
            results = state["cube_results"]
            current = (results.get("current", {}).get("data") or [{}])[0]
            previous = (results.get("previous", {}).get("data") or [{}])[0]
            current_revenue = current.get("sales.net_revenue", "0")
            previous_revenue = previous.get("sales.net_revenue", "0")
            total_delta = decimal(current_revenue) - decimal(previous_revenue)
            rules = state.get("skill_definition", {}).get("rules", [])
            selection = rules[0].get("driver_selection", {}) if rules else {}
            drivers = []
            result_sets = []
            for spec in state.get("query_specs", state["cube_queries"]):
                rows = results.get(spec["name"], {}).get("data", [])
                result_sets.append(ResultEvidence(
                    query_id=spec["name"],
                    purpose=spec.get("role", "breakdown"),
                    columns=list(rows[0].keys()) if rows else [],
                    rows=rows,
                    row_count=len(rows),
                ))
            breakdown_specs = [spec for spec in state["query_specs"] if spec.get("role") == "breakdown"]
            for breakdown_id in sorted({spec.get("breakdown_id") for spec in breakdown_specs}):
                current_spec = next(spec for spec in breakdown_specs if spec.get("breakdown_id") == breakdown_id and spec["period"] == "current")
                previous_spec = next(spec for spec in breakdown_specs if spec.get("breakdown_id") == breakdown_id and spec["period"] == "previous")
                member_key = current_spec["breakdown_member"]
                drivers.extend({
                    "dimension": breakdown_id,
                    **driver,
                } for driver in calculate_driver_contributions(
                    current_rows=results.get(current_spec["name"], {}).get("data", []),
                    previous_rows=results.get(previous_spec["name"], {}).get("data", []),
                    member_key=member_key,
                    measure_key=current_spec["measure"],
                    total_delta=total_delta,
                    driver_selection=selection,
                ))
            evidence = {
                "type": "root_cause",
                "query": state["cube_queries"],
                "row_count": sum(len(item.get("data", [])) for item in results.values()),
                "data": {
                    "current": current,
                    "previous": previous,
                    "net_revenue_change_percent": percent_change(current_revenue, previous_revenue),
                    "drivers": drivers,
                },
            }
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

    def compose_answer(state: AgentState) -> AgentState:
        data = state["evidence"]["data"]
        if answerer:
            evidence_pack = state["evidence_pack"].model_dump()
            response = answerer.invoke([
                ("system", "你是业务数据分析助手。只能依据给定 evidence 回答，不得编造数据。用中文简洁说明结果、口径和时间范围。"),
                ("human", f"问题：{state['question']}\nEvidencePack：{evidence_pack}"),
            ])
            answer = response.content if isinstance(response.content, str) else str(response.content)
        elif not data:
            answer = "查询成功，但当前时间范围没有数据。"
        else:
            answer = f"查询完成，共返回 {len(data)} 行。结果：{data}"
        plan = state["analysis_plan"]
        return {
            "answer": answer,
            "semantic_context": {
                "view": plan.subject,
                "metric_concept": plan.metric_concept,
                "dimension_concepts": plan.dimension_concepts,
                "date_range": [plan.date_range[0].isoformat(), plan.date_range[1].isoformat()],
                "filters": [item.model_dump() for item in plan.filters],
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
    builder.add_node("sales_analytics", sales_subgraph)
    builder.add_node("inventory_analytics", inventory_subgraph)
    builder.add_node("root_cause_analysis", root_cause_subgraph)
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
    builder.add_conditional_edges(
        "analyze_results",
        lambda state: state["selected_skill"],
        {
            "sales_analytics": "sales_analytics",
            "inventory_analytics": "inventory_analytics",
            "root_cause_analysis": "root_cause_analysis",
        },
    )
    builder.add_edge("sales_analytics", "compose_answer")
    builder.add_edge("inventory_analytics", "compose_answer")
    builder.add_edge("root_cause_analysis", "compose_answer")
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
