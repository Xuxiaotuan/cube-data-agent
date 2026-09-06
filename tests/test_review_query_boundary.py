from datetime import date
import asyncio

import pytest

from app.agent.toolkit_factory import _validate_cube_result_members, build_turn_toolkit
from app.cube.contracts import AnalysisPlan
from app.agent.skills import SkillRegistry
from app.cube.workflow import build_cube_data_workflow
from app.ontology.manifest import compile_ontology_context, load_bundled_semantic_manifest
from test_cube_workflow import sales_catalog
from test_react_runtime_hybrid import (
    PRINCIPAL, RecordingCubeCapability, RecordingOntologyCapability,
    call_tool_payload, principal_payload,
)
from app.agent.agentscope_runtime import AgentScopeRuntime, _PublicFinalReActAgent
from app.agent.session_store import SessionStore
from test_react_runtime_hybrid import ScriptedAgent, SEMANTIC_CONTEXT


@pytest.mark.asyncio
async def test_default_manifest_search_uses_only_executable_object_types():
    ontology = RecordingOntologyCapability()
    toolkit, state = build_turn_toolkit(
        question="夏季促销", principal=PRINCIPAL,
        request_principal=principal_payload(), cube_capability=RecordingCubeCapability(),
        ontology_capability=ontology, action_service=None, semantic_context=None,
        ontology_context=compile_ontology_context(load_bundled_semantic_manifest()).model_dump(mode="json"),
    )
    await call_tool_payload(toolkit, "select_semantic_capability", {"capability_id": "campaign_impact_analysis"})
    await call_tool_payload(toolkit, "search_business_objects", {"query": "夏季促销"})
    assert not state.errors
    assert set(state.ontology_objects) == {"cn-south", "summer-sale"}
    assert ontology.requested_object_types == [{"region", "product_category", "campaign"}]


@pytest.mark.asyncio
async def test_tool_results_report_progress_without_claiming_unvalidated_hybrid_success():
    toolkit, _ = build_turn_toolkit(
        question="联合分析", principal=PRINCIPAL,
        request_principal=principal_payload(), cube_capability=RecordingCubeCapability(),
        ontology_capability=RecordingOntologyCapability(), action_service=None, semantic_context=None,
    )
    first = await call_tool_payload(toolkit, "query_cube_data")
    assert first["turn_progress"]["has_cube_evidence"] is True
    assert first["turn_progress"]["can_attempt_hybrid_validation"] is False
    second = await call_tool_payload(toolkit, "search_business_objects", {"query": "夏季促销"})
    assert second["turn_progress"]["can_attempt_hybrid_validation"] is True
    assert second["turn_progress"]["has_validated_hybrid_evidence"] is False
    assert second["turn_progress"]["completed_capabilities"] == ["cube_query", "ontology_search"]


@pytest.mark.asyncio
async def test_manifest_semantic_ids_resolve_before_cube_planning_and_filter_merge():
    cube = RecordingCubeCapability()
    toolkit, state = build_turn_toolkit(
        question="华南销售额", principal=PRINCIPAL,
        request_principal=principal_payload(), cube_capability=cube,
        ontology_capability=None, action_service=None, semantic_context=None,
        ontology_context=compile_ontology_context(load_bundled_semantic_manifest()).model_dump(mode="json"),
    )
    await call_tool_payload(toolkit, "select_semantic_capability", {"capability_id": "sales_lookup"})
    await call_tool_payload(toolkit, "query_cube_data", {"analysis_plan": {
        "intent": "breakdown", "metric_concept": "net_revenue",
        "dimension_concepts": ["sales_region"], "time_dimension_concept": "order_date",
        "date_range": ["2026-07-01", "2026-07-31"],
        "filters": [{"field": "sales_region", "operator": "equals", "values": ["华南"]}],
    }})
    assert not state.errors
    plan = cube.calls[0][0]["requested_analysis_plan"]
    assert plan["metric_concept"] == "sales.net_revenue"
    assert plan["dimension_concepts"] == ["sales.region"]
    assert plan["time_dimension_concept"] == "sales.order_date"
    assert plan["filters"][0]["field"] == "sales.region"


