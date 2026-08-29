import pytest

from app.agent.router import SkillRouter
from app.agent.team_skills import TeamSkillDefinition, TeamSkillRegistry


def fixture_team_skill_registry() -> TeamSkillRegistry:
    return TeamSkillRegistry({
        "cube_data": TeamSkillDefinition(
            name="cube_data",
            description="Cube 数据分析",
            runner="cube_data",
            capabilities=["cube_query"],
            input_schema="AnalysisPlan",
            output_type="EvidencePack",
        ),
        "general_chat": TeamSkillDefinition(
            name="general_chat",
            description="通用对话",
            runner="general_chat",
            capabilities=[],
            input_schema="ChatRequest",
            output_type="ChatResponse",
        ),
    })


class FakeClassifier:
    def __init__(self, decisions: dict[str, str]):
        self.decisions = decisions

    def __call__(self, question: str, context: dict, registry: TeamSkillRegistry):
        return {
            "route_type": "skill",
            "skill_name": self.decisions[question],
            "confidence": 0.99,
            "reason": "fixture",
        }


def test_router_selects_cube_data_for_metric_question():
    router = SkillRouter(classifier=FakeClassifier({"查询2026年7月销售额": "cube_data"}))
    decision = router.route("查询2026年7月销售额", {}, fixture_team_skill_registry())
    assert decision.skill_name == "cube_data"


def test_router_selects_general_chat_without_cube_capability():
    router = SkillRouter(classifier=FakeClassifier({"帮我写一封请假邮件": "general_chat"}))
    decision = router.route("帮我写一封请假邮件", {}, fixture_team_skill_registry())
    assert decision.skill_name == "general_chat"
    assert fixture_team_skill_registry().get("general_chat").capabilities == []


@pytest.mark.asyncio
async def test_llm_router_uses_async_structured_model_without_sync_adapter():
    class FakeStructuredModel:
        def __init__(self):
            self.calls = []

        async def ainvoke_structured(self, schema, messages):
            self.calls.append((schema, messages))
            return schema(
                route_type="skill",
                skill_name="general_chat",
                confidence=0.98,
                reason="fixture",
            )

    model = FakeStructuredModel()
    router = SkillRouter.from_llm(model)

    decision = await router.aroute(
        "帮我写一封请假邮件",
        {},
        fixture_team_skill_registry(),
    )

    assert decision.skill_name == "general_chat"
    assert model.calls[0][0].__name__ == "RouteDecision"
    assert "可用 Skill" in model.calls[0][1][0][1]
