from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from langchain_core.callbacks import adispatch_custom_event
from langchain_core.messages import BaseMessage
from langchain_core.runnables import RunnableConfig


def _chunk_text(chunk: Any) -> str:
    content = getattr(chunk, "content", chunk)
    if isinstance(content, str):
        return content
    if isinstance(content, Sequence) and not isinstance(content, (str, bytes, bytearray)):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
        return "".join(parts)
    return ""


async def stream_llm_text(
    llm: Any,
    messages: Sequence[tuple[str, str] | BaseMessage],
    *,
    config: RunnableConfig | None = None,
    on_text: Callable[[str], Awaitable[None]] | None = None,
) -> str:
    parts: list[str] = []
    async for chunk in llm.astream(messages):
        text = _chunk_text(chunk)
        if not text:
            continue
        parts.append(text)
        if on_text is not None:
            await on_text(text)
        try:
            await adispatch_custom_event("text_delta", {"text": text}, config=config)
        except RuntimeError as exc:
            if "without a parent run id" not in str(exc):
                raise
    return "".join(parts)