@pytest.mark.parametrize("payload", [
    {"cube_query": {"filters": [{"and": [{"member": "sales.secret", "operator": "equals", "values": ["x"]}]}]}},
    {"cube_query": {"measures": ["sales.net_revenue.secret"]}},
    {"cube_query": {"measures": ["secret"]}},
    {"evidence_pack": {"result_sets": [{"columns": ["sales.net_revenue"], "rows": [{"sales.net_revenue": 1, "sales.secret": 99}]}]}},
])
def test_capability_guard_rejects_every_unauthorized_member(payload):
    with pytest.raises(ValueError, match="capability"):
        _validate_cube_result_members(payload, {"sales.net_revenue"})


@pytest.mark.asyncio
async def test_member_policy_blocks_entire_query_bundle_before_any_load():
    class Client:
        calls = []

        async def load(self, query):
            self.calls.append(query)
            return {"data": []}

    client = Client()
    workflow = build_cube_data_workflow(
        llm=None, cube_client=client, catalog=sales_catalog(),
        planner=lambda *_: AnalysisPlan(intent="metric_lookup", metric_concept="销售额", date_range=(date(2026, 7, 1), date(2026, 7, 31))),
    )
    with pytest.raises(ValueError, match="capability"):
        await workflow({"question": "7月销售额", "allowed_cube_members": ["sales.order_count", "sales.order_date"]})
    assert client.calls == []


@pytest.mark.asyncio
async def test_explicit_analysis_plan_does_not_call_second_llm_planner():
    class Client:
        async def load(self, query):
            assert query["filters"] == [{"member": "sales.region", "operator": "equals", "values": ["华南"]}]
            return {"data": [{"sales.net_revenue": "10"}]}

    def unexpected_planner(*_):
        pytest.fail("explicit plan must not be reinterpreted by another planner")

    workflow = build_cube_data_workflow(llm=None, cube_client=Client(), catalog=sales_catalog(), planner=unexpected_planner)
    result = await workflow({
        "question": "这个活动呢", "requested_analysis_plan": {
            "subject": "sales", "intent": "metric_lookup", "metric_concept": "销售额",
            "date_range": ["2026-07-01", "2026-07-31"],
        },
        "verified_business_filters": [{"field": "sales.region", "operator": "equals", "values": ["华南"]}],
    })
    assert result["evidence_pack"].key_values == {"sales.net_revenue": "10"}


@pytest.mark.asyncio
async def test_binding_validity_must_cover_previous_period_before_any_load():
    class Client:
        calls = []

        async def load(self, query):
            self.calls.append(query)
            return {"data": []}

    client = Client()
    registry = SkillRegistry.from_directory()
    registry.skills["root_cause_analysis"] = registry.skills["root_cause_analysis"].model_copy(update={
        "rules": [{"measures": ["sales.net_revenue"], "breakdowns": ["sales.region"]}],
    })
    workflow = build_cube_data_workflow(llm=None, cube_client=client, catalog=sales_catalog(), skill_registry=registry)
    with pytest.raises(ValueError, match="binding.*time range"):
        await workflow({
            "question": "7月华南销售额为什么变化", "requested_analysis_plan": {
                "subject": "sales", "intent": "root_cause", "metric_concept": "销售额",
                "date_range": ["2026-07-01", "2026-07-31"],
            },
            "verified_business_filters": [{"field": "sales.region", "operator": "equals", "values": ["华南"]}],
            "verified_binding_validity": [{"valid_from": "2026-07-01", "valid_to": "2026-07-31"}],
        })
    assert client.calls == []


@pytest.mark.asyncio
async def test_tool_completion_trace_arrives_while_agent_is_still_running(tmp_path):
    release = asyncio.Event()

    class Agent(ScriptedAgent):
        async def reply(self, msg, structured_model=None):
            await call_tool_payload(self.toolkit, "query_cube_data")
            await release.wait()
            return await super().reply(msg, structured_model)

    runtime = AgentScopeRuntime(model=object(), cube_capability=RecordingCubeCapability(),
        session_store=SessionStore(tmp_path / "s.sqlite"),
        agent_factory=lambda toolkit, memory: Agent(toolkit, memory, [], "回答"))
    stream = runtime.run_turn("查询销售额", "t", principal_payload())
    try:
        async def receive_trace():
            async for event in stream:
                if event.kind == "trace" and event.payload["step"].get("output", {}).get("capability") == "cube_query":
                    return event
        event = await asyncio.wait_for(receive_trace(), timeout=0.5)
        assert event.payload["step"]["status"] == "completed"
        assert not release.is_set()
    finally:
        release.set()
        await stream.aclose()


