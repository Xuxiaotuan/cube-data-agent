from __future__ import annotations

import inspect
import time
from collections.abc import Awaitable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Protocol
from uuid import uuid4

import httpx
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, TypeAdapter, ValidationError

from app.actions.contracts import ActionRecord
from app.actions.service import (
    ActionAccessError,
    InvalidActionTransitionError,
    MissingSubjectError,
    StaleActionVersionError,
)
from app.agent.agentscope_events import encode_sse, event_to_sse
from app.agent.agentscope_runtime import AgentScopeRuntime, RuntimeEvent
from app.agent.skills import SkillRegistry
from app.audit import AuditStore
from app.auth import Principal, create_cube_token, principal_from_request
from app.config import MAX_QUESTION_LENGTH, Settings, get_settings
from app.cube.capability import CubeCapability
from app.cube.catalog import SemanticCatalog
from app.cube.client import CubeClient, CubeClientError
from app.llm import build_chat_model
from app.ontology.change_contracts import (
    CreateOntologyChange,
    OntologyChangeRequest,
    OntologySource,
    OntologySourceContext,
    OntologySourceDetail,
    OntologyTargetKind,
)
from app.ontology.change_service import (
    ChangeAccessError,
    InvalidChangeTransitionError,
    MissingChangeIdentityError,
    SelfApprovalError,
    StaleChangeVersionError,
)
from app.ontology.contracts import NonEmptyStr, StrictContract
from app.ontology.runtime import (
    OntologyActionServices,
    OntologyMetadataUnavailableError,
    build_local_ontology_action_services,
)
from app.ontology.manifest import (
    OntologyContextLimitError,
    SemanticManifest,
    compile_ontology_context,
    semantic_manifest_document,
    validate_manifest_cube_contract,
)
from app.ontology.manifest_change import (
    CreateManifestChange,
    ManifestChangeRequest,
    ManifestChangeService,
    publish_manifest_document,
)
from app.presentation import AnswerCard


class MessageRequest(BaseModel):
    question: str = Field(min_length=1, max_length=MAX_QUESTION_LENGTH)


class ActionCommandRequest(BaseModel):
    expected_version: int = Field(gt=0)


class OntologySubmitRequest(StrictContract):
    expected_version: int = Field(gt=0)


class OntologyApproveRequest(StrictContract):
    expected_request_version: int = Field(gt=0)
    expected_target_version: int = Field(gt=0)


class OntologyRejectRequest(StrictContract):
    expected_version: int = Field(gt=0)
    review_reason: NonEmptyStr


class ManifestApproveRequest(StrictContract):
    expected_request_version: int = Field(gt=0)
    expected_manifest_version: int = Field(gt=0)


class ManifestRejectRequest(StrictContract):
    expected_version: int = Field(gt=0)
    reason: NonEmptyStr


_PUBLIC_ACTION_FIELDS = {
    "action_id",
    "action_type",
    "status",
    "campaign_id",
    "recommendation_claim_id",
    "reason",
    "version",
}

_PUBLIC_ONTOLOGY_SOURCE_FIELDS = {
    "kind",
    "target_id",
    "version",
    "payload",
}
_PUBLIC_ONTOLOGY_CHANGE_FIELDS = {
    "change_id",
    "target_kind",
    "target_id",
    "base_version",
    "proposed_payload",
    "reason",
    "source_run_id",
    "source_evidence_id",
    "status",
    "created_by_subject",
    "reviewed_by_subject",
    "review_reason",
    "created_at",
    "updated_at",
    "submitted_at",
    "reviewed_at",
    "impact_preview",
    "version",
}
_ONTOLOGY_TARGET_KIND_ADAPTER = TypeAdapter(OntologyTargetKind)


def _public_action(value: Any) -> dict[str, Any]:
    action = ActionRecord.model_validate(value)
    return action.model_dump(mode="json", include=_PUBLIC_ACTION_FIELDS)


def _public_ontology_source(value: Any) -> dict[str, Any]:
    source = OntologySource.model_validate(value)
    return source.model_dump(mode="json", include=_PUBLIC_ONTOLOGY_SOURCE_FIELDS)


def _public_ontology_source_detail(value: Any) -> dict[str, Any]:
    source = OntologySourceDetail.model_validate(value)
    return source.model_dump(mode="json")


def _public_ontology_change(value: Any) -> dict[str, Any]:
    change = OntologyChangeRequest.model_validate(value)
    return change.model_dump(mode="json", include=_PUBLIC_ONTOLOGY_CHANGE_FIELDS)


def _public_manifest_change(value: Any) -> dict[str, Any]:
    change = ManifestChangeRequest.model_validate(value)
    payload = change.model_dump(mode="json", exclude={"tenant_id"})
    payload["document"] = semantic_manifest_document(change.document)
    return payload


