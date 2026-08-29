from __future__ import annotations

from typing import Any

from langchain_core.language_models import BaseChatModel

from app.agent.capabilities import SkillExecutionContext
from app.streaming import stream_llm_text


GENERAL_CHAT_SYSTEM = "你是团队通用对话助手。回答一般问题，不调用业务数据工具；如果用户需要数据分析，请说明需要进入数据分析 Skill。"


def build_general_chat_runner(llm: BaseChatModel):
    async def run(context: SkillExecutionContext) -> dict[str, Any]:
        state = context.state
        messages = [
            ("system", GENERAL_CHAT_SYSTEM),
            ("human", state["question"]),
        ]
        text_chunks: list[str] = []

        async def emit_text(text: str) -> None:
            text_chunks.append(text)
            if context.emit_text is not None:
                await context.emit_text(text)

        content = await stream_llm_text(
            llm,
            messages,
            config=context.config,
            on_text=emit_text,
        )
        return {
            "answer": content,
            "text_chunks": text_chunks,
            "selected_skill": "general_chat",
        }

    return run
