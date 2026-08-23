from __future__ import annotations

from collections.abc import Callable
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.agent.team_skills import TeamSkillRegistry


class RouteDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    route_type: Literal["skill", "clarify", "unsupported"]
    skill_name: str | None = None
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    reason: str = ""


RouteClassifier = Callable[[str, dict[str, Any], TeamSkillRegistry], RouteDecision | dict[str, Any]]


class SkillRouter:
    def __init__(self, classifier: RouteClassifier):
        self.classifier = classifier

    def route(
        self,
        question: str,
        context: dict[str, Any],
        registry: TeamSkillRegistry,
    ) -> RouteDecision:
        decision = RouteDecision.model_validate(self.classifier(question, context, registry))
        if decision.route_type == "skill":
            if not decision.skill_name:
                raise ValueError("skill route requires skill_name")
            registry.get(decision.skill_name)
        return decision
