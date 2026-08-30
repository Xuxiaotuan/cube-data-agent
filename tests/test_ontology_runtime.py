from __future__ import annotations

from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.actions.service import ActionService
from app.auth import Principal
from app.config import Settings
from app.ontology.capability import OntologyCapability
from app.ontology import runtime


class RecordingLifecycle:
    def __init__(self, gateway=object(), *, probe_error: Exception | None = None):
        self.gateway = gateway
        self.probe_error = probe_error
        self.probe_calls = 0
        self.close_calls = 0

    async def probe(self) -> None:
        self.probe_calls += 1
        if self.probe_error is not None:
            raise self.probe_error

    async def close(self) -> None:
        self.close_calls += 1


def local_settings(tmp_path, **updates) -> Settings:
    values = {
        "ONTOLOGY_DATABASE_URL": (
            "postgresql://ontology_app:ontology_app@localhost:5432/analytics"
        ),
        "ACTION_STORE_PATH": str(tmp_path / "actions.sqlite"),
    }
    values.update(updates)
    return Settings(_env_file=None, **values)


def test_settings_expose_only_the_local_ontology_pool_configuration():
    settings = Settings(_env_file=None)

    assert settings.ontology_database_url == (
        "postgresql://ontology_app:ontology_app@localhost:5432/analytics"
    )
    assert settings.ontology_pool_min_size == 1
    assert settings.ontology_pool_max_size == 10
    assert "ontology_database_url" in Settings.model_fields
    assert not any(name.startswith("postgres_") for name in Settings.model_fields)


@pytest.mark.parametrize(
    "values",
    [
        {"ONTOLOGY_POOL_MIN_SIZE": 0},
        {"ONTOLOGY_POOL_MAX_SIZE": 0},
        {"ONTOLOGY_POOL_MIN_SIZE": 3, "ONTOLOGY_POOL_MAX_SIZE": 2},
    ],
)
def test_settings_reject_invalid_local_ontology_pool_sizes(values):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **values)


@pytest.mark.parametrize(
    "database_url",
    ["", "   ", "http://localhost/analytics", "sqlite:///data/ontology.sqlite"],
)
def test_settings_reject_invalid_local_ontology_database_urls(database_url):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, ONTOLOGY_DATABASE_URL=database_url)


@pytest.mark.asyncio
async def test_runtime_builds_local_gateway_capability_action_service_and_lifecycle(
    monkeypatch,
    tmp_path,
):
    infrastructure_runtime = RecordingLifecycle()
    calls = []

    async def create_runtime(conninfo, *, min_size, max_size):
        calls.append((conninfo, min_size, max_size))
        return infrastructure_runtime

    monkeypatch.setattr(
        "app.ontology.runtime.create_postgres_ontology_runtime",
        create_runtime,
    )
    settings = local_settings(
        tmp_path,
        ONTOLOGY_POOL_MIN_SIZE=2,
        ONTOLOGY_POOL_MAX_SIZE=7,
    )

    services = await runtime.build_local_ontology_action_services(settings)

    assert calls == [(settings.ontology_database_url, 2, 7)]
    assert isinstance(services.ontology_capability, OntologyCapability)
    assert isinstance(services.action_service, ActionService)
    assert services.action_service.store.path == tmp_path / "actions.sqlite"

    await services.probe()
    await services.close()
    assert infrastructure_runtime.probe_calls == 1
    assert infrastructure_runtime.close_calls == 1

    action = SimpleNamespace(owner_tenant="tenant-a", created_by_subject="user-a")
    allowed = Principal(
        role="admin",
        region=None,
        subject="user-a",
        tenant="tenant-a",
        scopes=frozenset({"action:read"}),
    )
    denied = Principal(
        role="admin",
        region=None,
        subject="user-a",
        tenant="tenant-a",
        scopes=frozenset(),
    )
    assert services.action_service.authorize(allowed, action)
    assert not services.action_service.authorize(denied, action)


@pytest.mark.asyncio
async def test_runtime_closes_pool_when_service_assembly_fails(monkeypatch, tmp_path):
    infrastructure_runtime = RecordingLifecycle()

    async def create_runtime(*args, **kwargs):
        return infrastructure_runtime

    def fail_store(path):
        raise RuntimeError("store failed")

    monkeypatch.setattr(
        "app.ontology.runtime.create_postgres_ontology_runtime",
        create_runtime,
    )
    monkeypatch.setattr("app.ontology.runtime.ActionStore", fail_store)

    with pytest.raises(RuntimeError, match="store failed"):
        await runtime.build_local_ontology_action_services(local_settings(tmp_path))

    assert infrastructure_runtime.close_calls == 1
