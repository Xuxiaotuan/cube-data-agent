from __future__ import annotations

from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.runnables import RunnableConfig

from app.state import AgentState


GENERAL_CHAT_SYSTEM = "你是团队通用对话助手。回答一般问题，不调用业务数据工具；如果用户需要数据分析，请说明需要进入数据分析 Skill。"


def build_general_chat_runner(llm: BaseChatModel):
    async def run(state: AgentState, config: RunnableConfig | None = None) -> dict[str, Any]:
        response = await llm.ainvoke([
            ("system", GENERAL_CHAT_SYSTEM),
            ("human", state["question"]),
        ])
        content = response.content if isinstance(response.content, str) else str(response.content)
        return {"answer": content, "selected_skill": "general_chat"}

    return run
