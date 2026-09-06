import asyncio
from datetime import date

import pytest

from app.agent.skills import SkillRegistry
from app.cube.catalog import SemanticCatalog
from app.cube.contracts import AnalysisPlan
from app.cube.workflow import _default_resolve, build_cube_data_workflow


class FakeChunk:
    def __init__(self, content):
        self.content = content


class FakeCubeClient:
    async def load(self, query):
        return {"data": [{"sales.net_revenue": "434548.00"}]}


class InventoryCubeClient:
    async def load(self, query):
        return {"data": [{"inventory.stock_available": "120"}]}


class BreakdownCubeClient:
    async def load(self, query):
        return {"data": [
            {"sales.region": "华东", "sales.net_revenue": "100"},
            {"sales.region": "华南", "sales.net_revenue": "80"},
            {"sales.region": "华北", "sales.net_revenue": "60"},
            {"sales.region": "西部", "sales.net_revenue": "40"},
        ]}


class RootCauseCubeClient:
    async def load(self, query):
        dimensions = query.get("dimensions", [])
        if not dimensions:
            start = query["timeDimensions"][0]["dateRange"][0]
            return {"data": [{"sales.net_revenue": "100" if start.startswith("2026-07") else "140"}]}
        start = query["timeDimensions"][0]["dateRange"][0]
        if start.startswith("2026-07"):
            return {"data": [{"sales.region": "华东", "sales.net_revenue": "110"}]}
        return {"data": [
            {"sales.region": "华东", "sales.net_revenue": "100"},
            {"sales.region": "华南", "sales.net_revenue": "50"},
        ]}


class ConcurrentRootCauseCubeClient(RootCauseCubeClient):
    def __init__(self):
        self.active = 0
        self.max_active = 0

    async def load(self, query):
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            await asyncio.sleep(0.01)
            return await super().load(query)
        finally:
            self.active -= 1


class FailingCubeClient:
    async def load(self, query):
        raise RuntimeError("cube query failed")


class CapturingAnswerer:
    def __init__(self):
        self.messages = []

    async def astream(self, messages):
        self.messages = messages
        yield FakeChunk(content="captured")


class BlockingAnswerer:
    def __init__(self):
        self.allow_finish = asyncio.Event()
        self.finished = asyncio.Event()

    async def astream(self, messages):
        yield FakeChunk(content="第一块")
        await self.allow_finish.wait()
        yield FakeChunk(content="第二块")
        self.finished.set()


def sales_catalog():
    return SemanticCatalog.from_meta({
        "version": "cube-model-v1",
        "cubes": [{
            "name": "sales",
            "type": "view",
            "meta": {"ai_context": {
                "business_domain": "sales",
                "default_measure": "sales.net_revenue",
                "default_time_dimension": "sales.order_date",
                "query_notes": ["商品分析优先使用类目"],
            }},
            "measures": [
                {
                    "name": "sales.net_revenue",
                    "type": "number",
                    "description": "已完成订单的净销售额",
                    "meta": {"ai_context": {
                        "aliases": ["销售额"],
                        "definition": "支付金额扣除退款金额",
                        "formula": "pay_amount - refund_amount",
                        "do_not_use_when": ["查询原始支付金额"],
                        "caveats": ["不包含未完成订单"],
                    }},
                },
                {"name": "sales.order_count", "type": "number"},
            ],
            "dimensions": [
                {"name": "sales.order_date", "type": "time", "meta": {"ai_context": {"aliases": ["日期"]}}},
                {"name": "sales.region", "type": "string", "meta": {"ai_context": {"aliases": ["区域", "地区"]}}},
            ],
        }],
    })


