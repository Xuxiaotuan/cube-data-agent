"""Native AgentScope ReAct runtime with governed capability tools."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable, Coroutine, Mapping
from contextlib import suppress
from dataclasses import dataclass
from typing import Any, Literal

from agentscope.agent import AgentBase, ReActAgent
from agentscope.formatter import OpenAIChatFormatter
from agentscope.memory import InMemoryMemory
from agentscope.message import Msg, TextBlock
from agentscope.tool import Toolkit, ToolResponse
from pydantic import BaseModel, Field

from app.agent.session_store import SessionStore
from app.auth import Principal
from app.config import DEFAULT_CONVERSATION_HISTORY_CHARACTER_BUDGET
from app.cube.client import CubeClientError

RuntimeEventKind = Literal[
    "status", "trace", "text_delta", "evidence", "visualization", "completed", "failed"
]


@dataclass(frozen=True)
class RuntimeEvent:
    kind: RuntimeEventKind
    payload: dict[str, Any]


AgentFactory = Callable[[Toolkit, InMemoryMemory], AgentBase]


AGENT_SYSTEM_PROMPT = """你是团队统一 AI 助手。
系统会要求你先选择所需工具，再进入最终回答阶段。
普通知识、写作和闲聊问题不要调用业务工具，直接调用 generate_response 表示准备回答。
只要问题涉及企业业务数据、指标、销售、库存、趋势、对比、拆分、归因，或继续追问上一轮数据分析，必须先调用 query_cube_data，再调用 generate_response。
不得自行生成 SQL、编造业务数字或声称用户需要手动切换 Skill。
调用工具时只发送工具调用，不要先输出解释、计划或过渡文字。
进入最终回答阶段后再输出用户可见文字；数据回答只能依据 EvidencePack，并简洁说明口径和时间范围。
如果数据工具返回 needs_clarification=true，必须使用工具给出的 answer 提示用户补充信息，不得自行猜测。
"""


class _CompletionSignal(BaseModel):
    ready: Literal[True] = Field(
        description="完成所需业务工具调用后设为 true，进入最终回答阶段",
    )


class _PublicFinalReActAgent(ReActAgent):
    """Tag only the forced tool-free reasoning pass as public output."""

    _public_final_pass = False

    async def _reasoning(self, tool_choice=None) -> Msg:
        self._public_final_pass = tool_choice == "none"
        message = await super()._reasoning(tool_choice)
        if message.has_content_blocks("tool_use"):
            message.content = [
                block
                for block in message.get_content_blocks()
                if block["type"] != "text"
            ]
        return message

    async def print(self, msg: Msg, last: bool = True, speech: Any = None) -> None:
        metadata = dict(msg.metadata or {})
        metadata["public_final"] = bool(
            self._public_final_pass and msg.role == "assistant"
        )
        msg.metadata = metadata
        await super().print(msg, last, speech=speech)


class AgentScopeRuntime:
    def __init__(
        self,
        *,
        model: Any,
        cube_capability: Any,
        session_store: SessionStore | None = None,
        agent_factory: AgentFactory | None = None,
        history_character_budget: int = DEFAULT_CONVERSATION_HISTORY_CHARACTER_BUDGET,
    ):
        self.model = model
        self.cube_capability = cube_capability
        self.session_store = session_store or SessionStore()
        self.agent_factory = agent_factory or self._build_agent
        self.history_character_budget = history_character_budget

    @staticmethod
    def _message_character_count(message: dict) -> int:
        content = message.get("content")
        if isinstance(content, str):
            return len(content)
        if isinstance(content, list):
            return sum(
                len(block["text"])
                for block in content
                if isinstance(block, dict) and isinstance(block.get("text"), str)
            )
        return 0

    def _recent_history(self, messages: list[dict]) -> list[dict]:
        selected: list[dict] = []
        character_count = 0
        end = len(messages)
        while end:
            start = end - 1
            if (
                messages[start].get("role") == "assistant"
                and start > 0
                and messages[start - 1].get("role") == "user"
            ):
                start -= 1
            candidate = messages[start:end]
            candidate_character_count = sum(
                self._message_character_count(message) for message in candidate
            )
            if character_count + candidate_character_count > self.history_character_budget:
                break
            selected = candidate + selected
            character_count += candidate_character_count
            end = start
        return selected

    def _build_agent(self, toolkit: Toolkit, memory: InMemoryMemory) -> AgentBase:
        model = getattr(self.model, "raw_model", self.model)
        return _PublicFinalReActAgent(
            name="assistant",
            sys_prompt=AGENT_SYSTEM_PROMPT,
            model=model,
            formatter=OpenAIChatFormatter(),
            toolkit=toolkit,
            memory=memory,
            enable_meta_tool=False,
            parallel_tool_calls=False,
            max_iters=4,
        )

    @staticmethod
    async def _stream_messages(
        agent: AgentBase,
        coroutine: Coroutine[Any, Any, None],
    ) -> AsyncIterator[Msg]:
        """Forward AgentScope print events and cancel work when the client leaves."""
        queue: asyncio.Queue = asyncio.Queue()
        end_signal = object()
        agent.set_msg_queue_enabled(True, queue)
        task = asyncio.create_task(coroutine)
        task.add_done_callback(lambda _: queue.put_nowait(end_signal))
        try:
            while True:
                item = await queue.get()
                if item is end_signal:
                    break
                message, _, _ = item
                yield message
            await task
        finally:
            if not task.done():
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
            elif task.cancelled():
                with suppress(asyncio.CancelledError):
                    await task
            else:
                task.exception()

    async def run_turn(
        self,
        question: str,
        thread_id: str,
        principal: dict[str, str | None],
    ) -> AsyncIterator[RuntimeEvent]:
        active_step = "agent"
        try:
            principal_obj = Principal(
                role=str(principal["role"]),
                region=principal.get("region"),
            )
            if question.strip() in {"重置", "重新开始", "清空上下文"}:
                self.session_store.clear(thread_id, principal_obj)
                answer = "已清空当前对话和分析上下文，请提出新的问题。"
                yield RuntimeEvent("text_delta", {"text": answer})
                yield RuntimeEvent(
                    "completed",
                    {
                        "question": question,
                        "answer": answer,
                        "capabilities_used": [],
                        "semantic_context": {},
                        "needs_clarification": True,
                    },
                )
                return

            session = self.session_store.load(thread_id, principal_obj)
            memory = InMemoryMemory()
            await memory.add([Msg.from_dict(item) for item in self._recent_history(session.messages)])
            toolkit = Toolkit()
            cube_result: dict[str, Any] | None = None
            cube_error: Exception | None = None

            async def query_cube_data() -> ToolResponse:
                """Query governed enterprise sales or inventory data through Cube.

                Use this tool for every business metric, data lookup, trend,
                comparison, breakdown, root-cause question, or data follow-up.
                It is the only allowed enterprise data access path.
                """
                nonlocal active_step, cube_error, cube_result
                active_step = "tool"
                cube_error = None
                cube_result = None
                state: dict[str, Any] = {
                    "question": question,
                    "request_principal": dict(principal),
                }
                semantic_context = session.structured.get("semantic_context")
                if isinstance(semantic_context, Mapping):
                    state["semantic_context"] = dict(semantic_context)
                try:
                    cube_result = await self.cube_capability.invoke(
                        state,
                        principal_obj,
                    )
                except Exception as exc:  # noqa: BLE001 - sanitize every tool failure
                    cube_error = exc
                    return ToolResponse(
                        content=[
                            TextBlock(
                                type="text",
                                text=json.dumps(
                                    {
                                        "status": "failed",
                                        "message": "数据工具执行失败，等待系统返回安全错误。",
                                    },
                                    ensure_ascii=False,
                                ),
                            )
                        ],
                        metadata={"capability": "cube_query", "status": "failed"},
                    )
                needs_clarification = bool(cube_result.get("needs_clarification"))
                payload = {
                    "status": (
                        "clarification_required"
                        if needs_clarification
                        else "completed"
                    ),
                    "needs_clarification": needs_clarification,
                    "answer": (
                        str(cube_result.get("answer") or "")
                        if needs_clarification
                        else ""
                    ),
                    "evidence_pack": self._jsonable(cube_result.get("evidence_pack", {})),
                    "semantic_context": self._jsonable(
                        cube_result.get("semantic_context", {})
                    ),
                }
                active_step = "agent"
                return ToolResponse(
                    content=[
                        TextBlock(
                            type="text",
                            text=json.dumps(payload, ensure_ascii=False),
                        )
                    ],
                    metadata={"capability": "cube_query"},
                )

            toolkit.register_tool_function(query_cube_data)
            agent = self.agent_factory(toolkit, memory)
            agent.set_console_output_enabled(False)
            user_message = Msg("user", question, "user")
            reply_holder: dict[str, Msg] = {}

            async def execute_agent() -> None:
                reply_holder["reply"] = await agent(
                    user_message,
                    structured_model=_CompletionSignal,
                )

            yield RuntimeEvent("status", {"message": "Agent 正在处理问题"})
            yield self._trace("agent", "started", "Agent 正在理解问题并选择能力")
            previous_text: dict[str, str] = {}
            async for message in self._stream_messages(
                agent,
                execute_agent(),
            ):
                if (message.metadata or {}).get("public_final") is False:
                    continue
                if cube_error is not None or (
                    cube_result is not None
                    and bool(cube_result.get("needs_clarification"))
                ):
                    continue
                text = self._message_text(message)
                if not text:
                    continue
                previous = previous_text.get(message.id, "")
                delta = text.removeprefix(previous)
                previous_text[message.id] = text
                if delta:
                    yield RuntimeEvent("text_delta", {"text": delta})

            reply = reply_holder["reply"]
            if cube_error is not None:
                yield self._trace("tool", "failed", "Cube 数据工具执行失败")
                active_step = None
                yield RuntimeEvent("failed", self._public_error(cube_error))
                return

            needs_clarification = bool(
                cube_result is not None
                and cube_result.get("needs_clarification")
            )
            if needs_clarification:
                answer = str(cube_result.get("answer") or "请补充查询条件。")
                yield RuntimeEvent("text_delta", {"text": answer})
            else:
                answer = self._message_text(reply)
            saved_session = self.session_store.append_exchange(
                thread_id,
                principal_obj,
                question,
                answer,
                expected_generation=session.generation,
            )
            capabilities_used = ["cube_query"] if cube_result is not None else []

            if cube_result is not None:
                semantic_context = cube_result.get("semantic_context")
                if saved_session is not None and isinstance(semantic_context, Mapping):
                    self.session_store.merge_structured(
                        thread_id,
                        principal_obj,
                        {"semantic_context": dict(semantic_context)},
                        expected_generation=session.generation,
                    )
                yield self._trace(
                    "tool",
                    "completed",
                    "Cube 数据工具已完成",
                    output={"capability": "cube_query"},
                )

            yield self._trace(
                "agent",
                "completed",
                "Agent 已生成最终回答",
                output={"capabilities_used": capabilities_used},
            )
            active_step = None
            completed = {
                "question": question,
                **(cube_result or {}),
                "answer": answer,
                "capabilities_used": capabilities_used,
            }
            yield RuntimeEvent("completed", completed)
        except Exception as exc:  # noqa: BLE001 - public runtime error boundary
            if active_step:
                yield self._trace(active_step, "failed", "Agent 执行失败")
            yield RuntimeEvent("failed", self._public_error(exc))

    @staticmethod
    def _message_text(message: Msg) -> str:
        return "".join(
            block["text"]
            for block in message.get_content_blocks("text")
            if isinstance(block.get("text"), str)
        )

    @classmethod
    def _jsonable(cls, value: Any) -> Any:
        if hasattr(value, "model_dump"):
            return cls._jsonable(value.model_dump(mode="json"))
        if isinstance(value, Mapping):
            return {str(key): cls._jsonable(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [cls._jsonable(item) for item in value]
        return value

    @staticmethod
    def _public_error(exc: Exception) -> dict[str, str]:
        if isinstance(exc, CubeClientError):
            return {"code": exc.code, "message": "数据服务暂时不可用，请稍后重试。"}
        if isinstance(exc, ValueError):
            return {"code": "INVALID_REQUEST", "message": "请求无法处理，请检查输入或运行配置。"}
        return {"code": "RUNTIME_ERROR", "message": "运行时发生错误，请稍后重试。"}

    @staticmethod
    def _trace(
        step_id: str,
        status: Literal["started", "completed", "failed"],
        summary: str,
        *,
        output: dict[str, Any] | None = None,
    ) -> RuntimeEvent:
        step: dict[str, Any] = {
            "id": step_id,
            "status": status,
            "summary": summary,
        }
        if output is not None:
            step["output"] = output
        return RuntimeEvent("trace", {"step": step})
