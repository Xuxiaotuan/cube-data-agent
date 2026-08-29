import asyncio
from types import SimpleNamespace

import pytest

from app.agent.agentscope_runtime import AgentScopeRuntime
from app.agent.capabilities import CapabilityRegistry, SkillExecutionContext
from app.agent.session_store import SessionStore
from app.agent.team_skills import TeamSkillDefinition, TeamSkillRegistry
from app.cube.capability import CubeCapability, build_cube_runner
from app.cube.contracts import EvidencePack, ResultEvidence


class FakeCubeClient:
    def __init__(self):
        self.meta_calls = 0
        self.tokens: list[str] = []

    async def get_meta(self):
        self.meta_calls += 1
        return {
            "cubes": [
                {
                    "name": "sales",
                    "type": "view",
                    "measures": [{"name": "sales.net_revenue", "meta": {}}],
                    "dimensions": [{"name": "sales.order_date", "meta": {}}],
                }
            ]
        }

    def token_context(self, token):
        class Context:
            def __enter__(inner_self):
                self.tokens.append(token)

            def __exit__(inner_self, *_):
                return False

        return Context()


@pytest.mark.asyncio
async def test_cube_capability_loads_metadata_only_when_invoked(monkeypatch):
    client = FakeCubeClient()
    graph_calls = []

    async def fake_invoke(state, config=None):
        graph_calls.append((state, config))
        return {"answer": "ok"}

    monkeypatch.setattr(
        "app.cube.capability.build_cube_data_graph",
        lambda **kwargs: SimpleNamespace(ainvoke=fake_invoke),
    )
    capability = CubeCapability(
        settings=SimpleNamespace(cube_token_ttl_seconds=300, cube_api_secret="secret"),
        client=client,
        llm=object(),
        checkpointer=object(),
        answerer=object(),
        allowed_views={"sales"},
    )

    assert client.meta_calls == 0
    result = await capability.invoke(
        {"question": "q"}, {}, SimpleNamespace(role="admin", region=None)
    )

    assert result == {"answer": "ok"}
    assert client.meta_calls == 1
    assert len(client.tokens) == 1
    assert graph_calls[0][0]["question"] == "q"


@pytest.mark.asyncio
async def test_cube_runner_preserves_structured_cube_result(monkeypatch, tmp_path):
    client = FakeCubeClient()
    evidence_pack = EvidencePack(
        intent="metric_lookup",
        row_count=1,
        result_sets=[
            ResultEvidence(
                query_id="main",
                purpose="销售额",
                rows=[{"sales.net_revenue": "100"}],
                row_count=1,
            )
        ],
    )
    graph_result = {
        "answer": "销售额为 100",
        "evidence_pack": evidence_pack,
        "semantic_context": {"date_range": ["2026-08-01", "2026-08-31"]},
        "cube_query": {"measures": ["sales.net_revenue"]},
        "cube_queries": [
            {"name": "main", "query": {"measures": ["sales.net_revenue"]}}
        ],
    }

    async def fake_invoke(state, config=None):
        assert state["question"] == "查询八月销售额"
        assert config == {"configurable": {"thread_id": "thread-1"}}
        return graph_result

    monkeypatch.setattr(
        "app.cube.capability.build_cube_data_graph",
        lambda **kwargs: SimpleNamespace(ainvoke=fake_invoke),
    )
    capability = CubeCapability(
        settings=SimpleNamespace(cube_token_ttl_seconds=300, cube_api_secret="secret"),
        client=client,
        llm=object(),
        checkpointer=object(),
        answerer=object(),
        allowed_views={"sales"},
    )

    class CubeRouter:
        def route(self, question, context, registry):
            return {"route_type": "skill", "skill_name": "cube_data"}

    registry = TeamSkillRegistry(
        {
            "cube_data": TeamSkillDefinition(
                name="cube_data",
                description="Cube 数据",
                runner="cube_data",
                capabilities=["cube_query"],
                input_schema="AnalysisPlan",
                output_type="EvidencePack",
            )
        }
    )
    runtime = AgentScopeRuntime(
        router=CubeRouter(),
        team_registry=registry,
        skill_runners={"cube_data": build_cube_runner()},
        capability_registry=CapabilityRegistry({"cube_query": capability}),
        session_store=SessionStore(tmp_path / "sessions.sqlite"),
    )
    events = [
        event
        async for event in runtime.run_turn(
            "查询八月销售额",
            "thread-1",
            {"role": "admin", "region": None},
        )
    ]
    result = next(event for event in events if event.kind == "completed").payload

    assert {key: result[key] for key in graph_result} == graph_result
    assert result["evidence_pack"] is evidence_pack
    assert result["semantic_context"] == {
        "date_range": ["2026-08-01", "2026-08-31"]
    }
    assert result["cube_query"] == {"measures": ["sales.net_revenue"]}
    assert result["cube_queries"][0]["name"] == "main"
    evidence = next(event for event in events if event.kind == "evidence")
    assert evidence.payload["evidence_pack"] is evidence_pack


