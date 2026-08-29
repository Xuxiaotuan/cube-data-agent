from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
import time
from typing import Any, AsyncIterator
from uuid import uuid4

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.agent.agentscope_events import encode_sse, event_to_sse
from app.agent.agentscope_runtime import AgentScopeRuntime, RuntimeEvent
from app.agent.skills import SkillRegistry
from app.audit import AuditStore
from app.auth import Principal, create_cube_token, principal_from_request
from app.config import MAX_QUESTION_LENGTH, get_settings
from app.cube.capability import CubeCapability
from app.cube.client import CubeClient, CubeClientError
from app.llm import build_chat_model
from app.presentation import AnswerCard


class MessageRequest(BaseModel):
    question: str = Field(min_length=1, max_length=MAX_QUESTION_LENGTH)


def sse(event: str, data: dict) -> str:
    return encode_sse(event, data)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    async with httpx.AsyncClient(timeout=settings.cube_timeout_seconds) as http_client:
        cube_client = CubeClient(settings, http_client=http_client)
        chat_model = build_chat_model(settings)
        skill_registry = SkillRegistry.from_directory()
        cube_capability = CubeCapability(
            settings=settings,
            client=cube_client,
            llm=chat_model,
            answerer=None,
            allowed_views=skill_registry.allowed_views(),
        )

        try:
            app.state.runtime = AgentScopeRuntime(
                model=chat_model,
                cube_capability=cube_capability,
                history_character_budget=settings.conversation_history_character_budget,
            )
            app.state.cube_capability = cube_capability
            app.state.cube_client = cube_client
            app.state.audit = AuditStore("data/audit.sqlite")
            yield
        finally:
            await chat_model.aclose()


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


@app.get("/readyz")
async def readyz(request: Request):
    capability = request.app.state.cube_capability
    token = create_cube_token(capability.settings, Principal(role="admin", region=None))
    try:
        with capability.client.token_context(token):
            await capability.client.get_meta()
    except CubeClientError:
        return JSONResponse(
            status_code=503,
            content={
                "status": "not_ready",
                "dependencies": {"cube": "unavailable"},
            },
        )
    return {"status": "ready", "dependencies": {"cube": "ok"}}


@app.get("/config", include_in_schema=False)
async def public_config():
    return {"max_question_length": MAX_QUESTION_LENGTH}


_TRACE_TITLES = {
    "agent": "Agent 执行",
    "tool": "工具调用",
}


def _frontend_trace_event(event: RuntimeEvent) -> RuntimeEvent:
    step = event.payload.get("step")
    if not isinstance(step, dict) or not isinstance(step.get("id"), str):
        raise ValueError("trace event requires a step id")
    step_id = step["id"]
    return RuntimeEvent(
        "trace",
        {
            "step": {
                "id": step_id,
                "title": step.get("title") or _TRACE_TITLES.get(step_id, step_id),
                "summary": step.get("summary", ""),
                "input": step.get("input"),
                "output": step.get("output"),
            }
        },
    )


def _visualization_id(visualization: Any) -> str:
    if hasattr(visualization, "model_dump"):
        visualization = visualization.model_dump(mode="json")
    if not isinstance(visualization, dict):
        raise ValueError("visualization event requires a visualization")
    source_refs = visualization.get("source_refs")
    if isinstance(source_refs, list) and source_refs:
        return ",".join(str(item) for item in source_refs)
    return str(visualization.get("title") or "visualization")


def _answer_card_artifacts(
    answer_card: AnswerCard,
    *,
    emitted_evidence: set[str],
    emitted_visualizations: set[str],
):
    for reference in answer_card.evidence:
        if reference.id in emitted_evidence:
            continue
        emitted_evidence.add(reference.id)
        yield RuntimeEvent(
            "evidence",
            {"evidence": reference.model_dump(mode="json")},
        )
    for visualization in answer_card.visualizations:
        visualization_id = _visualization_id(visualization)
        if visualization_id in emitted_visualizations:
            continue
        emitted_visualizations.add(visualization_id)
        yield RuntimeEvent(
            "visualization",
            {"visualization": visualization.model_dump(mode="json")},
        )


def _record_completed_audit(
    request: Request,
    *,
    run_id: str,
    thread_id: str,
    started: float,
    final_state: dict[str, Any],
) -> None:
    evidence = final_state.get("evidence")
    evidence = evidence if isinstance(evidence, dict) else {}
    capabilities_used = final_state.get("capabilities_used")
    capabilities_used = capabilities_used if isinstance(capabilities_used, list) else []
    is_cube_run = "cube_query" in capabilities_used
    query_bundle = final_state.get("cube_queries")
    if not isinstance(query_bundle, list):
        cube_query = final_state.get("cube_query")
        query_bundle = [cube_query] if is_cube_run and isinstance(cube_query, dict) else []
    result_bundle = final_state.get("cube_results")
    if result_bundle is None and is_cube_run:
        result_bundle = evidence.get("data")
    pack = final_state.get("evidence_pack")
    pack_row_count = getattr(pack, "row_count", None)
    if isinstance(pack, dict):
        pack_row_count = pack.get("row_count")
    request.app.state.audit.record(
        run_id=run_id,
        thread_id=thread_id,
        query=final_state.get("cube_query", {}) if is_cube_run else {},
        queries=query_bundle,
        result=result_bundle,
        evidence_refs=[
            item.get("name", "") for item in query_bundle if isinstance(item, dict)
        ],
        capabilities_used=capabilities_used,
        skill=final_state.get("selected_skill"),
        model_version=request.app.state.cube_capability.model_version,
        latency_ms=round((time.perf_counter() - started) * 1000),
        result_row_count=evidence.get("row_count", pack_row_count),
        error_code=None,
    )


