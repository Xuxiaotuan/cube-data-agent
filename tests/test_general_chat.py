import asyncio

import pytest

from app.agent.capabilities import SkillExecutionContext
from app.agent.agentscope_runtime import AgentScopeRuntime
from app.agent.general_chat import build_general_chat_runner
from app.agent.session_store import SessionStore
from app.agent.team_skills import TeamSkillDefinition, TeamSkillRegistry


class FakeChunk:
    def __init__(self, content):
        self.content = content


class FakeStreamingModel:
    async def astream(self, messages):
        assert messages[0][0] == "system"
        assert messages[1] == ("human", "你好")
        for content in ("这是", [{"text": "真实"}], "流式回答"):
            yield FakeChunk(content)


@pytest.mark.asyncio
async def test_general_chat_returns_the_models_original_stream_chunks():
    result = await build_general_chat_runner(FakeStreamingModel())(
        SkillExecutionContext(
            state={"question": "你好"},
            config={},
            capabilities={},
        )
    )

    assert result == {
        "answer": "这是真实流式回答",
        "text_chunks": ["这是", "真实", "流式回答"],
        "selected_skill": "general_chat",
    }
    assert all(key not in result for key in ("cube_query", "cube_queries", "evidence_pack"))


@pytest.mark.asyncio
async def test_agentscope_runtime_forwards_real_general_chat_chunks(tmp_path):
    class GeneralChatRouter:
        def route(self, question, context, registry):
            return {"route_type": "skill", "skill_name": "general_chat"}

    registry = TeamSkillRegistry(
        {
            "general_chat": TeamSkillDefinition(
                name="general_chat",
                description="通用对话",
                runner="general_chat",
                capabilities=[],
                input_schema="ChatRequest",
                output_type="ChatResponse",
            )
        }
    )
    runtime = AgentScopeRuntime(
        router=GeneralChatRouter(),
        team_registry=registry,
        skill_runners={
            "general_chat": build_general_chat_runner(FakeStreamingModel())
        },
        session_store=SessionStore(tmp_path / "sessions.sqlite"),
    )

    events = [
        event
        async for event in runtime.run_turn(
            "你好",
            "thread-1",
            {"role": "admin", "region": None},
        )
    ]

    assert [
        event.payload["text"] for event in events if event.kind == "text_delta"
    ] == ["这是", "真实", "流式回答"]
    completed = next(event for event in events if event.kind == "completed")
    assert completed.payload["answer"] == "这是真实流式回答"
    assert all(
        key not in completed.payload
        for key in ("cube_query", "cube_queries", "evidence_pack")
    )


@pytest.mark.asyncio
async def test_runtime_emits_first_general_chat_chunk_before_model_finishes(tmp_path):
    class BlockingStreamingModel:
        def __init__(self):
            self.allow_finish = asyncio.Event()
            self.finished = asyncio.Event()

        async def astream(self, messages):
            yield FakeChunk("第一块")
            await self.allow_finish.wait()
            yield FakeChunk("第二块")
            self.finished.set()

    class GeneralChatRouter:
        def route(self, question, context, registry):
            return {"route_type": "skill", "skill_name": "general_chat"}

    registry = TeamSkillRegistry(
        {
            "general_chat": TeamSkillDefinition(
                name="general_chat",
                description="通用对话",
                runner="general_chat",
                capabilities=[],
                input_schema="ChatRequest",
                output_type="ChatResponse",
            )
        }
    )
    model = BlockingStreamingModel()
    runtime = AgentScopeRuntime(
        router=GeneralChatRouter(),
        team_registry=registry,
        skill_runners={"general_chat": build_general_chat_runner(model)},
        session_store=SessionStore(tmp_path / "sessions.sqlite"),
    )
    events = []
    first_delta_seen = asyncio.Event()

    async def collect_events():
        async for event in runtime.run_turn(
            "你好",
            "thread-1",
            {"role": "admin", "region": None},
        ):
            events.append(event)
            if event.kind == "text_delta":
                first_delta_seen.set()

    collector = asyncio.create_task(collect_events())
    try:
        await asyncio.wait_for(first_delta_seen.wait(), timeout=0.5)
        assert not model.finished.is_set()
        assert all(event.kind != "completed" for event in events)
    finally:
        model.allow_finish.set()
        await collector

    delta_indexes = [
        index for index, event in enumerate(events) if event.kind == "text_delta"
    ]
    runner_completed_index = next(
        index
        for index, event in enumerate(events)
        if event.kind == "trace"
        and event.payload["step"]["id"] == "runner"
        and event.payload["step"]["status"] == "completed"
    )
    assert [events[index].payload["text"] for index in delta_indexes] == [
        "第一块",
        "第二块",
    ]
    assert delta_indexes[-1] < runner_completed_index
    assert events[-1].kind == "completed"