def inventory_catalog_with_defaults():
    return SemanticCatalog.from_meta({
        "cubes": [{
            "name": "inventory",
            "type": "view",
            "meta": {"ai_context": {
                "default_measure": "inventory.stock_available",
                "default_time_dimension": "inventory.snapshot_date",
            }},
            "measures": [{
                "name": "inventory.stock_available",
                "type": "number",
                "meta": {"ai_context": {"time_aggregation": "end_of_period"}},
            }],
            "dimensions": [
                {"name": "inventory.snapshot_date", "type": "time"},
                {"name": "inventory.region", "type": "string"},
            ],
        }],
    })


def test_member_resolution_uses_cube_defaults_when_the_plan_omits_members():
    plan = AnalysisPlan(
        subject="inventory",
        intent="metric_lookup",
        date_range=(date(2026, 7, 1), date(2026, 7, 31)),
    )
    try:
        resolved = _default_resolve(plan, inventory_catalog_with_defaults())
    except KeyError as exc:
        pytest.fail(f"Cube defaults were not applied: {exc}")

    assert resolved.measures == ["inventory.stock_available"]
    assert resolved.time_dimension == "inventory.snapshot_date"


@pytest.mark.asyncio
async def test_workflow_persists_the_resolved_cube_default_for_follow_up_turns():
    plan = AnalysisPlan(
        subject="inventory",
        intent="metric_lookup",
        date_range=(date(2026, 7, 1), date(2026, 7, 31)),
        granularity="month",
    )
    workflow = build_cube_data_workflow(
        llm=object(),
        cube_client=InventoryCubeClient(),
        catalog=inventory_catalog_with_defaults(),
        planner=lambda question, context: plan,
    )

    result = await workflow({"question": "查询2026年7月库存"})

    assert result["cube_query"]["measures"] == ["inventory.stock_available"]
    assert result["cube_query"]["timeDimensions"][0]["dimension"] == (
        "inventory.snapshot_date"
    )
    assert result["cube_query"]["timeDimensions"][0]["dateRange"] == (
        ["2026-07-31", "2026-07-31"]
    )
    assert "granularity" not in result["cube_query"]["timeDimensions"][0]
    assert result["semantic_context"]["metric_concept"] == (
        "inventory.stock_available"
    )


@pytest.mark.asyncio
async def test_workflow_removes_granularity_from_single_day_snapshot_query():
    plan = AnalysisPlan(
        subject="inventory",
        intent="metric_lookup",
        metric_concept="inventory.stock_available",
        date_range=(date(2026, 7, 31), date(2026, 7, 31)),
        granularity="month",
    )
    workflow = build_cube_data_workflow(
        llm=object(),
        cube_client=InventoryCubeClient(),
        catalog=inventory_catalog_with_defaults(),
        planner=lambda question, context: plan,
    )

    result = await workflow({"question": "查询2026年7月31日库存"})

    assert "granularity" not in result["cube_query"]["timeDimensions"][0]


@pytest.mark.asyncio
async def test_workflow_uses_period_end_for_snapshot_breakdown():
    plan = AnalysisPlan(
        subject="inventory",
        intent="breakdown",
        metric_concept="inventory.stock_available",
        dimension_concepts=["inventory.region"],
        date_range=(date(2026, 7, 1), date(2026, 7, 31)),
    )
    workflow = build_cube_data_workflow(
        llm=object(),
        cube_client=InventoryCubeClient(),
        catalog=inventory_catalog_with_defaults(),
        planner=lambda question, context: plan,
    )

    result = await workflow({"question": "按区域拆分2026年7月库存"})

    assert result["cube_query"]["timeDimensions"][0]["dateRange"] == (
        ["2026-07-31", "2026-07-31"]
    )