def _ontology_source_detail(
    source: OntologySource,
    visible_sources: list[OntologySource],
) -> OntologySourceDetail:
    payload = source.payload
    if source.kind == "object":
        anchor_ids = {payload["object_id"]}
    elif source.kind == "link":
        anchor_ids = {payload["source_object_id"], payload["target_object_id"]}
    elif source.kind == "event":
        anchor_ids = {payload["campaign_id"]}
    elif source.kind == "binding":
        anchor_ids = {payload["object_id"]}
    else:
        anchor_ids = set()

    links = [
        item
        for item in visible_sources
        if item.kind == "link"
        and {
            item.payload["source_object_id"],
            item.payload["target_object_id"],
        }
        & anchor_ids
    ]
    object_ids = set(anchor_ids)
    for item in links:
        object_ids.update(
            (item.payload["source_object_id"], item.payload["target_object_id"])
        )
    context = OntologySourceContext(
        objects=sorted(
            (
                item
                for item in visible_sources
                if item.kind == "object" and item.payload["object_id"] in object_ids
            ),
            key=lambda item: item.target_id,
        ),
        links=sorted(links, key=lambda item: item.target_id),
        events=sorted(
            (
                item
                for item in visible_sources
                if item.kind == "event" and item.payload["campaign_id"] in object_ids
            ),
            key=lambda item: item.target_id,
        ),
        bindings=sorted(
            (
                item
                for item in visible_sources
                if item.kind == "binding" and item.payload["object_id"] in object_ids
            ),
            key=lambda item: item.target_id,
        ),
    )
    return OntologySourceDetail(**source.model_dump(), context=context)


