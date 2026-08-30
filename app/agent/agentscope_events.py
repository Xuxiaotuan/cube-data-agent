"""Safe adapter from AgentScope runtime events to the public SSE contract."""

from __future__ import annotations

import json
from typing import Final

from fastapi.encoders import jsonable_encoder

from app.agent.agentscope_runtime import RuntimeEvent

_PUBLIC_FIELDS: Final[dict[str, tuple[str, ...]]] = {
    "status": ("message",),
    "trace": ("step",),
    "text_delta": ("text",),
    "evidence": ("evidence",),
    "visualization": ("visualization",),
    "completed": (
        "answer",
        "evidence",
        "semantic_context",
        "needs_clarification",
        "answer_card",
        "action_proposal",
    ),
    "failed": ("code", "message"),
}


def encode_sse(event: str, payload: dict) -> str:
    data = json.dumps(jsonable_encoder(payload), ensure_ascii=False)
    return f"event: {event}\ndata: {data}\n\n"


def event_to_sse(event: RuntimeEvent, *, run_id: str, thread_id: str) -> str:
    """Serialize one runtime event without exposing internal runtime metadata."""
    try:
        public_fields = _PUBLIC_FIELDS[event.kind]
    except KeyError as exc:
        raise ValueError(f"unsupported public event: {event.kind}") from exc
    payload = {
        "run_id": run_id,
        "thread_id": thread_id,
        **{name: event.payload[name] for name in public_fields if name in event.payload},
    }
    return encode_sse(event.kind, payload)
