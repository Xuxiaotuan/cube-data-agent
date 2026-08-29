from __future__ import annotations

from threading import get_ident
from typing import Any

import pytest

from app.agent.capabilities import CapabilityRegistry
from app.agent.agentscope_runtime import AgentScopeRuntime, RuntimeEvent
from app.agent.agentscope_messages import UserTurn
from app.agent.session_store import SessionStore
from app.cube.catalog import SemanticCatalog
from app.cube.client import CubeClientError
from app.cube.workflow import build_cube_data_workflow


class FakeRouter:
    def __init__(self, skill_name: str):
        self.skill_name = skill_name
        self.calls: list[dict[str, Any]] = []

    def route(self, question: str, context: dict[str, Any], registry: Any):
        self.calls.append({"question": question, "context": context})
        return {"route_type": "skill", "skill_name": self.skill_name}


class FakeTeamRegistry:
    def get(self, name: str):
        return type("Skill", (), {"runner": name, "capabilities": ["cube_query"] if name == "cube_data" else []})()


class TrackingCapabilityRegistry(CapabilityRegistry):
    def __init__(self, capabilities: dict[str, Any]):
        super().__init__(capabilities)
        self.calls: list[list[str]] = []

    def resolve(self, names: list[str]) -> dict[str, Any]:
        self.calls.append(names)
        return super().resolve(names)


async def collect(runtime: AgentScopeRuntime, question: str, thread_id: str = "thread-1"):
    return await collect_with_principal(
        runtime,
        question,
        {"role": "analyst", "region": "east"},
        thread_id,
    )


async def collect_with_principal(
    runtime: AgentScopeRuntime,
    question: str,
    principal: dict[str, str | None],
    thread_id: str = "thread-1",
):
    return [event async for event in runtime.run_turn(question, thread_id, principal)]


@pytest.mark.asyncio
async def test_ordinary_question_routes_without_cube_query_and_forwards_text_chunks(tmp_path):
    router = FakeRouter("general_chat")
    cube_calls: list[Any] = []
    capabilities = TrackingCapabilityRegistry({"cube_query": object()})

    async def general_chat(context):
        return {
            "answer": "你好，这是一个分段回答",
            "text_chunks": ["你好，", "这是一个分段回答"],
            "selected_skill": "general_chat",
        }

    async def cube_data(context):
        cube_calls.append(context)
        return {"answer": "不应调用"}

    runtime = AgentScopeRuntime(
        router=router,
        team_registry=FakeTeamRegistry(),
        skill_runners={"general_chat": general_chat, "cube_data": cube_data},
        capability_registry=capabilities,
        session_store=SessionStore(tmp_path / "sessions.sqlite"),
    )
    events = await collect(runtime, "你好")

    assert router.calls[0]["question"] == "你好"
    assert cube_calls == []
    assert all("cube_query" not in names for names in capabilities.calls)
    assert all("cube_query" not in event.payload for event in events)
    assert [event.payload["text"] for event in events if event.kind == "text_delta"] == [
        "你好，", "这是一个分段回答"
    ]
    assert [event.kind for event in events[:5]] == ["status", "trace", "trace", "status", "trace"]
    assert events[-1].kind == "completed"


@pytest.mark.asyncio
async def test_cube_question_routes_to_cube_runner_and_exposes_structured_query(tmp_path):
    router = FakeRouter("cube_data")
    cube_calls: list[Any] = []
    cube = object()
    capabilities = TrackingCapabilityRegistry({"cube_query": cube})

    async def cube_data(context):
        cube_calls.append(context)
        return {"answer": "销售额为 100", "cube_query": {"measures": ["sales.amount"]}, "semantic_context": {"date_range": ["2026-08-01", "2026-08-31"]}}

    runtime = AgentScopeRuntime(
        router=router,
        team_registry=FakeTeamRegistry(),
        skill_runners={"cube_data": cube_data},
        capability_registry=capabilities,
        session_store=SessionStore(tmp_path / "sessions.sqlite"),
    )
    events = await collect(runtime, "查询销售额")

    assert len(cube_calls) == 1
    assert cube_calls[0].state["question"] == "查询销售额"
    assert cube_calls[0].capabilities == {"cube_query": cube}
    assert capabilities.calls == [["cube_query"]]
    complete = next(event for event in events if event.kind == "completed")
    assert complete.payload["cube_query"] == {"measures": ["sales.amount"]}


