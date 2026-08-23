from __future__ import annotations

import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.runnables import RunnableConfig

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
        self._principal: ContextVar[Principal | None] = ContextVar("cube_principal", default=None)

    @contextmanager
    def principal_context(self, principal: Principal):
        marker = self._principal.set(principal)
        try:
            yield
        finally:
            self._principal.reset(marker)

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
                )
        return self._graph

    @property
    def model_version(self) -> str | None:
        return self.catalog.model_version if self.catalog else None

    async def invoke(
        self,
        state: AgentState,
        config: RunnableConfig,
    ) -> dict[str, Any]:
        graph = await self._ensure_graph()
        principal = self._principal.get()
        if principal is None:
            raise RuntimeError("Cube capability requires a request principal")
        token = create_cube_token(self.settings, principal)
        with self.client.token_context(token):
            return await graph.ainvoke(state, config=config)
