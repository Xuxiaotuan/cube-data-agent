from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.runnables import RunnableConfig

from app.agent.capabilities import SkillExecutionContext, TextEmitter
from app.agent.graph import build_cube_data_graph
from app.auth import Principal, create_cube_token
from app.config import Settings
from app.cube.catalog import SemanticCatalog
from app.cube.client import CubeClient
from app.state import AgentState


class CubeCapability:
    """Lazy, request-scoped Cube access shared by Team Skills."""

    def __init__(
        self,
        *,
        settings: Settings,
        client: CubeClient,
        llm: BaseChatModel,
        checkpointer: Any,
        answerer: BaseChatModel,
        allowed_views: set[str],
    ):
        self.settings = settings
        self.client = client
        self.llm = llm
        self.checkpointer = checkpointer
        self.answerer = answerer
        self.allowed_views = allowed_views
        self.catalog: SemanticCatalog | None = None
        self._graph = None
        self._lock = asyncio.Lock()
        self._text_emitter: ContextVar[TextEmitter | None] = ContextVar(
            "cube_text_emitter",
            default=None,
        )

    async def _emit_text(self, text: str) -> None:
        emitter = self._text_emitter.get()
        if emitter is not None:
            await emitter(text)

    async def _ensure_graph(self):
        if self._graph is not None:
            return self._graph
        async with self._lock:
            if self._graph is None:
                meta = await self.client.get_meta()
                self.catalog = SemanticCatalog.from_meta(meta)
                self._graph = build_cube_data_graph(
                    llm=self.llm,
                    cube_client=self.client,
                    catalog=self.catalog,
                    allowed_views=self.allowed_views,
                    checkpointer=self.checkpointer,
                    answerer=self.answerer,
                    text_emitter=self._emit_text,
                )
        return self._graph

    @property
    def model_version(self) -> str | None:
        return self.catalog.model_version if self.catalog else None

    async def invoke(
        self,
        state: AgentState,
        config: RunnableConfig,
        principal: Principal,
        *,
        emit_text: TextEmitter | None = None,
    ) -> dict[str, Any]:
        token = create_cube_token(self.settings, principal)
        emitter_token = self._text_emitter.set(emit_text)
        try:
            with self.client.token_context(token):
                graph = await self._ensure_graph()
                return await graph.ainvoke(state, config=config)
        finally:
            self._text_emitter.reset(emitter_token)


def build_cube_runner() -> Callable[
    [SkillExecutionContext], Awaitable[dict[str, Any]]
]:
    """Adapt the request-scoped Cube capability to a Team Skill runner."""

    async def run(context: SkillExecutionContext) -> dict[str, Any]:
        claims = context.state.get("request_principal")
        if not claims or not claims.get("role"):
            raise RuntimeError("Cube capability requires a request principal")
        principal = Principal(role=claims["role"], region=claims.get("region"))
        cube = context.capabilities["cube_query"]
        return await cube.invoke(
            context.state,
            context.config,
            principal,
            emit_text=context.emit_text,
        )

    return run
