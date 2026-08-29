from __future__ import annotations

from typing import Any

import pytest

from app.agent.capabilities import CapabilityRegistry
from app.agent.agentscope_runtime import AgentScopeRuntime, RuntimeEvent
from app.agent.session_store import SessionStore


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
    return [event async for event in runtime.run_turn(question, thread_id, {"role": "analyst", "region": "east"})]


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
    async def general_chat(context):
        return {"answer": "这是 AI 的回答，不应成为下一轮用户事实", "semantic_context": {"date_range": ["2026-08-01", "2026-08-31"]}}

    runtime = AgentScopeRuntime(
        router=FakeRouter("general_chat"),
        team_registry=FakeTeamRegistry(),
        skill_runners={"general_chat": general_chat},
        session_store=SessionStore(tmp_path / "sessions.sqlite"),
    )
    await collect(runtime, "八月数据")
    session = runtime.session_store.load("thread-1")

    assert session.messages == ["八月数据"]
    assert session.structured == {"date_range": ["2026-08-01", "2026-08-31"]}
    assert "这是 AI 的回答，不应成为下一轮用户事实" not in session.messages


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
        payload={"code": "RUNTIME_ERROR", "message": "runner unavailable"},
    )
    assert all(event.kind != "completed" for event in events)


@pytest.mark.parametrize(
    ("runner_result", "message"),
    [
        ({"answer": "invalid", "semantic_context": "not-a-mapping"}, "semantic_context must be a mapping"),
        ({"answer": "invalid", "text_chunks": ["valid", 1]}, "text_chunks must be a list of strings"),
    ],
)
@pytest.mark.asyncio
async def test_runner_postprocessing_failure_replaces_completed_trace_with_failed(
    tmp_path,
    runner_result,
    message,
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
        payload={"code": "RUNTIME_ERROR", "message": message},
    )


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
            "code": "RUNTIME_ERROR",
            "message": "no runner registered for team skill: general_chat",
        },
    )


def test_runtime_event_has_stable_kind_and_payload_shape():
    event = RuntimeEvent(kind="text_delta", payload={"text": "片段"})
    assert event.kind == "text_delta"
    assert event.payload == {"text": "片段"}