@pytest.mark.asyncio
async def test_runtime_memory_keeps_user_questions_and_structured_context_but_not_answer(tmp_path):
    router = FakeRouter("general_chat")

    async def general_chat(context):
        return {"answer": "这是 AI 的回答，不应成为下一轮用户事实", "semantic_context": {"date_range": ["2026-08-01", "2026-08-31"]}}

    runtime = AgentScopeRuntime(
        router=router,
        team_registry=FakeTeamRegistry(),
        skill_runners={"general_chat": general_chat},
        session_store=SessionStore(tmp_path / "sessions.sqlite"),
    )
    await collect(runtime, "八月数据")
    session = runtime.session_store.load("thread-1")

    assert session.messages == ["八月数据"]
    assert session.structured == {
        "request_principal": {"role": "analyst", "region": "east"},
        "last_question": "八月数据",
        "last_skill": "general_chat",
        "pending_clarification": False,
        "semantic_context": {"date_range": ["2026-08-01", "2026-08-31"]},
    }
    assert router.calls[0]["context"]["request_principal"] == {
        "role": "analyst",
        "region": "east",
    }
    assert "这是 AI 的回答，不应成为下一轮用户事实" not in session.messages


@pytest.mark.asyncio
async def test_follow_up_reads_and_merges_current_structured_context(tmp_path):
    router = FakeRouter("general_chat")
    runner_calls: list[Any] = []

    async def general_chat(context):
        runner_calls.append(context)
        if len(runner_calls) == 1:
            return {
                "answer": "请补充",
                "needs_clarification": True,
                "semantic_context": {"date_range": ["2026-08-01", "2026-08-31"]},
            }
        return {"answer": "已完成"}

    runtime = AgentScopeRuntime(
        router=router,
        team_registry=FakeTeamRegistry(),
        skill_runners={"general_chat": general_chat},
        session_store=SessionStore(tmp_path / "sessions.sqlite"),
    )
    await collect(runtime, "八月数据")
    second_principal = {"role": "manager", "region": "west"}
    await collect_with_principal(runtime, "改成九月", second_principal)

    assert router.calls[1]["context"] == {
        "messages": ["八月数据"],
        "request_principal": second_principal,
        "last_question": "八月数据",
        "last_skill": "general_chat",
        "pending_clarification": True,
        "semantic_context": {"date_range": ["2026-08-01", "2026-08-31"]},
    }
    assert runner_calls[1].state["semantic_context"] == {
        "date_range": ["2026-08-01", "2026-08-31"],
    }
    assert runtime.session_store.load("thread-1").structured == {
        "request_principal": second_principal,
        "last_question": "改成九月",
        "last_skill": "general_chat",
        "pending_clarification": False,
        "semantic_context": {"date_range": ["2026-08-01", "2026-08-31"]},
    }


