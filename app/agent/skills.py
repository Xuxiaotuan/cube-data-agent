from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field

from app.cube.contracts import AnalysisPlan
from app.cube.catalog import SemanticCatalog


class SkillDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    version: str = "0.1.0"
    description: str = ""
    executor_type: str = "generic_query"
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
    def from_directory(cls, directory: str | Path = "skills") -> "SkillRegistry":
        root = Path(directory)
        catalog_path = root / "catalog.yaml"
        payload = yaml.safe_load(catalog_path.read_text(encoding="utf-8")) or {}
        definitions: dict[str, SkillDefinition] = {}
        for item in payload.get("skills", []):
            name = item["name"]
            skill_dir = root / name
            patterns = cls._load_yaml(skill_dir / "analysis_patterns.yaml").get("patterns", {})
            rules = cls._load_yaml(skill_dir / "decomposition_rules.yaml").get("rules", [])
            definitions[name] = SkillDefinition(**item, patterns=patterns, rules=rules)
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
            raise ValueError(
                f"skill {skill_name} maximum dimensions is {skill.max_dimensions}"
            )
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
            for member_name, kind in (
                (skill.default_measure, "measure"),
                (skill.default_time_dimension, "dimension"),
            ):
                if member_name and "." in member_name:
                    view, _ = member_name.split(".", 1)
                    if not catalog.has_member(view, member_name, kind):
                        raise ValueError(f"skill {skill.name} references unknown {kind}: {member_name}")