@pytest.mark.asyncio
async def test_workflow_clarifies_when_a_domain_does_not_support_the_requested_intent():
    base = SkillRegistry.from_directory().get("inventory_analytics")
    registry = SkillRegistry({
        base.name: base.model_copy(
            update={"supported_intents": ["metric_lookup", "breakdown"]},
        ),
    })
    plan = AnalysisPlan(
        subject="inventory",
        intent="trend",
        metric_concept="inventory.stock_available",
        date_range=(date(2026, 7, 1), date(2026, 7, 31)),
        granularity="month",
    )
    workflow = build_cube_data_workflow(
        llm=object(),
        cube_client=InventoryCubeClient(),
        catalog=inventory_catalog_with_defaults(),
        planner=lambda question, context: plan,
        skill_registry=registry,
    )

    result = await workflow({"question": "查询2026年7月库存趋势"})

    assert result["needs_clarification"] is True
    assert "不支持" in result["answer"]
    assert "cube_query" not in result


@pytest.mark.asyncio
async def test_workflow_runs_single_sales_query_without_llm_or_database():
    plan = AnalysisPlan(
        intent="metric_lookup",
        metric_concept="销售额",
        date_range=(date(2026, 7, 1), date(2026, 7, 31)),
    )
    workflow = build_cube_data_workflow(
        llm=object(),
        cube_client=FakeCubeClient(),
        catalog=sales_catalog(),
        planner=lambda question, context: plan,
    )
    result = await workflow({"question": "7月销售额是多少？"})
    assert result["selected_skill"] == "sales_analytics"
    assert result["cube_query"]["measures"] == ["sales.net_revenue"]
    assert result["cube_query"]["timeDimensions"][0]["dateRange"] == (
        ["2026-07-01", "2026-07-31"]
    )
    assert result["answer"].startswith("查询完成")
    assert result["evidence_pack"].semantic_context == {
        "view": "sales",
        "measure": "sales.net_revenue",
        "description": "已完成订单的净销售额",
        "definition": "支付金额扣除退款金额",
        "formula": "pay_amount - refund_amount",
        "unit": None,
        "additive": False,
        "constraints": {},
        "caveats": ["不包含未完成订单"],
        "do_not_use_when": ["查询原始支付金额"],
        "business_domain": "sales",
        "query_notes": ["商品分析优先使用类目"],
        "model_version": "cube-model-v1",
    }


@pytest.mark.asyncio
async def test_workflow_uses_explicit_semantic_context_without_a_checkpoint():
    plan = AnalysisPlan(
        intent="metric_lookup",
        metric_concept="销售额",
        date_range=(date(2026, 7, 1), date(2026, 7, 31)),
    )
    planner_contexts = []

    def planner(question, context):
        planner_contexts.append(dict(context))
        return plan

    workflow = build_cube_data_workflow(
        llm=object(),
        cube_client=FakeCubeClient(),
        catalog=sales_catalog(),
        planner=planner,
    )
    first = await workflow({"question": "7月销售额是多少？"})
    second = await workflow(
        {
            "question": "继续查看",
            "semantic_context": first["semantic_context"],
        }
    )

    assert first["semantic_context"]["metric_concept"] == "销售额"
    assert second["semantic_context"]["date_range"] == ["2026-07-01", "2026-07-31"]
    assert planner_contexts[1]["date_range"] == ["2026-07-01", "2026-07-31"]


@pytest.mark.asyncio
async def test_self_contained_query_does_not_inherit_previous_filters():
    planner_contexts = []

    def planner(question, context):
        planner_contexts.append(dict(context))
        return AnalysisPlan(
            intent="breakdown",
            metric_concept="销售额",
            dimension_concepts=["区域"],
            date_range=(date(2026, 7, 1), date(2026, 7, 31)),
        )

    workflow = build_cube_data_workflow(
        llm=object(),
        cube_client=BreakdownCubeClient(),
        catalog=sales_catalog(),
        planner=planner,
    )
    result = await workflow(
        {
            "question": "查询 2026 年 7 月销售额，按区域拆分",
            "semantic_context": {
                "view": "sales",
                "date_range": ["2026-06-01", "2026-06-30"],
                "filters": [
                    {
                        "field": "sales.region",
                        "operator": "equals",
                        "values": ["华南"],
                    }
                ],
            },
        }
    )

    assert planner_contexts == [{}]
    assert result["cube_query"]["filters"] == []
    assert result["evidence_pack"].row_count == 4