@pytest.mark.parametrize("question", ["重置", "重新开始", "清空上下文"])
@pytest.mark.asyncio
async def test_reset_short_circuits_cube_workflow_and_clears_session_context(
    tmp_path,
    question,
):
    class NeverCalledCubeClient:
        async def load(self, query):
            raise AssertionError("reset must not execute a Cube query")

    def never_called_planner(question, context):
        raise AssertionError("reset must not build a plan from prior context")

    catalog = SemanticCatalog.from_meta(
        {
            "cubes": [
                {
                    "name": "sales",
                    "type": "view",
                    "measures": [{"name": "sales.net_revenue", "meta": {}}],
                    "dimensions": [{"name": "sales.order_date", "meta": {}}],
                }
            ]
        }
    )
    workflow = build_cube_data_workflow(
        llm=object(),
        cube_client=NeverCalledCubeClient(),
        catalog=catalog,
        planner=never_called_planner,
    )

    async def cube_data(context):
        return await workflow(context.state)

    store = SessionStore(tmp_path / "sessions.sqlite")
    store.append_user_turn(
        "thread-1",
        UserTurn(
            question="查询八月销售额",
            principal={"role": "analyst", "region": "east"},
        ),
    )
    store.merge_structured(
        "thread-1",
        {
            "last_skill": "cube_data",
            "semantic_context": {
                "view": "sales",
                "metric_concept": "销售额",
                "date_range": ["2026-08-01", "2026-08-31"],
            },
        },
    )
    runtime = AgentScopeRuntime(
        router=FakeRouter("cube_data"),
        team_registry=FakeTeamRegistry(),
        skill_runners={"cube_data": cube_data},
        capability_registry=CapabilityRegistry({"cube_query": object()}),
        session_store=store,
    )

    events = await collect(runtime, question)

    completed_events = [event for event in events if event.kind == "completed"]
    assert completed_events, events
    completed = completed_events[0]
    assert completed.payload["semantic_context"] == {}
    assert completed.payload["needs_clarification"] is True
    assert "已清空" in completed.payload["answer"]
    assert "analysis_plan" not in completed.payload
    assert "cube_query" not in completed.payload
    assert "2026-08-01" not in str(completed.payload)
    assert store.load("thread-1").structured["semantic_context"] == {}


@pytest.mark.asyncio
async def test_sync_router_runs_off_the_event_loop_thread(tmp_path):
    class ThreadRecordingRouter(FakeRouter):
        def route(self, question, context, registry):
            self.thread_id = get_ident()
            return super().route(question, context, registry)

    router = ThreadRecordingRouter("general_chat")

    async def general_chat(context):
        return {"answer": "ok"}

    event_loop_thread = get_ident()
    runtime = AgentScopeRuntime(
        router=router,
        team_registry=FakeTeamRegistry(),
        skill_runners={"general_chat": general_chat},
        session_store=SessionStore(tmp_path / "sessions.sqlite"),
    )

    await collect(runtime, "你好")

    assert router.thread_id != event_loop_thread


@pytest.mark.asyncio
async def test_runtime_awaits_an_async_router_without_calling_sync_route(tmp_path):
    class AsyncRouter:
        def route(self, question, context, registry):
            raise AssertionError("sync route must not be called")

        async def aroute(self, question, context, registry):
            return {"route_type": "skill", "skill_name": "general_chat"}

    async def general_chat(context):
        return {"answer": "ok"}

    runtime = AgentScopeRuntime(
        router=AsyncRouter(),
        team_registry=FakeTeamRegistry(),
        skill_runners={"general_chat": general_chat},
        session_store=SessionStore(tmp_path / "sessions.sqlite"),
    )

    events = await collect(runtime, "你好")

    assert events[-1].kind == "completed"
    assert events[-1].payload["answer"] == "ok"


@pytest.mark.asyncio
async def test_runner_failure_emits_trace_then_failed_without_completed(tmp_path):
    async def broken_runner(context):
        raise RuntimeError("runner unavailable")

    runtime = AgentScopeRuntime(
        router=FakeRouter("general_chat"),
        team_registry=FakeTeamRegistry(),
        skill_runners={"general_chat": broken_runner},
        session_store=SessionStore(tmp_path / "sessions.sqlite"),
    )

    events = await collect(runtime, "你好")

    assert events[-2].kind == "trace"
    assert events[-2].payload["step"]["status"] == "failed"
    assert events[-1] == RuntimeEvent(
        kind="failed",
        payload={"code": "RUNTIME_ERROR", "message": "运行时发生错误，请稍后重试。"},
    )
    assert runtime.session_store.load("thread-1").structured == {
        "request_principal": {"role": "analyst", "region": "east"},
    }
    assert all(event.kind != "completed" for event in events)


