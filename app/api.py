from __future__ import annotations

import json
from contextlib import asynccontextmanager
import time
from typing import Any, AsyncIterator
from uuid import uuid4

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.agent.capabilities import CapabilityRegistry, SkillExecutionContext
from app.agent.general_chat import build_general_chat_runner
from app.agent.orchestrator import build_team_orchestrator
from app.agent.router import SkillRouter
from app.agent.team_skills import TeamSkillRegistry
from app.audit import AuditStore
from app.auth import principal_from_request
from app.config import get_settings
from app.cube.capability import CubeCapability
from app.cube.client import CubeClient, CubeClientError
from app.llm import build_chat_model
from app.state import async_sqlite_checkpointer


class MessageRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)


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


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    async with httpx.AsyncClient(timeout=settings.cube_timeout_seconds) as http_client:
        cube_client = CubeClient(settings, http_client=http_client)
        chat_model = build_chat_model(settings)
        async with async_sqlite_checkpointer("data/checkpoints.sqlite") as checkpointer:
            cube_capability = CubeCapability(
                settings=settings,
                client=cube_client,
                llm=chat_model,
                checkpointer=checkpointer,
                answerer=chat_model,
                allowed_views={"sales", "inventory"},
            )
            team_registry = TeamSkillRegistry.from_file()
            team_router = SkillRouter.from_llm(chat_model)

            async def cube_runner(context: SkillExecutionContext):
                cube = context.capabilities["cube_query"]
                return await cube.invoke(context.state, context.config)

            app.state.graph = build_team_orchestrator(
                router=team_router,
                team_registry=team_registry,
                capability_registry=CapabilityRegistry({"cube_query": cube_capability}),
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


@app.get("/healthz")
async def healthz(request: Request):
    capability = request.app.state.cube_capability
    return {
        "status": "ok",
        "cube_initialized": capability.catalog is not None,
        "views": sorted(capability.catalog.views) if capability.catalog else [],
    }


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
            with request.app.state.cube_capability.principal_context(principal):
                async for native_event in graph.astream_events(
                    {"question": body.question}, config=config, version="v2"
                ):
                    # The SSE stream is a direct transport of native LangGraph events.
                    yield sse("langgraph", _native_sse_payload(native_event, run_id=run_id, thread_id=thread_id))
                    output = _event_output(native_event)
                    if output and ("answer" in output or output.get("needs_clarification")):
                        final_state = {**(final_state or {}), **output}
            if final_state is None:
                raise RuntimeError("LangGraph stream ended without a final state")
            if final_state.get("needs_clarification"):
                yield sse("clarification", {
                    "run_id": run_id,
                    "thread_id": thread_id,
                    "answer": final_state.get("answer", ""),
                })
                return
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