@pytest.mark.asyncio
async def test_ontology_memory_is_small_versioned_reference_not_reused_evidence(tmp_path):
    store = SessionStore(tmp_path / "s.sqlite")
    memories = []
    def factory(toolkit, memory):
        memories.append(memory)
        calls = [
            {"name": "select_semantic_capability", "input": {"capability_id": "campaign_impact_analysis"}},
            {"name": "search_business_objects", "input": {"query": "夏季促销"}},
        ] if len(memories) == 1 else []
        return ScriptedAgent(toolkit, memory, calls, "活动信息已返回")
    runtime = AgentScopeRuntime(model=object(), cube_capability=RecordingCubeCapability(),
        ontology_capability=RecordingOntologyCapability(), ontology_context=SEMANTIC_CONTEXT,
        session_store=store, agent_factory=factory)
    first = [event async for event in runtime.run_turn("夏季促销", "t", principal_payload())]
    assert first[-1].kind == "completed"
    refs = store.load("t", PRINCIPAL).structured["business_references"]
    assert refs["identity"]["version"] == 1
    assert refs["objects"][1]["object_id"] == "summer-sale"
    assert set(refs["objects"][1]) == {"object_id", "object_type", "name"}
    second = [event async for event in runtime.run_turn("它是什么", "t", principal_payload())]
    assert second[-1].payload["capabilities_used"] == []
    messages = await memories[1].get_memory()
    assert any("summer-sale" in str(msg.content) and "重新读取" in str(msg.content) for msg in messages)
    assert "ontology_evidence" not in second[-1].payload


@pytest.mark.asyncio
async def test_stale_manifest_does_not_inject_prior_object_references(tmp_path):
    store = SessionStore(tmp_path / "s.sqlite")
    store.append_exchange("t", PRINCIPAL, "旧提问", "旧回答", expected_generation=0)
    store.merge_structured("t", PRINCIPAL, {"business_references": {
        "identity": {**SEMANTIC_CONTEXT["identity"], "version": 0},
        "objects": [{"object_id": "old-secret", "name": "旧对象", "object_type": "campaign"}],
    }}, expected_generation=0)
    memories = []
    def factory(toolkit, memory):
        memories.append(memory)
        return ScriptedAgent(toolkit, memory, [], "你好")
    runtime = AgentScopeRuntime(model=object(), cube_capability=RecordingCubeCapability(),
        ontology_context=SEMANTIC_CONTEXT, session_store=store, agent_factory=factory)
    events = [event async for event in runtime.run_turn("你好", "t", principal_payload())]
    assert events[-1].kind == "completed"
    assert "old-secret" not in str(await memories[0].get_memory())


@pytest.mark.asyncio
async def test_object_context_rejects_records_outside_requested_validity():
    toolkit, state = build_turn_toolkit(
        question="活动详情", principal=PRINCIPAL, request_principal=principal_payload(),
        cube_capability=RecordingCubeCapability(), ontology_capability=RecordingOntologyCapability(),
        action_service=None, semantic_context=None,
    )
    await call_tool_payload(toolkit, "get_object_context", {"object_id": "summer-sale", "valid_on": "2026-09-01"})
    assert "ontology_context" in state.errors
    assert not state.ontology_objects


@pytest.mark.asyncio
async def test_exhausted_agent_does_not_summarize_unfinished_work_or_save_answer(tmp_path):
    class ExhaustedAgent(ScriptedAgent):
        async def reply(self, msg, structured_model=None):
            return await _PublicFinalReActAgent._summarizing(self)

    store = SessionStore(tmp_path / "s.sqlite")
    runtime = AgentScopeRuntime(model=object(), cube_capability=RecordingCubeCapability(),
        session_store=store,
        agent_factory=lambda toolkit, memory: ExhaustedAgent(toolkit, memory, [], "未完成"))
    events = [event async for event in runtime.run_turn("业务分析", "exhausted", principal_payload())]
    assert events[-1].kind == "failed"
    assert events[-1].payload["code"] == "AGENT_ITERATION_LIMIT"
    assert not any(event.kind in {"text_delta", "completed"} for event in events)
    assert not store.load("exhausted", PRINCIPAL).messages
