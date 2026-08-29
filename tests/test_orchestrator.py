from typing import Any

import pytest

from app.agent.orchestrator import build_team_orchestrator
from app.agent.capabilities import CapabilityRegistry, SkillExecutionContext
from app.agent.general_chat import build_general_chat_runner
from app.agent.team_skills import TeamSkillDefinition, TeamSkillRegistry
from app.agent.agentscope_runtime import RuntimeEvent


class FakeRouter:
    def __init__(self, skill_name: str):
        self.skill_name = skill_name

    def route(self, question: str, context: dict[str, Any], registry: TeamSkillRegistry):
        return {
            "route_type": "skill",
            "skill_name": self.skill_name,
            "confidence": 0.99,
            "reason": "fixture",
        }


def registry() -> TeamSkillRegistry:
    return TeamSkillRegistry({
        "cube_data": TeamSkillDefinition(
            name="cube_data", description="Cube 数据", runner="cube_data",
            capabilities=["cube_query"], input_schema="AnalysisPlan", output_type="EvidencePack",
        ),
        "general_chat": TeamSkillDefinition(
            name="general_chat", description="通用对话", runner="general_chat",
            capabilities=[], input_schema="ChatRequest", output_type="ChatResponse",
        ),
    })


@pytest.mark.asyncio
async def test_general_chat_branch_does_not_call_cube():
    calls: list[str] = []

    async def general_runner(context: SkillExecutionContext):
        return {"answer": "你好", "selected_skill": "general_chat"}

    async def cube_runner(context: SkillExecutionContext):
        calls.append("cube")
        return {"answer": "cube"}

    graph = build_team_orchestrator(
        router=FakeRouter("general_chat"),
        team_registry=registry(),
        skill_runners={"general_chat": general_runner, "cube_data": cube_runner},
        capability_registry=CapabilityRegistry({"cube_query": object()}),
    )
    result = await graph.ainvoke({"question": "你好"})
    assert result["team_skill"] == "general_chat"
    assert calls == []


@pytest.mark.asyncio
async def test_cube_question_enters_existing_cube_graph():
    calls: list[str] = []

    async def cube_runner(context: SkillExecutionContext):
        calls.append(context.state["question"])
        return {"answer": "cube result"}

    graph = build_team_orchestrator(
        router=FakeRouter("cube_data"),
        team_registry=registry(),
        skill_runners={"cube_data": cube_runner},
        capability_registry=CapabilityRegistry({"cube_query": object()}),
    )
    result = await graph.ainvoke({"question": "查询销售额"})
    assert result["team_skill"] == "cube_data"
    assert calls == ["查询销售额"]


@pytest.mark.asyncio
async def test_general_chat_runner_does_not_require_cube_context():
    class FakeLlm:
        async def astream(self, messages):
            assert "Cube" not in messages[0][1]
            class Chunk:
                content = "这是通用回答"
            yield Chunk()

    result = await build_general_chat_runner(FakeLlm())(
        SkillExecutionContext(state={"question": "你好"}, config={}, capabilities={})
    )
    assert result == {
        "answer": "这是通用回答",
        "text_chunks": ["这是通用回答"],
        "selected_skill": "general_chat",
    }


@pytest.mark.asyncio
async def test_general_chat_runner_emits_answer_chunks(monkeypatch):
    events: list[str] = []

    async def dispatch(name, data, *, config=None):
        assert name == "text_delta"
        events.append(data["text"])

    monkeypatch.setattr("app.streaming.adispatch_custom_event", dispatch)

    class FakeChunk:
        def __init__(self, content):
            self.content = content

    class StreamingLlm:
        async def astream(self, messages):
            for content in ("这是", "流式", "回答"):
                yield FakeChunk(content)

    result = await build_general_chat_runner(StreamingLlm())(
        SkillExecutionContext(state={"question": "你好"}, config={}, capabilities={})
    )

    assert result["answer"] == "这是流式回答"
    assert events == ["这是", "流式", "回答"]


@pytest.mark.asyncio
async def test_orchestrator_keeps_compact_context_for_follow_up_turns():
    async def general_runner(context: SkillExecutionContext):
        return {
            "answer": "已回答",
            "selected_skill": "general_chat",
            "semantic_context": {"date_range": ["2026-07-01", "2026-07-31"]},
        }

    graph = build_team_orchestrator(
        router=FakeRouter("general_chat"),
        team_registry=registry(),
        skill_runners={"general_chat": general_runner},
        capability_registry=CapabilityRegistry({}),
    )

    result = await graph.ainvoke({"question": "查询7月数据"})

    assert result["conversation_context"]["last_question"] == "查询7月数据"
    assert "last_answer" not in result["conversation_context"]
    assert result["conversation_context"]["semantic_context"] == {"date_range": ["2026-07-01", "2026-07-31"]}


def test_runtime_event_contract_uses_frontend_event_names():
    allowed = {"status", "trace", "text_delta", "evidence", "visualization", "completed", "failed"}
    assert RuntimeEvent(kind="status", payload={"message": "routing"}).kind in allowed
