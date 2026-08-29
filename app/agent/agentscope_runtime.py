"""AgentScope runtime contract.

The implementation is introduced in the runtime migration tasks; this module
keeps the public types importable while the contract tests are established.
"""

from dataclasses import dataclass
from typing import Any, Literal


RuntimeEventKind = Literal[
    "status", "trace", "text_delta", "evidence", "visualization", "completed", "failed"
]


@dataclass(frozen=True)
class RuntimeEvent:
    kind: RuntimeEventKind
    payload: dict[str, Any]


class AgentScopeRuntime:
    def __init__(self, **_: Any):
        raise NotImplementedError("AgentScope runtime is not implemented yet")
