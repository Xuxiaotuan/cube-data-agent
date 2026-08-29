from __future__ import annotations

from collections.abc import AsyncIterator, Mapping, Sequence
from typing import Any

from agentscope import model as agentscope_model
from pydantic import BaseModel

from app.config import Settings


Message = tuple[str, str] | Mapping[str, Any]


class AgentScopeChatModel:
    """Project-facing adapter for AgentScope's OpenAI-compatible model."""

    def __init__(self, settings: Settings):
        self._model = agentscope_model.OpenAIChatModel(
            model_name=settings.deepseek_model,
            api_key=settings.deepseek_api_key,
            stream=True,
            client_kwargs={"base_url": settings.deepseek_base_url},
            generate_kwargs={
                "temperature": 0,
                "extra_body": {
                    "thinking": {"type": settings.deepseek_thinking_mode},
                },
            },
        )

    @property
    def raw_model(self):
        return self._model

    async def aclose(self) -> None:
        await self._model.client.close()

    async def astream(self, messages: Sequence[Message]) -> AsyncIterator[str]:
        response = await self._model(self._format_messages(messages))
        previous = ""
        if hasattr(response, "__aiter__"):
            async for chunk in response:
                text = self._response_text(chunk)
                delta = text[len(previous) :] if text.startswith(previous) else text
                previous = text
                if delta:
                    yield delta
        else:
            text = self._response_text(response)
            if text:
                yield text

    async def ainvoke_structured(
        self,
        schema: type[BaseModel],
        messages: Sequence[Message],
    ) -> BaseModel:
        tool_name = "generate_structured_output"
        response = await self._model(
            self._format_messages(messages),
            tools=[{
                "type": "function",
                "function": {
                    "name": tool_name,
                    "description": "Return data matching the required schema.",
                    "parameters": schema.model_json_schema(),
                },
            }],
            tool_choice=tool_name,
        )
        if hasattr(response, "__aiter__"):
            metadata = None
            async for chunk in response:
                chunk_metadata = self._structured_metadata(chunk)
                if chunk_metadata:
                    metadata = chunk_metadata
        else:
            metadata = self._structured_metadata(response)
        if not isinstance(metadata, Mapping) or not metadata:
            raise ValueError("structured model returned no metadata")
        return schema.model_validate(metadata)

    @staticmethod
    def _format_messages(messages: Sequence[Message]) -> list[dict[str, Any]]:
        formatted = []
        for message in messages:
            if isinstance(message, tuple):
                role, content = message
                formatted.append(
                    {
                        "role": {"human": "user", "ai": "assistant"}.get(
                            role,
                            role,
                        ),
                        "content": content,
                    }
                )
            else:
                formatted.append(dict(message))
        return formatted

    @staticmethod
    def _response_text(response: Any) -> str:
        content = getattr(response, "content", response)
        if isinstance(content, str):
            return content
        if not isinstance(content, Sequence):
            return ""
        return "".join(
            item.get("text", "")
            for item in content
            if isinstance(item, Mapping)
            and item.get("type") == "text"
            and isinstance(item.get("text"), str)
        )

    @staticmethod
    def _structured_metadata(response: Any) -> Mapping[str, Any] | None:
        metadata = getattr(response, "metadata", None)
        if isinstance(metadata, Mapping) and metadata:
            return metadata
        content = getattr(response, "content", None)
        if not isinstance(content, Sequence):
            return None
        for item in content:
            if (
                isinstance(item, Mapping)
                and item.get("type") == "tool_use"
                and isinstance(item.get("input"), Mapping)
            ):
                return item["input"]
        return None


def build_chat_model(settings: Settings) -> AgentScopeChatModel:
    return AgentScopeChatModel(settings)
