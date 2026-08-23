from __future__ import annotations

import json
from contextlib import asynccontextmanager
from pathlib import Path
import time
from typing import Any, AsyncIterator
from uuid import uuid4

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.agent.capabilities import CapabilityRegistry, SkillExecutionContext
from app.agent.general_chat import build_general_chat_runner
from app.agent.orchestrator import build_team_orchestrator
from app.agent.router import SkillRouter
from app.agent.skills import SkillRegistry
from app.agent.team_skills import TeamSkillRegistry
from app.audit import AuditStore
from app.auth import Principal, principal_from_request
from app.config import MAX_QUESTION_LENGTH, get_settings
from app.cube.capability import CubeCapability
from app.cube.client import CubeClient, CubeClientError
from app.llm import build_chat_model
from app.presentation import AnswerCard
from app.state import async_sqlite_checkpointer


class MessageRequest(BaseModel):
    question: str = Field(min_length=1, max_length=MAX_QUESTION_LENGTH)


def sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"


def _native_sse_payload(event: dict[str, Any], *, run_id: str, thread_id: str) -> dict[str, Any]:
    """Serialize one LangGraph ``astream_events(version='v2')`` event for SSE."""
    return {
        "run_id": run_id,
        "thread_id": thread_id,
        "event": event.get("event"),
        "name": event.get("name"),
        "run_id_native": event.get("run_id"),
        "parent_ids": event.get("parent_ids", []),
        "tags": event.get("tags", []),
        "metadata": event.get("metadata", {}),
        "data": event.get("data", {}),
    }


def _event_output(event: dict[str, Any]) -> dict[str, Any] | None:
    data = event.get("data")
    output = data.get("output") if isinstance(data, dict) else None
    return output if isinstance(output, dict) else None


def _text_delta_for_event(event: dict[str, Any]) -> str | None:
    if event.get("event") != "on_custom_event" or event.get("name") != "text_delta":
        return None
    data = event.get("data")
    text = data.get("text") if isinstance(data, dict) else None
    return text if isinstance(text, str) and text else None


def _status_for_event(event: dict[str, Any]) -> str | None:
    if event.get("event") != "on_chain_start":
        return None
    labels = {
        "route_request": "正在选择团队 Skill",
        "classify_turn": "正在理解问题",
        "resolve_members": "正在解析业务语义",
        "compile_and_validate": "正在校验查询",
        "execute_cube_query": "正在查询数据",
        "analyze_results": "正在生成分析结果",
        "compose_answer": "正在组织回答",
        "dispatch_skill": "正在执行 Skill",
    }
    return labels.get(event.get("name"))


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    async with httpx.AsyncClient(timeout=settings.cube_timeout_seconds) as http_client:
        cube_client = CubeClient(settings, http_client=http_client)
        chat_model = build_chat_model(settings)
        async with async_sqlite_checkpointer("data/checkpoints.sqlite") as checkpointer:
            skill_registry = SkillRegistry.from_directory()
            cube_capability = CubeCapability(
                settings=settings,
                client=cube_client,
                llm=chat_model,
                checkpointer=checkpointer,
                answerer=chat_model,
                allowed_views=skill_registry.allowed_views(),
            )
            team_registry = TeamSkillRegistry.from_file()
            team_router = SkillRouter.from_llm(chat_model)

            async def cube_runner(context: SkillExecutionContext):
                cube = context.capabilities["cube_query"]
                claims = context.state.get("request_principal")
                if not claims or not claims.get("role"):
                    raise RuntimeError("Cube capability requires a request principal")
                principal = Principal(role=claims["role"], region=claims.get("region"))
                return await cube.invoke(context.state, context.config, principal)

            app.state.graph = build_team_orchestrator(
                router=team_router,
                team_registry=team_registry,
                capability_registry=CapabilityRegistry({"cube_query": cube_capability}),
                checkpointer=checkpointer,
                skill_runners={
                    "cube_data": cube_runner,
                    "general_chat": build_general_chat_runner(chat_model),
                },
            )
            app.state.cube_capability = cube_capability
            app.state.team_registry = team_registry
            app.state.cube_client = cube_client
            app.state.audit = AuditStore("data/audit.sqlite")
            yield


app = FastAPI(title="Cube Data Agent", version="0.2.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")


@app.get("/", include_in_schema=False)
async def chat_page():
    return FileResponse(Path(__file__).parent / "static" / "index.html")


@app.get("/healthz")
async def healthz(request: Request):
    capability = request.app.state.cube_capability
    return {
        "status": "ok",
        "cube_initialized": capability.catalog is not None,
        "views": sorted(capability.catalog.views) if capability.catalog else [],
    }


@app.get("/config", include_in_schema=False)
async def public_config():
    return {"max_question_length": MAX_QUESTION_LENGTH}


