from __future__ import annotations

from typing import Any
from contextlib import contextmanager
from contextvars import ContextVar

import httpx

from app.config import Settings


class CubeClientError(RuntimeError):
    def __init__(self, code: str, message: str, status_code: int | None = None):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


class CubeClient:
    def __init__(self, settings: Settings, http_client: httpx.AsyncClient | None = None):
        self.settings = settings
        self._http = http_client
        self._token: ContextVar[str | None] = ContextVar("cube_token", default=None)

    def _headers(self) -> dict[str, str]:
        token = self._token.get()
        if token is None:
            raise CubeClientError("CUBE_AUTH_REQUIRED", "Cube request requires an authorization context")
        return {"Authorization": token}

    @contextmanager
    def token_context(self, token: str):
        marker = self._token.set(token)
        try:
            yield
        finally:
            self._token.reset(marker)

    async def aclose(self) -> None:
        if self._http is not None:
            await self._http.aclose()

    async def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        owns_client = self._http is None
        client = self._http or httpx.AsyncClient(timeout=self.settings.cube_timeout_seconds)
        try:
            response = await client.request(method, f"{self.settings.cube_api_url}/{path}", headers=self._headers(), **kwargs)
            if response.status_code >= 400:
                code = "CUBE_HTTP_ERROR"
                if response.status_code == 401:
                    code = "CUBE_UNAUTHORIZED"
                elif response.status_code == 404:
                    code = "CUBE_NOT_FOUND"
                raise CubeClientError(code, response.text[:500], response.status_code)
            try:
                return response.json()
            except ValueError as exc:
                raise CubeClientError("CUBE_INVALID_JSON", "Cube returned invalid JSON", response.status_code) from exc
        except httpx.TimeoutException as exc:
            raise CubeClientError("CUBE_TIMEOUT", "Cube request timed out") from exc
        except httpx.HTTPError as exc:
            raise CubeClientError("CUBE_NETWORK_ERROR", "Cube request failed") from exc
        finally:
            if owns_client:
                await client.aclose()

    async def get_meta(self) -> dict[str, Any]:
        return await self._request("GET", "meta")

    async def load(self, query: dict[str, Any]) -> dict[str, Any]:
        return await self._request("POST", "load", json={"query": query})
