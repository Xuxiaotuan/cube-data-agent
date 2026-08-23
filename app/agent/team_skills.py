from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field


class TeamSkillDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    description: str
    runner: str
    capabilities: list[str] = Field(default_factory=list)
    input_schema: str
    output_type: str


class TeamSkillRegistry:
    def __init__(self, skills: dict[str, TeamSkillDefinition]):
        self.skills = skills

    @classmethod
    def from_file(cls, path: str | Path = "skills/team_catalog.yaml") -> "TeamSkillRegistry":
        payload = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        definitions = {
            item["name"]: TeamSkillDefinition(**item)
            for item in payload.get("skills", [])
        }
        return cls(definitions)

    def get(self, name: str) -> TeamSkillDefinition:
        try:
            return self.skills[name]
        except KeyError as exc:
            raise ValueError(f"unknown team skill: {name}") from exc

    def prompt_context(self) -> list[dict[str, Any]]:
        return [
            {
                "name": skill.name,
                "description": skill.description,
                "capabilities": skill.capabilities,
                "input_schema": skill.input_schema,
                "output_type": skill.output_type,
            }
            for skill in self.skills.values()
        ]
