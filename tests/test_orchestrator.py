from typing import Any

import pytest

from app.agent.orchestrator import build_team_orchestrator
from app.agent.team_skills import TeamSkillDefinition, TeamSkillRegistry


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

    async def general_runner(state):
        return {"answer": "你好", "selected_skill": "general_chat"}

    async def cube_runner(state):
        calls.append("cube")
        return {"answer": "cube"}

    graph = build_team_orchestrator(
        router=FakeRouter("general_chat"),
        team_registry=registry(),
        skill_runners={"general_chat": general_runner, "cube_data": cube_runner},
    )
    result = await graph.ainvoke({"question": "你好"})
    assert result["team_skill"] == "general_chat"
    assert calls == []


@pytest.mark.asyncio
async def test_cube_question_enters_existing_cube_graph():
    calls: list[str] = []

    async def cube_runner(state):
        calls.append(state["question"])
        return {"answer": "cube result"}

    graph = build_team_orchestrator(
        router=FakeRouter("cube_data"),
        team_registry=registry(),
        skill_runners={"cube_data": cube_runner},
    )
    result = await graph.ainvoke({"question": "查询销售额"})
    assert result["team_skill"] == "cube_data"
    assert calls == ["查询销售额"]
