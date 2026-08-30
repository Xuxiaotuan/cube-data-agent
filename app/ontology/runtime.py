from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol

from app.actions.service import ActionService
from app.actions.store import ActionStore
from app.auth import Principal
from app.config import Settings
from app.infrastructure.postgres_ontology_gateway import (
    create_postgres_ontology_runtime,
)
from app.ontology.capability import OntologyCapability
from app.ontology.change_service import OntologyChangeService
from app.ontology.gateway import OntologyGateway


class OntologyRuntimeLifecycle(Protocol):
    gateway: OntologyGateway

    async def probe(self) -> None: ...

    async def close(self) -> None: ...


class OntologyMetadataUnavailableError(RuntimeError):
    pass


@dataclass(frozen=True)
class OntologyActionServices:
    ontology_capability: OntologyCapability
    action_service: ActionService
    change_service: OntologyChangeService
    lifecycle: OntologyRuntimeLifecycle

    async def probe(self) -> None:
        await self.lifecycle.probe()

    async def close(self) -> None:
        await self.lifecycle.close()


_ACTION_SCOPES = {
    "action:read",
    "action:confirm",
    "action:cancel",
    "action:reconcile",
}


async def _member_validation_unavailable(_: str) -> bool:
    raise OntologyMetadataUnavailableError("Cube member validation is unavailable")


async def build_local_ontology_action_services(
    settings: Settings,
    *,
    member_exists: Callable[[str], Awaitable[bool]] = _member_validation_unavailable,
) -> OntologyActionServices:
    lifecycle = await create_postgres_ontology_runtime(
        settings.ontology_database_url,
        min_size=settings.ontology_pool_min_size,
        max_size=settings.ontology_pool_max_size,
    )
    try:
        gateway = lifecycle.gateway
        return OntologyActionServices(
            ontology_capability=OntologyCapability(gateway),
            action_service=ActionService(
                store=ActionStore(settings.action_store_path),
                gateway=gateway,
                authorize=_authorize_action,
            ),
            change_service=OntologyChangeService(
                gateway,
                member_exists=member_exists,
            ),
            lifecycle=lifecycle,
        )
    except BaseException:
        await lifecycle.close()
        raise


def _authorize_action(principal: Principal, action: Any) -> bool:
    return bool(principal.scopes & _ACTION_SCOPES)
