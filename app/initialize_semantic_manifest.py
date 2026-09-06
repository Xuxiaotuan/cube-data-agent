from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable

from app.auth import Principal, create_cube_token
from app.config import Settings, get_settings
from app.cube.catalog import SemanticCatalog
from app.cube.client import CubeClient
from app.infrastructure.postgres_ontology_gateway import (
    create_postgres_ontology_runtime,
)
from app.ontology.manifest import load_bundled_semantic_manifest


async def load_cube_catalog(settings: Settings) -> SemanticCatalog:
    client = CubeClient(settings)
    principal = Principal(
        role="admin",
        region=None,
        subject="system:manifest-initialization",
        tenant="system",
    )
    token = create_cube_token(settings, principal)
    with client.token_context(token):
        return SemanticCatalog.from_meta(await client.get_meta())


async def initialize_semantic_manifest(
    *,
    settings: Settings | None = None,
    runtime_factory=create_postgres_ontology_runtime,
    catalog_provider: Callable[[Settings], Awaitable[SemanticCatalog]] = load_cube_catalog,
) -> dict[str, str | int | bool]:
    settings = settings or get_settings()
    manifest = load_bundled_semantic_manifest()
    catalog = await catalog_provider(settings)
    runtime = await runtime_factory(
        settings.ontology_database_url,
        min_size=settings.ontology_pool_min_size,
        max_size=settings.ontology_pool_max_size,
    )
    try:
        initialized = await runtime.gateway.initialize_semantic_manifest(
            manifest,
            catalog=catalog,
        )
        return {
            "initialized": initialized,
            "manifest_id": manifest.manifest_id,
            "version": manifest.version,
        }
    finally:
        await runtime.close()


def main() -> None:
    print(json.dumps(asyncio.run(initialize_semantic_manifest()), ensure_ascii=False))


if __name__ == "__main__":
    main()
