from __future__ import annotations

from typing import Any
from uuid import uuid4

from app.cube.catalog import SemanticCatalog
from app.cube.client import CubeClient
from app.cube.contracts import CubeQuery
from app.cube.query import CubeQueryValidator


class CubeTools:
    """The only application tools allowed to touch Cube data APIs."""

    def __init__(self, client: CubeClient, catalog: SemanticCatalog, allowed_views: set[str]):
        self.client = client
        self.catalog = catalog
        self.allowed_views = allowed_views

    async def get_cube_meta(self) -> dict[str, Any]:
        return await self.client.get_meta()

    def search_semantic_members(self, text: str, view: str | None = None) -> list[dict[str, Any]]:
        views = [view] if view else list(self.catalog.views)
        matches = []
        for candidate_view in views:
            for member in self.catalog.views.get(candidate_view, {}).values():
                haystack = " ".join([member.name, member.description or "", str(member.meta)])
                if text.casefold() in haystack.casefold():
                    matches.append({"name": member.name, "kind": member.kind, "description": member.description})
        return matches

    def validate_cube_query(self, query: CubeQuery) -> dict[str, Any]:
        return CubeQueryValidator(self.catalog, self.allowed_views).validate_and_dump(query)

    async def execute_cube_query(self, query: CubeQuery) -> dict[str, Any]:
        body = self.validate_cube_query(query)
        return await self.client.load(body)

    async def execute_cube_query_with_metadata(self, query: CubeQuery) -> dict[str, Any]:
        body = self.validate_cube_query(query)
        result = await self.client.load(body)
        return {
            "tool": "execute_cube_query",
            "tool_call_id": f"cube_{uuid4().hex}",
            "query_summary": {
                "measures": body.get("measures", []),
                "dimensions": body.get("dimensions", []),
                "timeDimensions": body.get("timeDimensions", []),
            },
            "data": result.get("data", []),
        }

    async def get_dimension_values(self, member: str, limit: int = 100) -> list[str]:
        view = member.split(".", 1)[0]
        if view not in self.allowed_views or not self.catalog.has_member(view, member, "dimension"):
            raise ValueError(f"dimension is not allowed: {member}")
        query = CubeQuery(dimensions=[member], limit=min(limit, 500))
        body = query.model_dump(by_alias=True, exclude_none=True)
        result = await self.client.load(body)
        return [row[member] for row in result.get("data", []) if member in row]
