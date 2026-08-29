from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import inspect
import json
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.agent.team_skills import TeamSkillRegistry


class RouteDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    route_type: Literal["skill", "clarify", "unsupported"]
    skill_name: str | None = None
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    reason: str = ""


RouteResult = RouteDecision | dict[str, Any]
RouteClassifier = Callable[
    [str, dict[str, Any], TeamSkillRegistry],
    RouteResult | Awaitable[RouteResult],
]


class SkillRouter:
    def __init__(self, classifier: RouteClassifier):
        self.classifier = classifier

    @classmethod
    def from_llm(cls, llm: Any) -> "SkillRouter":
        async def classify(
            question: str,
            context: dict[str, Any],
            registry: TeamSkillRegistry,
        ):
            messages = [
                (
                    "system",
                    "你是团队 Skill 路由器。只选择最合适的已注册 Skill，不生成 SQL、Cube Query 或业务答案。"
                    "如果没有足够信息，返回 clarify。可用 Skill："
                    + json.dumps(registry.prompt_context(), ensure_ascii=False),
                ),
                ("human", f"问题：{question}\n通用对话上下文：{context}"),
            ]
            return await llm.ainvoke_structured(RouteDecision, messages)

        return cls(classifier=classify)

    def route(
        self,
        question: str,
        context: dict[str, Any],
        registry: TeamSkillRegistry,
    ) -> RouteDecision:
        result = self.classifier(question, context, registry)
        if inspect.isawaitable(result):
            if inspect.iscoroutine(result):
                result.close()
            raise RuntimeError("async router requires aroute")
        return self._validate_decision(result, registry)

    async def aroute(
        self,
        question: str,
        context: dict[str, Any],
        registry: TeamSkillRegistry,
    ) -> RouteDecision:
        if inspect.iscoroutinefunction(self.classifier):
            result = await self.classifier(question, context, registry)
        else:
            result = await asyncio.to_thread(
                self.classifier,
                question,
                context,
                registry,
            )
            if inspect.isawaitable(result):
                result = await result
        return self._validate_decision(result, registry)

    @staticmethod
    def _validate_decision(
        result: RouteResult,
        registry: TeamSkillRegistry,
    ) -> RouteDecision:
        decision = RouteDecision.model_validate(result)
        if decision.route_type == "skill":
            if not decision.skill_name:
                raise ValueError("skill route requires skill_name")
            registry.get(decision.skill_name)
        return decision