@pytest.mark.asyncio
async def test_workflow_does_not_guess_unknown_follow_up_member_values():
    plan = AnalysisPlan(
        intent="metric_lookup",
        metric_concept="销售额",
        date_range=(date(2026, 7, 1), date(2026, 7, 31)),
    )
    workflow = build_cube_data_workflow(
        llm=object(),
        cube_client=FakeCubeClient(),
        catalog=sales_catalog(),
        planner=lambda question, context: plan,
    )
    first = await workflow({"question": "7月销售额是多少？"})
    result = await workflow(
        {
            "question": "换成华东看看",
            "semantic_context": first["semantic_context"],
        }
    )
    assert result["turn_operation"].kind == "new_query"
    assert result["evidence_pack"].row_count == 1


@pytest.mark.asyncio
async def test_workflow_returns_canonical_semantic_frame():
    plan = AnalysisPlan(
        intent="breakdown",
        metric_concept="销售额",
        dimension_concepts=["区域"],
        date_range=(date(2026, 7, 1), date(2026, 7, 31)),
    )
    workflow = build_cube_data_workflow(
        llm=object(),
        cube_client=BreakdownCubeClient(),
        catalog=sales_catalog(),
        planner=lambda question, context: plan,
    )
    result = await workflow({"question": "按区域拆分7月销售额"})
    frame = result["semantic_frame"]
    assert frame.measure == "sales.net_revenue"
    assert frame.dimensions == ["sales.region"]
    assert frame.time_dimension == "sales.order_date"


@pytest.mark.asyncio
async def test_skill_pattern_supplies_default_trend_granularity():
    plan = AnalysisPlan(
        intent="trend",
        metric_concept="销售额",
        date_range=(date(2026, 7, 1), date(2026, 7, 31)),
    )
    workflow = build_cube_data_workflow(
        llm=object(),
        cube_client=FakeCubeClient(),
        catalog=sales_catalog(),
        planner=lambda question, context: plan,
    )
    result = await workflow({"question": "看7月销售趋势"})
    assert result["cube_query"]["timeDimensions"][0]["granularity"] == "month"


@pytest.mark.asyncio
async def test_breakdown_answer_evidence_keeps_all_rows():
    plan = AnalysisPlan(
        intent="breakdown",
        metric_concept="销售额",
        dimension_concepts=["区域"],
        date_range=(date(2026, 7, 1), date(2026, 7, 31)),
    )
    answerer = CapturingAnswerer()
    workflow = build_cube_data_workflow(
        llm=object(),
        cube_client=BreakdownCubeClient(),
        catalog=sales_catalog(),
        planner=lambda question, context: plan,
        answerer=answerer,
    )
    result = await workflow({"question": "按区域拆分7月销售额"})
    assert len(result["evidence_pack"].result_sets) == 1
    assert len(result["evidence_pack"].result_sets[0].rows) == 4
    assert "华南" in str(answerer.messages)


@pytest.mark.asyncio
async def test_answer_stream_calls_text_emitter_before_model_finishes():
    plan = AnalysisPlan(
        intent="breakdown",
        metric_concept="销售额",
        dimension_concepts=["区域"],
        date_range=(date(2026, 7, 1), date(2026, 7, 31)),
    )
    answerer = BlockingAnswerer()
    emitted = []
    first_chunk_seen = asyncio.Event()

    async def emit_text(text):
        emitted.append(text)
        first_chunk_seen.set()

    workflow = build_cube_data_workflow(
        llm=object(),
        cube_client=BreakdownCubeClient(),
        catalog=sales_catalog(),
        planner=lambda question, context: plan,
        answerer=answerer,
        text_emitter=emit_text,
    )
    workflow_task = asyncio.create_task(
        workflow({"question": "按区域拆分7月销售额"})
    )
    try:
        await asyncio.wait_for(first_chunk_seen.wait(), timeout=0.5)
        assert emitted == ["第一块"]
        assert not answerer.finished.is_set()
    finally:
        answerer.allow_finish.set()
    result = await workflow_task

    assert emitted == ["第一块", "第二块"]
    assert result["answer"] == "第一块第二块"