@pytest.mark.asyncio
async def test_cube_runner_rejects_missing_principal_before_cube_access(monkeypatch):
    client = FakeCubeClient()
    graph_builds = []
    monkeypatch.setattr(
        "app.cube.capability.build_cube_data_graph",
        lambda **kwargs: graph_builds.append(kwargs),
    )
    capability = CubeCapability(
        settings=SimpleNamespace(cube_token_ttl_seconds=300, cube_api_secret="secret"),
        client=client,
        llm=object(),
        checkpointer=object(),
        answerer=object(),
        allowed_views={"sales"},
    )

    with pytest.raises(RuntimeError, match="request principal"):
        await build_cube_runner()(
            SkillExecutionContext(
                state={"question": "查询八月销售额", "request_principal": {}},
                config={},
                capabilities={"cube_query": capability},
            )
        )

    assert client.meta_calls == 0
    assert graph_builds == []


@pytest.mark.asyncio
async def test_cube_runtime_emits_first_answer_chunk_before_cube_finishes(
    monkeypatch,
    tmp_path,
):
    allow_finish = asyncio.Event()
    finished = asyncio.Event()

    def build_fake_graph(**kwargs):
        emit_text = kwargs["text_emitter"]

        async def fake_invoke(state, config=None):
            await emit_text("第一块")
            await allow_finish.wait()
            await emit_text("第二块")
            finished.set()
            return {
                "answer": "第一块第二块",
                "evidence_pack": EvidencePack(intent="metric_lookup"),
                "semantic_context": {},
                "cube_query": {"measures": ["sales.net_revenue"]},
                "cube_queries": [
                    {
                        "name": "main",
                        "query": {"measures": ["sales.net_revenue"]},
                    }
                ],
            }

        return SimpleNamespace(ainvoke=fake_invoke)

    monkeypatch.setattr("app.cube.capability.build_cube_data_graph", build_fake_graph)

    class CubeRouter:
        def route(self, question, context, registry):
            return {"route_type": "skill", "skill_name": "cube_data"}

    registry = TeamSkillRegistry(
        {
            "cube_data": TeamSkillDefinition(
                name="cube_data",
                description="Cube 数据",
                runner="cube_data",
                capabilities=["cube_query"],
                input_schema="AnalysisPlan",
                output_type="EvidencePack",
            )
        }
    )
    cube = CubeCapability(
        settings=SimpleNamespace(cube_token_ttl_seconds=300, cube_api_secret="secret"),
        client=FakeCubeClient(),
        llm=object(),
        checkpointer=object(),
        answerer=object(),
        allowed_views={"sales"},
    )
    runtime = AgentScopeRuntime(
        router=CubeRouter(),
        team_registry=registry,
        skill_runners={"cube_data": build_cube_runner()},
        capability_registry=CapabilityRegistry({"cube_query": cube}),
        session_store=SessionStore(tmp_path / "sessions.sqlite"),
    )
    events = []
    first_delta_seen = asyncio.Event()

    async def collect_events():
        async for event in runtime.run_turn(
            "查询八月销售额",
            "thread-1",
            {"role": "admin", "region": None},
        ):
            events.append(event)
            if event.kind == "text_delta":
                first_delta_seen.set()

    collector = asyncio.create_task(collect_events())
    try:
        await asyncio.wait_for(first_delta_seen.wait(), timeout=0.5)
        assert not finished.is_set()
        assert all(event.kind != "completed" for event in events)
    finally:
        allow_finish.set()
        await collector

    assert [
        event.payload["text"] for event in events if event.kind == "text_delta"
    ] == ["第一块", "第二块"]
    assert events[-1].kind == "completed"
