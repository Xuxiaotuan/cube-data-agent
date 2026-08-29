from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from typing import Any

from app.auth import Principal, create_cube_token
from app.config import Settings
from app.cube.catalog import SemanticCatalog
from app.cube.client import CubeClient
from app.cube.workflow import build_cube_data_workflow
from app.state import AgentState


TextEmitter = Callable[[str], Awaitable[None]]


class CubeCapability:
    """Lazy, request-scoped access for the governed Cube tool."""

    def __init__(
        self,
        *,
        settings: Settings,
        client: CubeClient,
        llm: Any,
        answerer: Any,
        allowed_views: set[str],
    ):
        self.settings = settings
        self.client = client
        self.llm = llm
        self.answerer = answerer
        self.allowed_views = allowed_views
        self.catalog: SemanticCatalog | None = None
        self._workflow = None
        self._lock = asyncio.Lock()
        self._text_emitter: ContextVar[TextEmitter | None] = ContextVar(
            "cube_text_emitter",
            default=None,
        )

    async def _emit_text(self, text: str) -> None:
        emitter = self._text_emitter.get()
        if emitter is not None:
            await emitter(text)

    async def _ensure_workflow(self):
        if self._workflow is not None:
            return self._workflow
        async with self._lock:
            if self._workflow is None:
                meta = await self.client.get_meta()
                self.catalog = SemanticCatalog.from_meta(meta)
                self._workflow = build_cube_data_workflow(
                    llm=self.llm,
                    cube_client=self.client,
                    catalog=self.catalog,
                    allowed_views=self.allowed_views,
                    answerer=self.answerer,
                    text_emitter=self._emit_text,
                )
        return self._workflow

    @property
    def model_version(self) -> str | None:
        return self.catalog.model_version if self.catalog else None

    async def invoke(
        self,
        state: AgentState,
        principal: Principal,
        *,
        emit_text: TextEmitter | None = None,
    ) -> dict[str, Any]:
        token = create_cube_token(self.settings, principal)
        emitter_token = self._text_emitter.set(emit_text)
        try:
            with self.client.token_context(token):
                workflow = await self._ensure_workflow()
                return await workflow(state)
        finally:
            self._text_emitter.reset(emitter_token)
