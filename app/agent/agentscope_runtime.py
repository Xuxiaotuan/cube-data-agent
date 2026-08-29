"""AgentScope message boundary and Team Skill runtime."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any, Literal

from agentscope.agent import AgentBase
from agentscope.message import Msg

from app.agent.agentscope_messages import UserTurn, user_turn_to_msg
from app.agent.capabilities import CapabilityRegistry, SkillExecutionContext
from app.agent.router import RouteDecision
from app.agent.session_store import SessionStore
from app.agent.team_skills import TeamSkillRegistry
from app.cube.client import CubeClientError


RuntimeEventKind = Literal[
    "status", "trace", "text_delta", "evidence", "visualization", "completed", "failed"
]


@dataclass(frozen=True)
class RuntimeEvent:
    kind: RuntimeEventKind
    payload: dict[str, Any]


SkillRunner = Callable[[SkillExecutionContext], Awaitable[dict[str, Any]]]


class _SkillRoutingAgent(AgentBase):
    """Adapt the existing synchronous router to an AgentScope agent."""

    def __init__(self, router: Any, registry: TeamSkillRegistry):
        super().__init__()
        self._router = router
        self._registry = registry

    async def observe(self, msg: Msg | list[Msg] | None) -> None:
        return None

    async def reply(self, message: Msg, *, context: dict[str, Any]) -> Msg:
        if message.role != "user" or not isinstance(message.content, str):
            raise ValueError("routing agent requires a text user message")

        if hasattr(self._router, "aroute"):
            route_result = await self._router.aroute(
                message.content,
                context,
                self._registry,
            )
        else:
            route_result = await asyncio.to_thread(
                self._router.route,
                message.content,
                context,
                self._registry,
            )
        decision = RouteDecision.model_validate(route_result)
        if decision.route_type == "skill":
            if not decision.skill_name:
                raise ValueError("skill route requires skill_name")
            self._registry.get(decision.skill_name)

        return Msg(
            name="skill_router",
            role="assistant",
            content=decision.reason or decision.route_type,
            metadata={"route_decision": decision.model_dump(mode="json")},
        )


class AgentScopeRuntime:
    def __init__(
        self,
        *,
        router: Any,
        team_registry: TeamSkillRegistry,
        skill_runners: Mapping[str, SkillRunner],
        capability_registry: CapabilityRegistry | None = None,
        session_store: SessionStore | None = None,
    ):
        self.team_registry = team_registry
        self.skill_runners = dict(skill_runners)
        self.capability_registry = capability_registry
        self.session_store = session_store or SessionStore()
        self.route_agent = _SkillRoutingAgent(router, team_registry)

    async def run_turn(
        self,
        question: str,
        thread_id: str,
        principal: dict[str, str | None],
    ) -> AsyncIterator[RuntimeEvent]:
        active_step: str | None = None
        try:
            prior = self.session_store.load(thread_id)
            turn = UserTurn(question=question, principal=dict(principal))
            user_message = user_turn_to_msg(turn)
            current = self.session_store.append_user_turn(thread_id, turn)

            route_context = {"messages": list(prior.messages), **current.structured}
            active_step = "route"
            yield RuntimeEvent("status", {"message": "正在选择团队 Skill"})
            yield self._trace("route", "started", "正在选择团队 Skill")
            route_message = await self.route_agent(user_message, context=route_context)
            decision = self._decision_from_message(route_message)
            yield self._trace(
                "route",
                "completed",
                "已完成团队 Skill 路由",
                output={"route_type": decision.route_type, "skill_name": decision.skill_name},
            )
            active_step = None

            if decision.route_type != "skill":
                payload = {
                    "route_type": decision.route_type,
                    "route_confidence": decision.confidence,
                    "route_reason": decision.reason,
                    "answer": "我暂时无法判断应该使用哪个团队能力，请补充你的目标。",
                    "needs_clarification": True,
                }
                self.session_store.merge_structured(
                    thread_id,
                    {
                        "last_question": question,
                        "pending_clarification": True,
                    },
                )
                yield RuntimeEvent("text_delta", {"text": payload["answer"]})
                yield RuntimeEvent("completed", payload)
                return

            skill_name = decision.skill_name
            if not skill_name:
                raise ValueError("skill route requires skill_name")
            skill = self.team_registry.get(skill_name)
            active_step = "runner"
            yield RuntimeEvent("status", {"message": f"正在执行 Skill：{skill_name}"})
            yield self._trace(
                "runner",
                "started",
                f"正在执行 Skill：{skill_name}",
                input_data={"skill_name": skill_name},
            )
            try:
                runner = self.skill_runners[skill.runner]
            except KeyError as exc:
                raise ValueError(f"no runner registered for team skill: {skill_name}") from exc
            if skill.capabilities and self.capability_registry is None:
                raise ValueError(f"capability registry required for team skill: {skill_name}")
            capabilities = self.capability_registry.resolve(list(skill.capabilities)) if self.capability_registry else {}
            state: dict[str, Any] = {
                "question": question,
                "request_principal": dict(principal),
                "route_type": decision.route_type,
                "team_skill": skill_name,
                "route_confidence": decision.confidence,
                "route_reason": decision.reason,
                "conversation_context": route_context,
            }
            prior_semantic_context = current.structured.get("semantic_context")
            if isinstance(prior_semantic_context, Mapping):
                state["semantic_context"] = dict(prior_semantic_context)

            text_queue: asyncio.Queue[str | object] = asyncio.Queue()
            runner_finished = object()
            streamed_text_chunks: list[str] = []

            async def emit_text(text: str) -> None:
                if not isinstance(text, str):
                    raise TypeError("streamed text chunks must be strings")
                streamed_text_chunks.append(text)
                await text_queue.put(text)

            async def execute_runner() -> dict[str, Any]:
                try:
                    return await runner(
                        SkillExecutionContext(
                            state=state,
                            config={"configurable": {"thread_id": thread_id}},
                            capabilities=capabilities,
                            emit_text=emit_text,
                        ),
                    )
                finally:
                    await text_queue.put(runner_finished)

            runner_task = asyncio.create_task(execute_runner())
            try:
                while True:
                    streamed = await text_queue.get()
                    if streamed is runner_finished:
                        break
                    yield RuntimeEvent("text_delta", {"text": streamed})
                result = await runner_task
            finally:
                if not runner_task.done():
                    runner_task.cancel()
                    await asyncio.gather(runner_task, return_exceptions=True)
            if not isinstance(result, dict):
                raise TypeError("skill runner must return a dictionary")

            semantic_context = result.get("semantic_context")
            if semantic_context is not None and not isinstance(semantic_context, Mapping):
                raise TypeError("semantic_context must be a mapping")
            structured_updates: dict[str, object] = {
                "last_question": question,
                "last_skill": skill_name,
                "pending_clarification": bool(result.get("needs_clarification")),
            }
            if semantic_context is not None:
                structured_updates["semantic_context"] = dict(semantic_context)

            text_chunks = self._text_chunks(result)
            if streamed_text_chunks and text_chunks:
                streamed_prefix = text_chunks[: len(streamed_text_chunks)]
                if streamed_prefix != streamed_text_chunks:
                    raise TypeError("text_chunks must preserve streamed chunk order")
                text_chunks = text_chunks[len(streamed_text_chunks) :]
            evidence_event = (
                RuntimeEvent("evidence", {"evidence_pack": result["evidence_pack"]})
                if "evidence_pack" in result
                else None
            )
            completed_payload = {
                "team_skill": skill_name,
                "capabilities_used": list(skill.capabilities),
                **result,
            }
            self.session_store.merge_structured(thread_id, structured_updates)
            for chunk in text_chunks:
                yield RuntimeEvent("text_delta", {"text": chunk})
            yield self._trace(
                "runner",
                "completed",
                f"Skill 已完成：{skill_name}",
                output={"result_fields": sorted(result)},
            )
            active_step = None

            if evidence_event is not None:
                yield evidence_event
            yield RuntimeEvent("completed", completed_payload)
        except Exception as exc:
            if active_step is not None:
                yield self._trace(active_step, "failed", f"{active_step} 执行失败")
            yield RuntimeEvent(
                "failed",
                self._public_error(exc),
            )

    @staticmethod
    def _decision_from_message(message: Msg) -> RouteDecision:
        metadata = message.metadata or {}
        return RouteDecision.model_validate(metadata.get("route_decision"))

    @staticmethod
    def _text_chunks(result: dict[str, Any]) -> list[str]:
        chunks = result.get("text_chunks", [])
        if chunks is None:
            return []
        if not isinstance(chunks, list) or not all(isinstance(chunk, str) for chunk in chunks):
            raise TypeError("text_chunks must be a list of strings")
        return chunks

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
        input_data: dict[str, Any] | None = None,
        output: dict[str, Any] | None = None,
    ) -> RuntimeEvent:
        step: dict[str, Any] = {"id": step_id, "status": status, "summary": summary}
        if input_data is not None:
            step["input"] = input_data
        if output is not None:
            step["output"] = output
        return RuntimeEvent("trace", {"step": step})