@pytest.mark.asyncio
async def test_root_cause_uses_configured_breakdown_and_previous_only_member():
    plan = AnalysisPlan(
        intent="root_cause",
        metric_concept="销售额",
        date_range=(date(2026, 7, 1), date(2026, 7, 31)),
    )
    registry = SkillRegistry.from_directory()
    registry.skills["root_cause_analysis"] = registry.skills["root_cause_analysis"].model_copy(update={
        "rules": [{"measures": ["sales.net_revenue"], "breakdowns": ["sales.region"]}],
    })
    workflow = build_cube_data_workflow(
        llm=object(),
        cube_client=RootCauseCubeClient(),
        catalog=sales_catalog(),
        planner=lambda question, context: plan,
        skill_registry=registry,
    )
    result = await workflow({"question": "为什么下降"})
    assert any(item["name"] == "region_current" for item in result["cube_queries"])
    drivers = result["evidence"]["data"]["drivers"]
    assert any(driver["member"] == "华南" and driver["delta"] == -50 for driver in drivers)


@pytest.mark.asyncio
async def test_workflow_runs_query_bundle_with_the_configured_concurrency_limit():
    plan = AnalysisPlan(
        intent="root_cause",
        metric_concept="销售额",
        date_range=(date(2026, 7, 1), date(2026, 7, 31)),
    )
    registry = SkillRegistry.from_directory()
    registry.skills["root_cause_analysis"] = registry.skills[
        "root_cause_analysis"
    ].model_copy(
        update={
            "rules": [
                {"measures": ["sales.net_revenue"], "breakdowns": ["sales.region"]}
            ]
        }
    )
    client = ConcurrentRootCauseCubeClient()
    workflow = build_cube_data_workflow(
        llm=object(),
        cube_client=client,
        catalog=sales_catalog(),
        planner=lambda question, context: plan,
        skill_registry=registry,
        max_query_concurrency=2,
    )

    result = await workflow({"question": "为什么下降"})

    assert client.max_active == 2
    assert len(result["cube_results"]) > 2


@pytest.mark.asyncio
async def test_workflow_propagates_cube_failures_without_composing_an_answer():
    plan = AnalysisPlan(
        intent="metric_lookup",
        metric_concept="销售额",
        date_range=(date(2026, 7, 1), date(2026, 7, 31)),
    )
    workflow = build_cube_data_workflow(
        llm=object(),
        cube_client=FailingCubeClient(),
        catalog=sales_catalog(),
        planner=lambda question, context: plan,
    )

    with pytest.raises(RuntimeError, match="cube query failed"):
        await workflow({"question": "7月销售额是多少？"})


@pytest.mark.asyncio
async def test_custom_generic_skill_runs_without_workflow_route_change():
    base = SkillRegistry.from_directory().get("sales_analytics")
    registry = SkillRegistry({
        "regional_breakdown": base.model_copy(update={
            "name": "regional_breakdown",
            "version": "0.2.0",
            "executor_type": "generic_query",
            "supported_intents": ["breakdown"],
        }),
    })
    plan = AnalysisPlan(
        intent="breakdown",
        metric_concept="销售额",
        dimension_concepts=["区域"],
        date_range=(date(2026, 7, 1), date(2026, 7, 31)),
    )
    workflow = build_cube_data_workflow(
        llm=object(),
        cube_client=BreakdownCubeClient(),
        catalog=sales_catalog(),
        planner=lambda question, context: plan,
        skill_registry=registry,
    )
    result = await workflow({"question": "按区域拆分"})
    assert result["selected_skill"] == "regional_breakdown"
    assert result["evidence_pack"].row_count == 4
