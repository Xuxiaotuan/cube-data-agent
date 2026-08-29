from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from app.state import AgentState


RuntimeConfig = Mapping[str, Any]


@dataclass(frozen=True)
class SkillExecutionContext:
    state: AgentState
    config: RuntimeConfig
    capabilities: Mapping[str, Any]


class CapabilityRegistry:
    def __init__(self, capabilities: Mapping[str, Any]):
        self._capabilities = dict(capabilities)

    def resolve(self, names: list[str]) -> dict[str, Any]:
        unknown = sorted(set(names) - self._capabilities.keys())
        if unknown:
            raise ValueError(f"unknown capabilities: {', '.join(unknown)}")
        return {name: self._capabilities[name] for name in names}
