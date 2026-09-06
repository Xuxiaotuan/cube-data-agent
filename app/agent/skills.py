from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field

from app.cube.catalog import SemanticCatalog
from app.cube.contracts import AnalysisPlan


class SkillDimensionLimitError(ValueError):
    """A safe, structured query constraint that a caller can correct."""

    def __init__(self, skill_name: str, maximum: int, actual: int):
        self.maximum = maximum
        self.actual = actual
        super().__init__(f"skill {skill_name} maximum dimensions is {maximum}")


class SkillDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    version: str = "0.1.0"
    description: str = ""
    executor_type: str = "generic_query"
    instructions: str = ""
    allowed_views: list[str] = Field(default_factory=list)
    supported_intents: list[str] = Field(default_factory=list)
    default_time_dimension: str | None = None
    default_measure: str | None = None
    max_dimensions: int = 3
    patterns: dict[str, Any] = Field(default_factory=dict)
    rules: list[dict[str, Any]] = Field(default_factory=list)


class SkillRegistry:
    def __init__(self, skills: dict[str, SkillDefinition]):
        self.skills = skills

    @classmethod
    def from_directory(cls, directory: str | Path = "skills") -> SkillRegistry:
        root = Path(directory)
        catalog_path = root / "catalog.yaml"
        payload = yaml.safe_load(catalog_path.read_text(encoding="utf-8")) or {}
        definitions: dict[str, SkillDefinition] = {}
        for item in payload.get("skills", []):
            name = item["name"]
            skill_dir = root / name
            patterns = cls._load_yaml(skill_dir / "analysis_patterns.yaml").get("patterns", {})
            rules = cls._load_yaml(skill_dir / "decomposition_rules.yaml").get("rules", [])
            instructions_path = skill_dir / "SKILL.md"
            instructions = instructions_path.read_text(encoding="utf-8") if instructions_path.exists() else ""
            definitions[name] = SkillDefinition(
                **item,
                patterns=patterns,
                rules=rules,
                instructions=instructions,
            )
        return cls(definitions)

    @staticmethod
    def _load_yaml(path: Path) -> dict[str, Any]:
        if not path.exists():
            return {}
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}

    def get(self, name: str) -> SkillDefinition:
        try:
            return self.skills[name]
        except KeyError as exc:
            raise ValueError(f"unknown skill: {name}") from exc

    def allowed_views(self) -> set[str]:
        return {view for skill in self.skills.values() for view in skill.allowed_views}

    def pattern_for(self, skill_name: str, intent: str) -> dict[str, Any]:
        return self.get(skill_name).patterns.get(intent, {})

    def instructions_for_views(self, views: set[str]) -> str:
        selected = [skill.instructions for skill in self.skills.values() if views & set(skill.allowed_views)]
        return "\n\n".join(item for item in selected if item)

    def select(self, plan: AnalysisPlan) -> SkillDefinition:
        candidates = [
            skill for skill in self.skills.values()
            if plan.subject in skill.allowed_views and plan.intent in skill.supported_intents
        ]
        if not candidates:
            raise ValueError(f"no skill supports subject={plan.subject} intent={plan.intent}")
        if plan.intent == "root_cause":
            return next(skill for skill in candidates if skill.name == "root_cause_analysis")
        return candidates[0]

    def validate_plan(self, skill_name: str, plan: AnalysisPlan) -> SkillDefinition:
        skill = self.get(skill_name)
        if plan.subject not in skill.allowed_views:
            raise ValueError(f"skill {skill_name} does not allow view: {plan.subject}")
        if plan.intent not in skill.supported_intents:
            raise ValueError(f"skill {skill_name} does not support intent: {plan.intent}")
        if len(plan.dimension_concepts) > skill.max_dimensions:
            raise SkillDimensionLimitError(skill_name, skill.max_dimensions, len(plan.dimension_concepts))
        return skill

    def validate_against_catalog(
        self,
        catalog: SemanticCatalog,
        allowed_views: set[str] | None = None,
    ) -> None:
        for skill in self.skills.values():
            if allowed_views is not None and not set(skill.allowed_views) & allowed_views:
                continue
            for view in skill.allowed_views:
                if allowed_views is not None and view not in allowed_views:
                    continue
                if not catalog.has_view(view):
                    raise ValueError(f"skill {skill.name} references unknown view: {view}")
                context = catalog.view_ai_context(view)
                cube_intents = set(context.get("supported_intents", []))
                unsupported = set(skill.supported_intents) - cube_intents
                if cube_intents and unsupported:
                    raise ValueError(
                        f"Cube does not allow intent for view {view}: "
                        f"{', '.join(sorted(unsupported))}"
                    )
                cube_default_measure = context.get("default_measure")
                if (
                    cube_default_measure
                    and skill.default_measure
                    and cube_default_measure != skill.default_measure
                ):
                    raise ValueError(
                        f"skill {skill.name} default measure disagrees with Cube: "
                        f"{skill.default_measure} != {cube_default_measure}"
                    )
                cube_default_time = context.get("default_time_dimension")
                if (
                    cube_default_time
                    and skill.default_time_dimension
                    and cube_default_time != skill.default_time_dimension
                ):
                    raise ValueError(
                        f"skill {skill.name} default time dimension disagrees with Cube: "
                        f"{skill.default_time_dimension} != {cube_default_time}"
                    )
            for member_name, kind in (
                (skill.default_measure, "measure"),
                (skill.default_time_dimension, "dimension"),
            ):
                if member_name and "." in member_name:
                    view, _ = member_name.split(".", 1)
                    if not catalog.has_member(view, member_name, kind):
                        raise ValueError(f"skill {skill.name} references unknown {kind}: {member_name}")
