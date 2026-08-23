from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from langgraph.graph import END, START, StateGraph
from langchain_core.runnables import RunnableConfig

from app.agent.router import RouteDecision
from app.agent.team_skills import TeamSkillRegistry
from app.state import AgentState


SkillRunner = Callable[[AgentState, RunnableConfig], Awaitable[dict[str, Any]]]


def build_team_orchestrator(
    *,
    router: Any,
    team_registry: TeamSkillRegistry,
    skill_runners: dict[str, SkillRunner],
    checkpointer: Any | None = None,
):
    """Build the thin top-level graph that dispatches team Skills."""

    def route_request(state: AgentState) -> AgentState:
        decision = RouteDecision.model_validate(
            router.route(
                state["question"],
                state.get("conversation_context", {}),
                team_registry,
            )
        )
        return {
            "route_type": decision.route_type,
            "team_skill": decision.skill_name,
            "route_confidence": decision.confidence,
            "route_reason": decision.reason,
        }

    async def dispatch_skill(state: AgentState, config: RunnableConfig) -> AgentState:
        if state.get("route_type") != "skill":
            return {
                "answer": "我暂时无法判断应该使用哪个团队能力，请补充你的目标。",
                "needs_clarification": True,
            }
        skill_name = state.get("team_skill")
        if not skill_name:
            raise ValueError("skill route requires team_skill")
        skill = team_registry.get(skill_name)
        try:
            runner = skill_runners[skill.runner]
        except KeyError as exc:
            raise ValueError(f"no runner registered for team skill: {skill_name}") from exc
        result = await runner(state, config)
        return {"team_skill": skill_name, **result}

    builder = StateGraph(AgentState)
    builder.add_node("route_request", route_request)
    builder.add_node("dispatch_skill", dispatch_skill)
    builder.add_edge(START, "route_request")
    builder.add_edge("route_request", "dispatch_skill")
    builder.add_edge("dispatch_skill", END)
    return builder.compile(checkpointer=checkpointer)
