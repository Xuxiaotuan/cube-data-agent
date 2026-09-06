from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.initialize_semantic_manifest import initialize_semantic_manifest
from app.ontology.manifest import load_bundled_semantic_manifest


@pytest.mark.asyncio
async def test_explicit_initializer_bootstraps_the_bundled_manifest_and_closes_runtime():
    expected = load_bundled_semantic_manifest()
    expected_catalog = object()

    class Gateway:
        def __init__(self):
            self.received = None

        async def initialize_semantic_manifest(self, manifest, *, catalog):
            self.received = manifest
            assert catalog is expected_catalog
            return True

    class Runtime:
        def __init__(self):
            self.gateway = Gateway()
            self.closed = False

        async def close(self):
            self.closed = True

    runtime = Runtime()
    settings = SimpleNamespace(
        ontology_database_url="postgresql://redacted",
        ontology_pool_min_size=1,
        ontology_pool_max_size=2,
    )

    async def runtime_factory(conninfo, *, min_size, max_size):
        assert (conninfo, min_size, max_size) == ("postgresql://redacted", 1, 2)
        return runtime

    async def catalog_provider(settings):
        return expected_catalog

    result = await initialize_semantic_manifest(
        settings=settings,
        runtime_factory=runtime_factory,
        catalog_provider=catalog_provider,
    )

    assert runtime.gateway.received == expected
    assert runtime.closed is True
    assert result == {
        "initialized": True,
        "manifest_id": "sales-ontology-manifest",
        "version": 1,
    }