def _record_failed_audit(
    request: Request,
    *,
    run_id: str,
    thread_id: str,
    started: float,
    error_code: str,
) -> None:
    try:
        request.app.state.audit.record(
            run_id=run_id,
            thread_id=thread_id,
            query={},
            skill=None,
            model_version=request.app.state.cube_capability.model_version,
            latency_ms=round((time.perf_counter() - started) * 1000),
            result_row_count=None,
            error_code=error_code,
        )
    except Exception:
        pass


@app.post("/threads/{thread_id}/messages")
async def send_message(thread_id: str, body: MessageRequest, request: Request):
    runtime = request.app.state.runtime

    async def event_stream() -> AsyncIterator[str]:
        run_id = f"run_{uuid4().hex}"
        started = time.perf_counter()
        emitted_evidence: set[str] = set()
        emitted_visualizations: set[str] = set()
        emitted_trace: set[str] = set()
        streamed_text = False
        try:
            principal = principal_from_request(request)
            principal_data = {"role": principal.role, "region": principal.region}
            async for event in runtime.run_turn(
                body.question,
                thread_id,
                principal_data,
            ):
                if event.kind == "text_delta":
                    streamed_text = True
                    yield event_to_sse(event, run_id=run_id, thread_id=thread_id)
                    continue
                if event.kind == "status":
                    yield event_to_sse(event, run_id=run_id, thread_id=thread_id)
                    continue
                if event.kind == "trace":
                    trace_event = _frontend_trace_event(event)
                    emitted_trace.add(trace_event.payload["step"]["id"])
                    yield event_to_sse(trace_event, run_id=run_id, thread_id=thread_id)
                    continue
                if event.kind == "evidence":
                    # The runtime's early EvidencePack does not yet carry the
                    # Cube queries needed for replayable source references.
                    # The completed state follows immediately with that data.
                    continue
                if event.kind == "visualization":
                    visualization = event.payload.get("visualization")
                    visualization_id = _visualization_id(visualization)
                    if visualization_id not in emitted_visualizations:
                        emitted_visualizations.add(visualization_id)
                        yield event_to_sse(event, run_id=run_id, thread_id=thread_id)
                    continue
                if event.kind == "failed":
                    _record_failed_audit(
                        request,
                        run_id=run_id,
                        thread_id=thread_id,
                        started=started,
                        error_code=str(event.payload.get("code") or "AGENT_ERROR"),
                    )
                    yield event_to_sse(event, run_id=run_id, thread_id=thread_id)
                    return
                if event.kind == "completed":
                    final_state = event.payload
                    answer_card = AnswerCard.from_state(final_state)
                    for step in answer_card.trace:
                        if step.id in emitted_trace:
                            continue
                        emitted_trace.add(step.id)
                        yield event_to_sse(
                            RuntimeEvent("trace", {"step": step.model_dump(mode="json")}),
                            run_id=run_id,
                            thread_id=thread_id,
                        )
                    for artifact in _answer_card_artifacts(
                        answer_card,
                        emitted_evidence=emitted_evidence,
                        emitted_visualizations=emitted_visualizations,
                    ):
                        yield event_to_sse(artifact, run_id=run_id, thread_id=thread_id)
                    if answer_card.text and not streamed_text:
                        yield event_to_sse(
                            RuntimeEvent("text_delta", {"text": answer_card.text}),
                            run_id=run_id,
                            thread_id=thread_id,
                        )
                    _record_completed_audit(
                        request,
                        run_id=run_id,
                        thread_id=thread_id,
                        started=started,
                        final_state=final_state,
                    )
                    yield event_to_sse(
                        RuntimeEvent(
                            "completed",
                            {
                                "answer": final_state.get("answer", ""),
                                "evidence": final_state.get("evidence", {}),
                                "semantic_context": final_state.get("semantic_context", {}),
                                "needs_clarification": bool(
                                    final_state.get("needs_clarification")
                                ),
                                "answer_card": answer_card.model_dump(mode="json"),
                            },
                        ),
                        run_id=run_id,
                        thread_id=thread_id,
                    )
                    return
            raise RuntimeError("runtime stream ended without a terminal event")
        except Exception:  # the stream must always close with a safe error
            _record_failed_audit(
                request,
                run_id=run_id,
                thread_id=thread_id,
                started=started,
                error_code="AGENT_ERROR",
            )
            yield event_to_sse(
                RuntimeEvent(
                    "failed",
                    {"code": "AGENT_ERROR", "message": "请求处理失败，请稍后重试。"},
                ),
                run_id=run_id,
                thread_id=thread_id,
            )

    return StreamingResponse(event_stream(), media_type="text/event-stream")