@app.post("/threads/{thread_id}/messages")
async def send_message(thread_id: str, body: MessageRequest, request: Request):
    graph = request.app.state.graph
    config = {"configurable": {"thread_id": thread_id}}

    async def event_stream() -> AsyncIterator[str]:
        run_id = f"run_{uuid4().hex}"
        started = time.perf_counter()
        try:
            principal = principal_from_request(request)
            final_state: dict[str, Any] | None = None
            emitted_evidence: set[str] = set()
            emitted_visualizations: set[str] = set()
            emitted_trace: set[str] = set()
            streamed_text = False
            async for native_event in graph.astream_events(
                {
                    "question": body.question,
                    "request_principal": {"role": principal.role, "region": principal.region},
                },
                config=config,
                version="v2",
            ):
                # The SSE stream is a direct transport of native LangGraph events.
                yield sse("langgraph", _native_sse_payload(native_event, run_id=run_id, thread_id=thread_id))
                text_delta = _text_delta_for_event(native_event)
                if text_delta:
                    streamed_text = True
                    yield sse("text_delta", {"run_id": run_id, "thread_id": thread_id, "text": text_delta})
                status = _status_for_event(native_event)
                if status:
                    yield sse("status", {"run_id": run_id, "thread_id": thread_id, "message": status})
                output = _event_output(native_event)
                if output:
                    final_state = {**(final_state or {}), **output}
                    partial_card = AnswerCard.from_state(final_state)
                    for step in partial_card.trace:
                        if step.id in emitted_trace:
                            continue
                        emitted_trace.add(step.id)
                        yield sse("trace", {
                            "run_id": run_id,
                            "thread_id": thread_id,
                            "step": step.model_dump(mode="json"),
                        })
                    if output.get("evidence_pack"):
                        for reference in partial_card.evidence:
                            if reference.id in emitted_evidence:
                                continue
                            emitted_evidence.add(reference.id)
                            yield sse("evidence", {
                                "run_id": run_id,
                                "thread_id": thread_id,
                                "evidence": reference.model_dump(),
                            })
                        for visualization in partial_card.visualizations:
                            visualization_id = ",".join(visualization.source_refs) or visualization.title
                            if visualization_id in emitted_visualizations:
                                continue
                            emitted_visualizations.add(visualization_id)
                            yield sse("visualization", {
                                "run_id": run_id,
                                "thread_id": thread_id,
                                "visualization": visualization.model_dump(),
                            })
            if final_state is None:
                raise RuntimeError("LangGraph stream ended without a final state")
            if final_state.get("needs_clarification"):
                yield sse("clarification", {
                    "run_id": run_id,
                    "thread_id": thread_id,
                    "answer": final_state.get("answer", ""),
                })
                return
            answer_card = AnswerCard.from_state(final_state)
            for step in answer_card.trace:
                if step.id in emitted_trace:
                    continue
                emitted_trace.add(step.id)
                yield sse("trace", {
                    "run_id": run_id,
                    "thread_id": thread_id,
                    "step": step.model_dump(mode="json"),
                })
            for reference in answer_card.evidence:
                if reference.id in emitted_evidence:
                    continue
                yield sse("evidence", {"run_id": run_id, "thread_id": thread_id, "evidence": reference.model_dump()})
            for visualization in answer_card.visualizations:
                visualization_id = ",".join(visualization.source_refs) or visualization.title
                if visualization_id in emitted_visualizations:
                    continue
                yield sse("visualization", {"run_id": run_id, "thread_id": thread_id, "visualization": visualization.model_dump()})
            if answer_card.text and not streamed_text:
                yield sse("text_delta", {"run_id": run_id, "thread_id": thread_id, "text": answer_card.text})
            evidence = final_state.get("evidence", {})
            capabilities_used = final_state.get("capabilities_used", [])
            is_cube_run = "cube_query" in capabilities_used
            query_bundle = final_state.get("cube_queries") or (
                [final_state.get("cube_query", {})] if is_cube_run else []
            )
            result_bundle = final_state.get("cube_results") or (evidence.get("data") if is_cube_run else None)
            request.app.state.audit.record(
                run_id=run_id,
                thread_id=thread_id,
                query=final_state.get("cube_query", {}) if is_cube_run else {},
                queries=query_bundle,
                result=result_bundle,
                evidence_refs=[item.get("name", "") for item in query_bundle],
                capabilities_used=capabilities_used,
                skill=final_state.get("team_skill") or final_state.get("selected_skill"),
                model_version=request.app.state.cube_capability.model_version,
                latency_ms=round((time.perf_counter() - started) * 1000),
                result_row_count=evidence.get("row_count"),
            )
            yield sse("completed", {
                "run_id": run_id,
                "thread_id": thread_id,
                "answer": final_state.get("answer", ""),
                "evidence": evidence,
                "semantic_context": final_state.get("semantic_context", {}),
                "answer_card": answer_card.model_dump(),
            })
        except CubeClientError as exc:
            request.app.state.audit.record(
                run_id=run_id, thread_id=thread_id, query={}, skill=None,
                model_version=request.app.state.cube_capability.model_version,
                latency_ms=round((time.perf_counter() - started) * 1000),
                result_row_count=None, error_code=exc.code,
            )
            yield sse("failed", {"run_id": run_id, "code": exc.code, "message": str(exc)})
        except Exception as exc:  # the stream must always close with a safe error
            request.app.state.audit.record(
                run_id=run_id, thread_id=thread_id, query={}, skill=None,
                model_version=request.app.state.cube_capability.model_version,
                latency_ms=round((time.perf_counter() - started) * 1000),
                result_row_count=None, error_code="AGENT_ERROR",
            )
            yield sse("failed", {"run_id": run_id, "code": "AGENT_ERROR", "message": str(exc)})

    return StreamingResponse(event_stream(), media_type="text/event-stream")