def _public_action_proposal(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    proposal = ActionRecord.model_validate(value)
    if proposal.status.value != "awaiting_confirmation":
        raise ValueError("completed action proposal is not awaiting confirmation")
    return _public_action(proposal)


def _stored_public_action_proposal(
    service: Any,
    value: Any,
    principal: Principal,
) -> dict[str, Any] | None:
    if value is None:
        return None
    advertised = ActionRecord.model_validate(value)
    stored = service.store.get(advertised.action_id)
    if (
        stored is None
        or stored != advertised
        or stored.created_by_subject != principal.subject
        or stored.owner_tenant != principal.tenant
    ):
        raise ValueError("completed action proposal does not match its owner or store")
    return _public_action_proposal(stored)


class OntologyActionFactory(Protocol):
    def __call__(
        self,
        *,
        settings: Settings,
    ) -> OntologyActionServices | Awaitable[OntologyActionServices]: ...


async def build_ontology_action_services(
    factory: OntologyActionFactory,
    *,
    settings: Settings,
) -> OntologyActionServices:
    services = factory(settings=settings)
    if inspect.isawaitable(services):
        services = await services
    if not isinstance(services, OntologyActionServices):
        raise TypeError("ontology action factory returned an invalid service bundle")
    if not all(
        (
            services.ontology_capability is not None,
            services.action_service is not None,
            services.change_service is not None,
            callable(getattr(services.lifecycle, "probe", None)),
            callable(getattr(services.lifecycle, "close", None)),
        )
    ):
        raise ValueError("ontology action factory must fail closed")
    return services


def sse(event: str, data: dict) -> str:
    return encode_sse(event, data)


def _build_cube_member_exists(settings: Settings, cube_client: CubeClient):
    system_principal = Principal(
        role="admin",
        region=None,
        subject="system:ontology-governance",
        tenant="system",
    )

    async def member_exists(member_id: str) -> bool:
        view, separator, member_name = member_id.partition(".")
        if not separator or not view or not member_name:
            return False
        try:
            token = create_cube_token(settings, system_principal)
            with cube_client.token_context(token):
                catalog = SemanticCatalog.from_meta(await cube_client.get_meta())
            return catalog.has_member(view, member_id)
        except Exception:
            raise OntologyMetadataUnavailableError(
                "Cube metadata is unavailable"
            ) from None

    return member_exists


def _build_cube_catalog_provider(settings: Settings, cube_client: CubeClient):
    system_principal = Principal(
        role="admin",
        region=None,
        subject="system:manifest-governance",
        tenant="system",
    )

    async def catalog_provider() -> SemanticCatalog:
        try:
            token = create_cube_token(settings, system_principal)
            with cube_client.token_context(token):
                return SemanticCatalog.from_meta(await cube_client.get_meta())
        except Exception:
            raise OntologyMetadataUnavailableError(
                "Cube metadata is unavailable"
            ) from None

    return catalog_provider


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    async with httpx.AsyncClient(timeout=settings.cube_timeout_seconds) as http_client:
        cube_client = CubeClient(settings, http_client=http_client)
        chat_model = build_chat_model(settings)
        skill_registry = SkillRegistry.from_directory()
        cube_capability = CubeCapability(
            settings=settings,
            client=cube_client,
            llm=chat_model,
            answerer=None,
            allowed_views=skill_registry.allowed_views(),
        )
        audit_store = AuditStore("data/audit.sqlite")
        ontology_actions = None
        try:
            ontology_actions = await build_local_ontology_action_services(
                settings,
                member_exists=_build_cube_member_exists(settings, cube_client),
            )
            await ontology_actions.probe()
            manifest_provider = getattr(ontology_actions.lifecycle, "gateway", None)
            if not callable(getattr(manifest_provider, "get_published_manifest", None)):
                raise RuntimeError("published semantic manifest provider is unavailable")
            semantic_manifest = await manifest_provider.get_published_manifest()
            catalog_provider = _build_cube_catalog_provider(settings, cube_client)
            validate_manifest_cube_contract(
                semantic_manifest,
                await catalog_provider(),
            )
            ontology_context = compile_ontology_context(semantic_manifest)
            ontology_capability = ontology_actions.ontology_capability
            action_service = ontology_actions.action_service
            app.state.runtime = AgentScopeRuntime(
                model=chat_model,
                cube_capability=cube_capability,
                ontology_capability=ontology_capability,
                ontology_context=ontology_context.model_dump(mode="json"),
                action_service=action_service,
                history_character_budget=settings.conversation_history_character_budget,
            )
            app.state.cube_capability = cube_capability
            app.state.cube_client = cube_client
            app.state.ontology_capability = ontology_capability
            app.state.action_service = action_service
            app.state.ontology_change_service = ontology_actions.change_service
            app.state.manifest_change_service = ManifestChangeService(
                manifest_provider,
                catalog_provider=catalog_provider,
            )
            app.state.ontology_action_services = ontology_actions
            app.state.semantic_manifest = semantic_manifest
            app.state.ontology_context = ontology_context
            app.state.audit = audit_store
            yield
        finally:
            try:
                if ontology_actions is not None:
                    await ontology_actions.close()
            finally:
                await chat_model.aclose()


app = FastAPI(title="Cube Data Agent", version="0.2.0", lifespan=lifespan)


@app.middleware("http")
async def ontology_write_run_id(request: Request, call_next):
    run_id = None
    if request.method == "POST" and request.url.path.startswith(
        "/ontology/change-requests"
    ):
        run_id = f"ontology_run_{uuid4().hex}"
    response = await call_next(request)
    if run_id is not None:
        response.headers["X-Run-ID"] = run_id
    return response


app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")


@app.get("/", include_in_schema=False)
async def chat_page():
    return FileResponse(Path(__file__).parent / "static" / "index.html")


@app.get("/healthz")
async def healthz(request: Request):
    capability = request.app.state.cube_capability
    return {
        "status": "ok",
        "cube_initialized": capability.catalog is not None,
        "views": sorted(capability.catalog.views) if capability.catalog else [],
    }


@app.get("/readyz")
async def readyz(request: Request):
    capability = request.app.state.cube_capability
    dependencies = {
        "cube": "ok",
        "ontology": "ok",
        "actions": "ok",
    }
    token = create_cube_token(
        capability.settings,
        Principal(
            role="admin",
            region=None,
            subject="system:readiness",
            tenant="system",
        ),
    )
    try:
        with capability.client.token_context(token):
            await capability.client.get_meta()
    except CubeClientError:
        dependencies["cube"] = "unavailable"

    services = getattr(request.app.state, "ontology_action_services", None)
    if not isinstance(services, OntologyActionServices):
        dependencies["ontology"] = "unavailable"
        dependencies["actions"] = "unavailable"
    else:
        try:
            await services.probe()
        except Exception:
            dependencies["ontology"] = "unavailable"
            dependencies["actions"] = "unavailable"

    if "unavailable" in dependencies.values():
        return JSONResponse(
            status_code=503,
            content={
                "status": "not_ready",
                "dependencies": dependencies,
            },
        )
    return {"status": "ready", "dependencies": dependencies}


@app.get("/config", include_in_schema=False)
async def public_config():
    return {
        "max_question_length": MAX_QUESTION_LENGTH,
        "development_identity_enabled": get_settings().allow_dev_admin,
    }


def _action_service(request: Request):
    service = getattr(request.app.state, "action_service", None)
    if service is None:
        raise HTTPException(status_code=503, detail="action service unavailable")
    return service


def _ontology_change_service(request: Request):
    service = getattr(request.app.state, "ontology_change_service", None)
    if service is None:
        raise HTTPException(status_code=503, detail="ontology governance unavailable")
    return service


def _published_manifest_gateway(request: Request):
    services = getattr(request.app.state, "ontology_action_services", None)
    lifecycle = getattr(services, "lifecycle", None)
    gateway = getattr(lifecycle, "gateway", None)
    if not callable(getattr(gateway, "get_published_manifest", None)):
        raise HTTPException(status_code=503, detail="ontology manifest unavailable")
    return gateway


def _manifest_change_service(request: Request):
    service = getattr(request.app.state, "manifest_change_service", None)
    required_methods = ("create_draft", "get", "submit", "approve", "reject")
    if service is None or not all(
        callable(getattr(service, method, None)) for method in required_methods
    ):
        raise HTTPException(status_code=503, detail="manifest governance unavailable")
    return service


def _verified_ontology_principal(request: Request, *, required_scope: str) -> Principal:
    try:
        principal = principal_from_request(request)
    except Exception:
        raise HTTPException(status_code=401, detail="ontology identity invalid") from None
    if (
        not principal.subject
        or principal.subject != principal.subject.strip()
        or not principal.tenant
        or principal.tenant != principal.tenant.strip()
    ):
        raise HTTPException(status_code=401, detail="ontology identity invalid")
    if required_scope not in principal.scopes:
        raise HTTPException(status_code=403, detail="ontology scope required")
    return principal


async def _validated_ontology_body(request: Request, contract: type[BaseModel]):
    try:
        payload = await request.json()
    except ValueError:
        raise HTTPException(status_code=422, detail="ontology validation failed") from None
    except Exception:
        raise HTTPException(status_code=500, detail="ontology request failed") from None
    try:
        return contract.model_validate(payload)
    except ValidationError:
        raise HTTPException(status_code=422, detail="ontology validation failed") from None


def _validated_ontology_target_kind(value: str | None):
    if value is None:
        return None
    try:
        return _ONTOLOGY_TARGET_KIND_ADAPTER.validate_python(value)
    except ValidationError:
        raise HTTPException(status_code=422, detail="ontology validation failed") from None


def _raise_ontology_operation_error(
    error: Exception,
    *,
    hidden_lookup: bool = False,
    business_validation: bool = False,
) -> None:
    if isinstance(error, OntologyMetadataUnavailableError):
        raise HTTPException(status_code=503, detail="ontology metadata unavailable") from None
    if isinstance(error, MissingChangeIdentityError):
        raise HTTPException(status_code=401, detail="ontology identity invalid") from None
    if isinstance(error, SelfApprovalError):
        raise HTTPException(status_code=403, detail="ontology review forbidden") from None
    if isinstance(error, ChangeAccessError) or (
        hidden_lookup and isinstance(error, LookupError)
    ):
        raise HTTPException(status_code=404, detail="ontology resource unavailable") from None
    if isinstance(error, (StaleChangeVersionError, InvalidChangeTransitionError)):
        raise HTTPException(status_code=409, detail="ontology change conflict") from None
    if business_validation and isinstance(error, ValueError):
        raise HTTPException(status_code=422, detail="ontology validation failed") from None
    raise HTTPException(status_code=500, detail="ontology request failed") from None


def _raise_ontology_projection_error() -> None:
    raise HTTPException(status_code=500, detail="ontology request failed") from None


@app.get("/ontology/manifest")
async def get_ontology_manifest(request: Request):
    _verified_ontology_principal(request, required_scope="ontology:read")
    gateway = _published_manifest_gateway(request)
    try:
        manifest = SemanticManifest.model_validate(await gateway.get_published_manifest())
        return semantic_manifest_document(manifest)
    except Exception:
        raise HTTPException(status_code=503, detail="ontology manifest unavailable") from None


@app.get("/ontology/context")
async def get_ontology_context(request: Request):
    _verified_ontology_principal(request, required_scope="ontology:read")
    gateway = _published_manifest_gateway(request)
    try:
        manifest = SemanticManifest.model_validate(await gateway.get_published_manifest())
        return compile_ontology_context(manifest).model_dump(mode="json")
    except OntologyContextLimitError:
        raise HTTPException(status_code=503, detail="ontology context unavailable") from None
    except Exception:
        raise HTTPException(status_code=503, detail="ontology manifest unavailable") from None


@app.post("/ontology/manifest/change-requests", status_code=201)
async def create_manifest_change(request: Request):
    principal = _verified_ontology_principal(request, required_scope="ontology:edit")
    service = _manifest_change_service(request)
    body = await _validated_ontology_body(request, CreateManifestChange)
    try:
        change = await service.create_draft(body, principal=principal)
        return _public_manifest_change(change)
    except Exception as error:
        _raise_ontology_operation_error(
            error,
            hidden_lookup=True,
            business_validation=True,
        )


@app.get("/ontology/manifest/change-requests/{change_id}")
async def get_manifest_change(change_id: str, request: Request):
    principal = _verified_ontology_principal(request, required_scope="ontology:read")
    service = _manifest_change_service(request)
    try:
        change = await service.get(change_id, principal=principal)
        return _public_manifest_change(change)
    except Exception as error:
        _raise_ontology_operation_error(error, hidden_lookup=True)


@app.post("/ontology/manifest/change-requests/{change_id}/submit")
async def submit_manifest_change(change_id: str, request: Request):
    principal = _verified_ontology_principal(request, required_scope="ontology:edit")
    service = _manifest_change_service(request)
    body = await _validated_ontology_body(request, OntologySubmitRequest)
    try:
        change = await service.submit(
            change_id,
            expected_version=body.expected_version,
            principal=principal,
        )
        return _public_manifest_change(change)
    except Exception as error:
        _raise_ontology_operation_error(
            error,
            hidden_lookup=True,
            business_validation=True,
        )


@app.post("/ontology/manifest/change-requests/{change_id}/approve")
async def approve_manifest_change(change_id: str, request: Request):
    principal = _verified_ontology_principal(request, required_scope="ontology:approve")
    service = _manifest_change_service(request)
    body = await _validated_ontology_body(request, ManifestApproveRequest)
    try:
        change = await service.approve(
            change_id,
            expected_request_version=body.expected_request_version,
            expected_manifest_version=body.expected_manifest_version,
            principal=principal,
        )
    except Exception as error:
        _raise_ontology_operation_error(
            error,
            hidden_lookup=True,
            business_validation=True,
        )

    published = publish_manifest_document(change.document)
    context = compile_ontology_context(published)
    request.app.state.semantic_manifest = published
    request.app.state.ontology_context = context
    runtime = getattr(request.app.state, "runtime", None)
    if runtime is not None:
        runtime.ontology_context = context.model_dump(mode="json")
    return _public_manifest_change(change)


@app.post("/ontology/manifest/change-requests/{change_id}/reject")
async def reject_manifest_change(change_id: str, request: Request):
    principal = _verified_ontology_principal(request, required_scope="ontology:approve")
    service = _manifest_change_service(request)
    body = await _validated_ontology_body(request, ManifestRejectRequest)
    try:
        change = await service.reject(
            change_id,
            expected_version=body.expected_version,
            reason=body.reason,
            principal=principal,
        )
        return _public_manifest_change(change)
    except Exception as error:
        _raise_ontology_operation_error(
            error,
            hidden_lookup=True,
            business_validation=True,
        )


@app.get("/ontology/catalog")
async def get_ontology_catalog(
    request: Request,
    kind: str | None = None,
):
    principal = _verified_ontology_principal(request, required_scope="ontology:read")
    service = _ontology_change_service(request)
    target_kind = _validated_ontology_target_kind(kind)
    try:
        sources = await service.gateway.list_sources(target_kind, principal=principal)
    except Exception as error:
        _raise_ontology_operation_error(error)
    try:
        return [_public_ontology_source(source) for source in sources]
    except Exception:
        _raise_ontology_projection_error()


@app.get("/ontology/sources/{kind}/{target_id:path}")
async def get_ontology_source(
    kind: str,
    target_id: str,
    request: Request,
):
    principal = _verified_ontology_principal(request, required_scope="ontology:read")
    service = _ontology_change_service(request)
    target_kind = _validated_ontology_target_kind(kind)
    try:
        source = await service.gateway.get_source(
            target_kind,
            target_id,
            principal=principal,
        )
        visible_sources = await service.gateway.list_sources(None, principal=principal)
    except Exception as error:
        _raise_ontology_operation_error(error, hidden_lookup=True)
    try:
        return _public_ontology_source_detail(
            _ontology_source_detail(source, visible_sources)
        )
    except Exception:
        _raise_ontology_projection_error()


@app.get("/ontology/change-requests/{change_id}")
async def get_ontology_change(change_id: str, request: Request):
    principal = _verified_ontology_principal(request, required_scope="ontology:read")
    service = _ontology_change_service(request)
    try:
        change = await service.get(change_id, principal=principal)
    except Exception as error:
        _raise_ontology_operation_error(error, hidden_lookup=True)
    try:
        return _public_ontology_change(change)
    except Exception:
        _raise_ontology_projection_error()


@app.post("/ontology/change-requests", status_code=201)
async def create_ontology_change(
    request: Request,
):
    principal = _verified_ontology_principal(request, required_scope="ontology:edit")
    service = _ontology_change_service(request)
    body = await _validated_ontology_body(request, CreateOntologyChange)
    try:
        change = await service.create_draft(body, principal=principal)
    except Exception as error:
        _raise_ontology_operation_error(
            error,
            hidden_lookup=True,
            business_validation=True,
        )
    try:
        return _public_ontology_change(change)
    except Exception:
        _raise_ontology_projection_error()


@app.post("/ontology/change-requests/{change_id}/submit")
async def submit_ontology_change(
    change_id: str,
    request: Request,
):
    principal = _verified_ontology_principal(request, required_scope="ontology:edit")
    service = _ontology_change_service(request)
    body = await _validated_ontology_body(request, OntologySubmitRequest)
    try:
        change = await service.submit(
            change_id,
            expected_version=body.expected_version,
            principal=principal,
        )
    except Exception as error:
        _raise_ontology_operation_error(
            error,
            hidden_lookup=True,
            business_validation=True,
        )
    try:
        return _public_ontology_change(change)
    except Exception:
        _raise_ontology_projection_error()


@app.post("/ontology/change-requests/{change_id}/approve")
async def approve_ontology_change(
    change_id: str,
    request: Request,
):
    principal = _verified_ontology_principal(
        request,
        required_scope="ontology:approve",
    )
    service = _ontology_change_service(request)
    body = await _validated_ontology_body(request, OntologyApproveRequest)
    try:
        change = await service.approve(
            change_id,
            expected_request_version=body.expected_request_version,
            expected_target_version=body.expected_target_version,
            principal=principal,
        )
    except Exception as error:
        _raise_ontology_operation_error(
            error,
            hidden_lookup=True,
            business_validation=True,
        )
    try:
        return _public_ontology_change(change)
    except Exception:
        _raise_ontology_projection_error()


@app.post("/ontology/change-requests/{change_id}/reject")
async def reject_ontology_change(
    change_id: str,
    request: Request,
):
    principal = _verified_ontology_principal(
        request,
        required_scope="ontology:approve",
    )
    service = _ontology_change_service(request)
    body = await _validated_ontology_body(request, OntologyRejectRequest)
    try:
        change = await service.reject(
            change_id,
            expected_version=body.expected_version,
            review_reason=body.review_reason,
            principal=principal,
        )
    except Exception as error:
        _raise_ontology_operation_error(
            error,
            hidden_lookup=True,
            business_validation=True,
        )
    try:
        return _public_ontology_change(change)
    except Exception:
        _raise_ontology_projection_error()


def _action_audit(request: Request):
    audit = getattr(request.app.state, "audit", None)
    if audit is None or not callable(getattr(audit, "record_action_transition", None)):
        raise HTTPException(status_code=503, detail="audit service unavailable")
    return audit


def _verified_action_principal(request: Request, *, required_scope: str) -> Principal:
    authorization = request.headers.get("authorization", "")
    scheme, separator, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not separator or not token.strip():
        raise HTTPException(status_code=404, detail="action unavailable")
    try:
        principal = principal_from_request(request)
    except Exception:
        raise HTTPException(status_code=404, detail="action unavailable") from None
    if (
        not principal.subject
        or principal.subject != principal.subject.strip()
        or required_scope not in principal.scopes
    ):
        raise HTTPException(status_code=404, detail="action unavailable")
    return principal


def _get_action(service, action_id: str, principal: Principal) -> ActionRecord:
    try:
        return service.get(action_id, principal=principal)
    except (ActionAccessError, MissingSubjectError):
        raise HTTPException(status_code=404, detail="action unavailable") from None
    except Exception:
        raise HTTPException(status_code=500, detail="action request failed") from None


def _raise_action_command_error(error: Exception) -> None:
    if isinstance(error, (ActionAccessError, MissingSubjectError)):
        raise HTTPException(status_code=404, detail="action unavailable") from None
    if isinstance(error, (StaleActionVersionError, InvalidActionTransitionError)):
        raise HTTPException(status_code=409, detail="action conflict") from None
    raise HTTPException(status_code=500, detail="action request failed") from None


def _project_action_transitions(
    service,
    audit,
    *,
    run_id: str,
    action_id: str,
) -> None:
    for transition in service.store.list_unprojected_transitions(action_id):
        try:
            audit.record_action_transition(
                transition_id=transition.transition_id,
                run_id=run_id,
                action_id=transition.action_id,
                action_type=transition.action_type,
                from_status=transition.from_status,
                to_status=transition.to_status,
                principal_subject=transition.principal_subject,
                principal_tenant=transition.principal_tenant,
                version=transition.version,
            )
            service.store.mark_transition_projected(transition.transition_id)
        except Exception:
            raise HTTPException(status_code=500, detail="action audit failed") from None


@app.get("/actions/{action_id}")
async def get_action(action_id: str, request: Request):
    service = _action_service(request)
    principal = _verified_action_principal(request, required_scope="action:read")
    return _public_action(_get_action(service, action_id, principal))


@app.post("/actions/{action_id}/confirm")
async def confirm_action(
    action_id: str,
    body: ActionCommandRequest,
    request: Request,
    response: Response,
):
    service = _action_service(request)
    principal = _verified_action_principal(request, required_scope="action:confirm")
    audit = _action_audit(request)
    _get_action(service, action_id, principal)
    run_id = f"action_run_{uuid4().hex}"
    try:
        result = await service.confirm(
            action_id,
            principal=principal,
            expected_version=body.expected_version,
        )
    except Exception as error:
        _raise_action_command_error(error)
    _project_action_transitions(
        service,
        audit,
        run_id=run_id,
        action_id=action_id,
    )
    response.headers["X-Run-ID"] = run_id
    return {
        "outcome": result.outcome,
        "action": _public_action(result.action),
    }


@app.post("/actions/{action_id}/cancel")
async def cancel_action(
    action_id: str,
    body: ActionCommandRequest,
    request: Request,
    response: Response,
):
    service = _action_service(request)
    principal = _verified_action_principal(request, required_scope="action:cancel")
    audit = _action_audit(request)
    _get_action(service, action_id, principal)
    run_id = f"action_run_{uuid4().hex}"
    try:
        action = service.cancel(
            action_id,
            principal=principal,
            expected_version=body.expected_version,
        )
    except Exception as error:
        _raise_action_command_error(error)
    _project_action_transitions(
        service,
        audit,
        run_id=run_id,
        action_id=action_id,
    )
    response.headers["X-Run-ID"] = run_id
    return _public_action(action)


@app.post("/actions/{action_id}/reconcile")
async def reconcile_action(
    action_id: str,
    body: ActionCommandRequest,
    request: Request,
    response: Response,
):
    service = _action_service(request)
    principal = _verified_action_principal(request, required_scope="action:reconcile")
    audit = _action_audit(request)
    _get_action(service, action_id, principal)
    run_id = f"action_run_{uuid4().hex}"
    try:
        result = await service.reconcile(
            action_id,
            principal=principal,
            expected_version=body.expected_version,
        )
    except Exception as error:
        _raise_action_command_error(error)
    _project_action_transitions(
        service,
        audit,
        run_id=run_id,
        action_id=action_id,
    )
    response.headers["X-Run-ID"] = run_id
    return {
        "outcome": result.outcome,
        "action": _public_action(result.action),
    }


_TRACE_TITLES = {
    "agent": "Agent 执行",
    "tool": "工具调用",
}


def _frontend_trace_event(event: RuntimeEvent) -> RuntimeEvent:
    step = event.payload.get("step")
    if not isinstance(step, dict) or not isinstance(step.get("id"), str):
        raise ValueError("trace event requires a step id")
    step_id = step["id"]
    return RuntimeEvent(
        "trace",
        {
            "step": {
                "id": step_id,
                "title": step.get("title") or _TRACE_TITLES.get(step_id, step_id),
                "summary": step.get("summary", ""),
                "input": step.get("input"),
                "output": step.get("output"),
            }
        },
    )


def _visualization_id(visualization: Any) -> str:
    if hasattr(visualization, "model_dump"):
        visualization = visualization.model_dump(mode="json")
    if not isinstance(visualization, dict):
        raise ValueError("visualization event requires a visualization")
    source_refs = visualization.get("source_refs")
    if isinstance(source_refs, list) and source_refs:
        return ",".join(str(item) for item in source_refs)
    return str(visualization.get("title") or "visualization")


def _answer_card_artifacts(
    answer_card: AnswerCard,
    *,
    emitted_evidence: set[str],
    emitted_visualizations: set[str],
):
    for reference in answer_card.evidence:
        if reference.id in emitted_evidence:
            continue
        emitted_evidence.add(reference.id)
        yield RuntimeEvent(
            "evidence",
            {"evidence": reference.model_dump(mode="json")},
        )
    for visualization in answer_card.visualizations:
        visualization_id = _visualization_id(visualization)
        if visualization_id in emitted_visualizations:
            continue
        emitted_visualizations.add(visualization_id)
        yield RuntimeEvent(
            "visualization",
            {"visualization": visualization.model_dump(mode="json")},
        )


def _record_completed_audit(
    request: Request,
    *,
    run_id: str,
    thread_id: str,
    started: float,
    final_state: dict[str, Any],
    principal: Principal,
    answer_card: AnswerCard,
) -> None:
    evidence = final_state.get("evidence")
    evidence = evidence if isinstance(evidence, dict) else {}
    capabilities_used = final_state.get("capabilities_used")
    capabilities_used = capabilities_used if isinstance(capabilities_used, list) else []
    is_cube_run = "cube_query" in capabilities_used
    query_bundle = final_state.get("cube_queries")
    if not isinstance(query_bundle, list):
        cube_query = final_state.get("cube_query")
        query_bundle = [cube_query] if is_cube_run and isinstance(cube_query, dict) else []
    result_bundle = final_state.get("cube_results")
    if result_bundle is None and is_cube_run:
        result_bundle = evidence.get("data")
    pack = final_state.get("evidence_pack")
    pack_row_count = getattr(pack, "row_count", None)
    if isinstance(pack, dict):
        pack_row_count = pack.get("row_count")
    action_proposal = final_state.get("action_proposal")
    action_ids = (
        [str(action_proposal["action_id"])]
        if isinstance(action_proposal, dict) and action_proposal.get("action_id")
        else []
    )
    request.app.state.audit.record(
        run_id=run_id,
        thread_id=thread_id,
        query=final_state.get("cube_query", {}) if is_cube_run else {},
        queries=query_bundle,
        result=result_bundle,
        evidence_refs=[
            item.get("name", "") for item in query_bundle if isinstance(item, dict)
        ],
        capabilities_used=capabilities_used,
        skill=final_state.get("selected_skill"),
        model_version=request.app.state.cube_capability.model_version,
        latency_ms=round((time.perf_counter() - started) * 1000),
        result_row_count=evidence.get("row_count", pack_row_count),
        principal_subject=principal.subject,
        principal_tenant=principal.tenant,
        ontology_evidence_refs=[
            item.canonical_id
            for item in answer_card.evidence
            if item.kind not in {"cube_query", "cube_row"}
        ],
        claim_ids=[item.id for item in answer_card.claims],
        action_ids=action_ids,
        semantic_audit=final_state.get("semantic_audit"),
        error_code=None,
    )


def _record_failed_audit(
    request: Request,
    *,
    run_id: str,
    thread_id: str,
    started: float,
    error_code: str,
    principal: Principal | None = None,
) -> None:
    try:
        request.app.state.audit.record(
            run_id=run_id,
            thread_id=thread_id,
            query={},
            skill=None,
            model_version=request.app.state.cube_capability.model_version,
            latency_ms=round((time.perf_counter() - started) * 1000),
            result_row_count=None,
            principal_subject=principal.subject if principal else None,
            principal_tenant=principal.tenant if principal else None,
            error_code=error_code,
        )
    except Exception:
        pass


@app.post("/threads/{thread_id}/messages")
async def send_message(thread_id: str, body: MessageRequest, request: Request):
    runtime = request.app.state.runtime

    async def event_stream() -> AsyncIterator[str]:
        run_id = f"run_{uuid4().hex}"
        started = time.perf_counter()
        emitted_evidence: set[str] = set()
        emitted_visualizations: set[str] = set()
        emitted_trace: set[str] = set()
        streamed_text = False
        principal: Principal | None = None
        try:
            principal = principal_from_request(request)
            principal_data = {
                "role": principal.role,
                "region": principal.region,
                "subject": principal.subject,
                "tenant": principal.tenant,
                "scopes": sorted(principal.scopes),
            }
            async for event in runtime.run_turn(
                body.question,
                thread_id,
                principal_data,
            ):
                if event.kind == "text_delta":
                    streamed_text = True
                    yield event_to_sse(event, run_id=run_id, thread_id=thread_id)
                    continue
                if event.kind == "status":
                    yield event_to_sse(event, run_id=run_id, thread_id=thread_id)
                    continue
                if event.kind == "trace":
                    trace_event = _frontend_trace_event(event)
                    emitted_trace.add(trace_event.payload["step"]["id"])
                    yield event_to_sse(trace_event, run_id=run_id, thread_id=thread_id)
                    continue
                if event.kind == "evidence":
                    # The runtime's early EvidencePack does not yet carry the
                    # Cube queries needed for replayable source references.
                    # The completed state follows immediately with that data.
                    continue
                if event.kind == "visualization":
                    visualization = event.payload.get("visualization")
                    visualization_id = _visualization_id(visualization)
                    if visualization_id not in emitted_visualizations:
                        emitted_visualizations.add(visualization_id)
                        yield event_to_sse(event, run_id=run_id, thread_id=thread_id)
                    continue
                if event.kind == "failed":
                    _record_failed_audit(
                        request,
                        run_id=run_id,
                        thread_id=thread_id,
                        started=started,
                        error_code=str(event.payload.get("code") or "AGENT_ERROR"),
                        principal=principal,
                    )
                    yield event_to_sse(event, run_id=run_id, thread_id=thread_id)
                    return
                if event.kind == "completed":
                    final_state = event.payload
                    raw_action_proposal = final_state.get("action_proposal")
                    action_service = (
                        _action_service(request)
                        if raw_action_proposal is not None
                        else None
                    )
                    action_proposal = _stored_public_action_proposal(
                        action_service,
                        raw_action_proposal,
                        principal,
                    )
                    if action_proposal is not None:
                        action_id = action_proposal["action_id"]
                        _project_action_transitions(
                            action_service,
                            _action_audit(request),
                            run_id=run_id,
                            action_id=action_id,
                        )
                    answer_card = AnswerCard.from_state(
                        final_state,
                        source_namespace=run_id,
                    )
                    for step in answer_card.trace:
                        if step.id in emitted_trace:
                            continue
                        emitted_trace.add(step.id)
                        yield event_to_sse(
                            RuntimeEvent("trace", {"step": step.model_dump(mode="json")}),
                            run_id=run_id,
                            thread_id=thread_id,
                        )
                    for artifact in _answer_card_artifacts(
                        answer_card,
                        emitted_evidence=emitted_evidence,
                        emitted_visualizations=emitted_visualizations,
                    ):
                        yield event_to_sse(artifact, run_id=run_id, thread_id=thread_id)
                    if answer_card.text and not streamed_text:
                        yield event_to_sse(
                            RuntimeEvent("text_delta", {"text": answer_card.text}),
                            run_id=run_id,
                            thread_id=thread_id,
                        )
                    _record_completed_audit(
                        request,
                        run_id=run_id,
                        thread_id=thread_id,
                        started=started,
                        final_state=final_state,
                        principal=principal,
                        answer_card=answer_card,
                    )
                    yield event_to_sse(
                        RuntimeEvent(
                            "completed",
                            {
                                "answer": final_state.get("answer", ""),
                                "evidence": final_state.get("evidence", {}),
                                "semantic_context": final_state.get("semantic_context", {}),
                                "needs_clarification": bool(
                                    final_state.get("needs_clarification")
                                ),
                                "answer_card": answer_card.model_dump(mode="json"),
                                **(
                                    {"semantic_audit": final_state["semantic_audit"]}
                                    if final_state.get("semantic_audit") is not None
                                    else {}
                                ),
                                **(
                                    {"action_proposal": action_proposal}
                                    if action_proposal is not None
                                    else {}
                                ),
                            },
                        ),
                        run_id=run_id,
                        thread_id=thread_id,
                    )
                    return
            raise RuntimeError("runtime stream ended without a terminal event")
        except Exception:  # the stream must always close with a safe error
            _record_failed_audit(
                request,
                run_id=run_id,
                thread_id=thread_id,
                started=started,
                error_code="AGENT_ERROR",
                principal=principal,
            )
            yield event_to_sse(
                RuntimeEvent(
                    "failed",
                    {"code": "AGENT_ERROR", "message": "请求处理失败，请稍后重试。"},
                ),
                run_id=run_id,
                thread_id=thread_id,
            )

    return StreamingResponse(event_stream(), media_type="text/event-stream")