@pytest.mark.parametrize(
    "runner_result",
    [
        {"answer": "invalid", "semantic_context": "not-a-mapping"},
        {"answer": "invalid", "text_chunks": ["valid", 1]},
    ],
)
@pytest.mark.asyncio
async def test_runner_postprocessing_failure_replaces_completed_trace_with_failed(
    tmp_path,
    runner_result,
):
    async def invalid_result(context):
        return runner_result

    runtime = AgentScopeRuntime(
        router=FakeRouter("general_chat"),
        team_registry=FakeTeamRegistry(),
        skill_runners={"general_chat": invalid_result},
        session_store=SessionStore(tmp_path / "sessions.sqlite"),
    )

    events = await collect(runtime, "你好")

    runner_trace_statuses = [
        event.payload["step"]["status"]
        for event in events
        if event.kind == "trace" and event.payload["step"]["id"] == "runner"
    ]
    assert runner_trace_statuses == ["started", "failed"]
    assert events[-1] == RuntimeEvent(
        kind="failed",
        payload={"code": "RUNTIME_ERROR", "message": "运行时发生错误，请稍后重试。"},
    )
    assert runtime.session_store.load("thread-1").structured == {
        "request_principal": {"role": "analyst", "region": "east"},
    }


@pytest.mark.asyncio
async def test_missing_runner_emits_runner_failed_trace(tmp_path):
    runtime = AgentScopeRuntime(
        router=FakeRouter("general_chat"),
        team_registry=FakeTeamRegistry(),
        skill_runners={},
        session_store=SessionStore(tmp_path / "sessions.sqlite"),
    )

    events = await collect(runtime, "你好")

    runner_trace_statuses = [
        event.payload["step"]["status"]
        for event in events
        if event.kind == "trace" and event.payload["step"]["id"] == "runner"
    ]
    assert runner_trace_statuses == ["started", "failed"]
    assert events[-1] == RuntimeEvent(
        kind="failed",
        payload={
            "code": "INVALID_REQUEST",
            "message": "请求无法处理，请检查输入或运行配置。",
        },
    )


@pytest.mark.asyncio
async def test_declared_capability_requires_registry(tmp_path):
    runner_calls: list[Any] = []

    async def cube_data(context):
        runner_calls.append(context)
        return {"answer": "must not run"}

    runtime = AgentScopeRuntime(
        router=FakeRouter("cube_data"),
        team_registry=FakeTeamRegistry(),
        skill_runners={"cube_data": cube_data},
        session_store=SessionStore(tmp_path / "sessions.sqlite"),
    )

    events = await collect(runtime, "查询销售额")

    assert runner_calls == []
    assert events[-2].payload["step"]["status"] == "failed"
    assert events[-1] == RuntimeEvent(
        kind="failed",
        payload={
            "code": "INVALID_REQUEST",
            "message": "请求无法处理，请检查输入或运行配置。",
        },
    )


@pytest.mark.parametrize(
    ("exception", "expected"),
    [
        (
            CubeClientError("CUBE_TIMEOUT", "database password=secret"),
            {"code": "CUBE_TIMEOUT", "message": "数据服务暂时不可用，请稍后重试。"},
        ),
        (
            ValueError("api key=secret"),
            {"code": "INVALID_REQUEST", "message": "请求无法处理，请检查输入或运行配置。"},
        ),
        (
            RuntimeError("token=secret"),
            {"code": "RUNTIME_ERROR", "message": "运行时发生错误，请稍后重试。"},
        ),
    ],
)
@pytest.mark.asyncio
async def test_failures_use_safe_public_error_messages(tmp_path, exception, expected):
    async def broken_runner(context):
        raise exception

    runtime = AgentScopeRuntime(
        router=FakeRouter("general_chat"),
        team_registry=FakeTeamRegistry(),
        skill_runners={"general_chat": broken_runner},
        session_store=SessionStore(tmp_path / "sessions.sqlite"),
    )

    events = await collect(runtime, "你好")

    assert events[-1] == RuntimeEvent(kind="failed", payload=expected)
    assert "secret" not in events[-1].payload["message"]


def test_runtime_event_has_stable_kind_and_payload_shape():
    event = RuntimeEvent(kind="text_delta", payload={"text": "片段"})
    assert event.kind == "text_delta"
    assert event.payload == {"text": "片段"}
