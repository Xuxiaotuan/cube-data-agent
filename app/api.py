from __future__ import annotations

import json
import time
from uuid import uuid4
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.agent.graph import build_sales_graph
from app.audit import AuditStore
from app.auth import create_cube_token, principal_from_request
from app.config import get_settings
from app.cube.catalog import SemanticCatalog
from app.cube.client import CubeClient, CubeClientError
from app.llm import build_chat_model
from app.state import async_sqlite_checkpointer


class MessageRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)


def sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    cube_client = CubeClient(settings)
    meta = await cube_client.get_meta()
    catalog = SemanticCatalog.from_meta(meta)
    chat_model = build_chat_model(settings)
    async with async_sqlite_checkpointer("data/checkpoints.sqlite") as checkpointer:
        app.state.graph = build_sales_graph(
            llm=chat_model,
            cube_client=cube_client,
            catalog=catalog,
            allowed_views={"sales", "inventory"},
            checkpointer=checkpointer,
            answerer=chat_model,
        )
        app.state.catalog = catalog
        app.state.cube_client = cube_client
        app.state.audit = AuditStore("data/audit.sqlite")
        yield


app = FastAPI(title="Cube Data Agent", version="0.1.0", lifespan=lifespan)


@app.get("/healthz")
async def healthz(request: Request):
    return {"status": "ok", "views": sorted(request.app.state.catalog.views)}


@app.post("/threads/{thread_id}/messages")
async def send_message(thread_id: str, body: MessageRequest, request: Request):
    graph = request.app.state.graph
    config = {"configurable": {"thread_id": thread_id}}

    async def event_stream() -> AsyncIterator[str]:
        run_id = f"run_{uuid4().hex}"
        started = time.perf_counter()
        yield sse("planning", {"run_id": run_id, "thread_id": thread_id, "node": "understand_question"})
        try:
            principal = principal_from_request(request)
            token = create_cube_token(get_settings(), principal)
            yield sse("querying", {"run_id": run_id, "node": "execute_cube_query"})
            with request.app.state.cube_client.token_context(token):
                result = await graph.ainvoke({"question": body.question}, config)
            if result.get("needs_clarification"):
                yield sse("clarification", {"run_id": run_id, "node": "clarify", "answer": result["answer"]})
                return
            request.app.state.audit.record(
                run_id=run_id,
                thread_id=thread_id,
                query=result["cube_query"],
                skill=result.get("selected_skill"),
                model_version=request.app.state.catalog.model_version,
                latency_ms=round((time.perf_counter() - started) * 1000),
                result_row_count=result["evidence"]["row_count"],
            )
            yield sse("analyzing", {
                "run_id": run_id,
                "node": result.get("selected_skill", "analyze_results"),
                "row_count": result["evidence"]["row_count"],
            })
            yield sse("answering", {"run_id": run_id, "node": "compose_answer"})
            yield sse("completed", {
                "run_id": run_id,
                "answer": result["answer"],
                "evidence": result["evidence"],
                "semantic_context": result.get("semantic_context", {}),
            })
        except CubeClientError as exc:
            request.app.state.audit.record(
                run_id=run_id, thread_id=thread_id, query={}, skill=None,
                model_version=request.app.state.catalog.model_version,
                latency_ms=round((time.perf_counter() - started) * 1000),
                result_row_count=None, error_code=exc.code,
            )
            yield sse("failed", {"run_id": run_id, "code": exc.code, "message": str(exc)})
        except Exception as exc:  # the stream must always close with a safe error
            request.app.state.audit.record(
                run_id=run_id, thread_id=thread_id, query={}, skill=None,
                model_version=request.app.state.catalog.model_version,
                latency_ms=round((time.perf_counter() - started) * 1000),
                result_row_count=None, error_code="AGENT_ERROR",
            )
            yield sse("failed", {"run_id": run_id, "code": "AGENT_ERROR", "message": str(exc)})

    return StreamingResponse(event_stream(), media_type="text/event-stream")
