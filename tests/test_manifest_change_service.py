from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace

import httpx
import pytest

import app.api as api_module
from app.api import app
from app.auth import Principal
from app.cube.catalog import SemanticCatalog
from app.ontology.change_service import (
    InvalidChangeTransitionError,
    SelfApprovalError,
    StaleChangeVersionError,
)
from app.ontology.manifest import (
    SemanticManifest,
    compile_ontology_context,
    load_bundled_semantic_manifest,
    semantic_manifest_document,
)
from app.ontology.manifest_change import (
    CreateManifestChange,
    ManifestChangeRequest,
    ManifestChangeService,
)


AUTHOR = Principal(
    role="admin",
    region=None,
    subject="manifest-author",
    tenant="tenant-a",
    scopes=frozenset({"ontology:edit", "ontology:read"}),
)
REVIEWER = Principal(
    role="admin",
    region=None,
    subject="manifest-reviewer",
    tenant="tenant-a",
    scopes=frozenset({"ontology:approve", "ontology:read"}),
)
SELF_REVIEWER = Principal(
    role="admin",
    region=None,
    subject="manifest-author",
    tenant="tenant-a",
    scopes=frozenset({"ontology:approve"}),
)


def draft_manifest(mutator=None) -> SemanticManifest:
    payload = semantic_manifest_document(load_bundled_semantic_manifest())
    payload.update(
        {
            "version": 2,
            "status": "draft",
            "name": "销售分析与活动治理语义清单 v2",
        }
    )
    if mutator is not None:
        mutator(payload)
    canonical = json.dumps(
        {key: value for key, value in payload.items() if key != "content_hash"},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    payload["content_hash"] = hashlib.sha256(canonical.encode()).hexdigest()
    return SemanticManifest.model_validate(payload)


class InMemoryManifestChangeGateway:
    def __init__(self):
        self.published = load_bundled_semantic_manifest()
        self.requests: dict[str, ManifestChangeRequest] = {}
        self.version_visible_during_publish = None
        self.publish_calls = 0

    async def get_published_manifest(self):
        return self.published

    async def create_manifest_change(self, request, *, principal):
        if request.base_version != self.published.version:
            raise StaleChangeVersionError("manifest version is stale")
        self.requests[request.change_id] = request
        return request

    async def get_manifest_change(self, change_id, *, principal):
        request = self.requests.get(change_id)
        if request is None or request.tenant_id != principal.tenant:
            raise LookupError("manifest change was not found")
        return request

    async def update_manifest_change(self, request, *, expected_version, principal):
        current = await self.get_manifest_change(request.change_id, principal=principal)
        if current.version != expected_version:
            raise StaleChangeVersionError("manifest change version is stale")
        self.requests[request.change_id] = request
        return request

    async def publish_manifest_change(
        self,
        request,
        published_manifest,
        *,
        expected_request_version,
        expected_manifest_version,
        principal,
    ):
        self.publish_calls += 1
        current = await self.get_manifest_change(request.change_id, principal=principal)
        if current.version != expected_request_version:
            raise StaleChangeVersionError("manifest change version is stale")
        if self.published.version != expected_manifest_version:
            raise StaleChangeVersionError("manifest version is stale")
        self.version_visible_during_publish = self.published.version
        self.published = published_manifest
        self.requests[request.change_id] = request
        return request


def current_cube_catalog() -> SemanticCatalog:
    return SemanticCatalog.from_meta(
        {
            "version": "cube-v1",
            "cubes": [
                {
                    "name": "sales",
                    "type": "view",
                    "meta": {
                        "ai_context": {
                            "default_measure": "sales.net_revenue",
                            "default_time_dimension": "sales.order_date",
                            "required_time_range": True,
                            "allowed_granularities": [
                                "day",
                                "week",
                                "month",
                                "quarter",
                                "year",
                            ],
                            "preferred_dimensions": [
                                "sales.region",
                                "sales.channel",
                                "sales.product_category",
                            ],
                            "forbidden_dimensions": ["sales.product_name"],
                            "supported_intents": [
                                "metric_lookup",
                                "trend",
                                "breakdown",
                                "period_comparison",
                                "root_cause",
                            ],
                        }
                    },
                    "measures": [
                        {
                            "name": "sales.net_revenue",
                            "type": "number",
                            "meta": {
                                "ai_context": {
                                    "constraints": {
                                        "aggregation": "sum",
                                        "currency": "CNY",
                                        "required_filter": "order_status = completed",
                                        "timezone": "Asia/Shanghai",
                                    }
                                }
                            },
                        },
                        {
                            "name": "sales.order_count",
                            "type": "number",
                            "meta": {
                                "ai_context": {
                                    "constraints": {
                                        "aggregation": "count_distinct",
                                        "required_filter": "order_status = completed",
                                    }
                                }
                            },
                        },
                        {
                            "name": "sales.average_order_value",
                            "type": "number",
                            "meta": {"ai_context": {}},
                        },
                    ],
                    "dimensions": [
                        {"name": "sales.order_date", "type": "time"},
                        {"name": "sales.region", "type": "string"},
                        {"name": "sales.channel", "type": "string"},
                        {"name": "sales.product_category", "type": "string"},
                        {"name": "sales.product_name", "type": "string"},
                    ],
                }
            ],
        }
    )


def manifest_service(
    gateway: InMemoryManifestChangeGateway,
    catalog: SemanticCatalog | None = None,
) -> ManifestChangeService:
    async def catalog_provider() -> SemanticCatalog:
        return catalog or current_cube_catalog()

    return ManifestChangeService(gateway, catalog_provider=catalog_provider)


@pytest.mark.asyncio
async def test_manifest_change_records_identity_reason_base_and_draft_hash_then_submits():
    gateway = InMemoryManifestChangeGateway()
    service = manifest_service(gateway)
    document = draft_manifest()

    created = await service.create_draft(
        CreateManifestChange(
            reason="增加下一版业务语义",
            base_version=1,
            document=document,
        ),
        principal=AUTHOR,
    )
    pending = await service.submit(created.change_id, expected_version=1, principal=AUTHOR)

    assert created.status == "draft"
    assert created.tenant_id == "tenant-a"
    assert created.created_by_subject == "manifest-author"
    assert created.reason == "增加下一版业务语义"
    assert created.base_version == 1
    assert created.content_hash == document.content_hash
    assert pending.status == "pending_review"
    assert pending.version == 2
    assert pending.submitted_at is not None
    assert gateway.published.version == 1


@pytest.mark.asyncio
async def test_manifest_approval_forbids_self_review_and_atomically_publishes_next_version():
    gateway = InMemoryManifestChangeGateway()
    service = manifest_service(gateway)
    created = await service.create_draft(
        CreateManifestChange(
            reason="发布下一版",
            base_version=1,
            document=draft_manifest(),
        ),
        principal=AUTHOR,
    )
    pending = await service.submit(created.change_id, expected_version=1, principal=AUTHOR)

    with pytest.raises(SelfApprovalError):
        await service.approve(
            created.change_id,
            expected_request_version=2,
            expected_manifest_version=1,
            principal=SELF_REVIEWER,
        )

    approved = await service.approve(
        created.change_id,
        expected_request_version=pending.version,
        expected_manifest_version=1,
        principal=REVIEWER,
    )

    assert gateway.version_visible_during_publish == 1
    assert gateway.published.version == 2
    assert gateway.published.status == "published"
    assert gateway.published.content_hash != pending.content_hash
    assert approved.status == "published"
    assert approved.reviewed_by_subject == "manifest-reviewer"
    assert approved.version == 3


@pytest.mark.asyncio
async def test_manifest_approval_rejects_stale_request_and_published_versions():
    gateway = InMemoryManifestChangeGateway()
    service = manifest_service(gateway)
    created = await service.create_draft(
        CreateManifestChange(reason="发布下一版", base_version=1, document=draft_manifest()),
        principal=AUTHOR,
    )
    await service.submit(created.change_id, expected_version=1, principal=AUTHOR)

    with pytest.raises(StaleChangeVersionError):
        await service.approve(
            created.change_id,
            expected_request_version=1,
            expected_manifest_version=1,
            principal=REVIEWER,
        )
    with pytest.raises(StaleChangeVersionError):
        await service.approve(
            created.change_id,
            expected_request_version=2,
            expected_manifest_version=2,
            principal=REVIEWER,
        )


@pytest.mark.asyncio
async def test_manifest_rejection_is_terminal_and_does_not_change_published_manifest():
    gateway = InMemoryManifestChangeGateway()
    service = manifest_service(gateway)
    created = await service.create_draft(
        CreateManifestChange(reason="候选版本", base_version=1, document=draft_manifest()),
        principal=AUTHOR,
    )
    await service.submit(created.change_id, expected_version=1, principal=AUTHOR)

    rejected = await service.reject(
        created.change_id,
        expected_version=2,
        reason="定义仍需业务确认",
        principal=REVIEWER,
    )

    assert rejected.status == "rejected"
    assert rejected.review_reason == "定义仍需业务确认"
    assert rejected.reviewed_by_subject == "manifest-reviewer"
    assert gateway.published.version == 1
    with pytest.raises(InvalidChangeTransitionError):
        await service.submit(created.change_id, expected_version=3, principal=AUTHOR)


def test_manifest_change_requires_a_draft_for_the_same_next_manifest_version():
    published = load_bundled_semantic_manifest()

    with pytest.raises(ValueError, match="draft"):
        CreateManifestChange(reason="bad", base_version=1, document=published)


@pytest.mark.asyncio
async def test_manifest_approval_validates_current_cube_contract_before_publication_write():
    gateway = InMemoryManifestChangeGateway()
    service = manifest_service(gateway)
    invalid = draft_manifest(
        lambda payload: payload["cube_semantics"]["measures"][2].update(
            {"cube_member_id": "sales.missing_measure"}
        )
    )
    created = await service.create_draft(
        CreateManifestChange(reason="bad Cube member", base_version=1, document=invalid),
        principal=AUTHOR,
    )
    await service.submit(created.change_id, expected_version=1, principal=AUTHOR)

    with pytest.raises(ValueError, match="unknown Cube measure: sales.missing_measure"):
        await service.approve(
            created.change_id,
            expected_request_version=2,
            expected_manifest_version=1,
            principal=REVIEWER,
        )

    assert gateway.publish_calls == 0
    assert gateway.published.version == 1


def api_principal(request):
    return Principal(
        role="admin",
        region=None,
        subject=request.headers.get("x-subject"),
        tenant=request.headers.get("x-tenant"),
        scopes=frozenset(
            item for item in request.headers.get("x-scopes", "").split(",") if item
        ),
    )


def headers(subject, scopes):
    return {
        "x-subject": subject,
        "x-tenant": "tenant-a",
        "x-scopes": ",".join(scopes),
    }


@pytest.mark.asyncio
async def test_manifest_governance_http_flow_refreshes_runtime_only_after_publish(monkeypatch):
    gateway = InMemoryManifestChangeGateway()
    service = manifest_service(gateway)
    old_context = compile_ontology_context(gateway.published)
    runtime = SimpleNamespace(ontology_context=old_context.model_dump(mode="json"))
    monkeypatch.setattr(app.state, "manifest_change_service", service, raising=False)
    monkeypatch.setattr(
        app.state,
        "ontology_action_services",
        SimpleNamespace(lifecycle=SimpleNamespace(gateway=gateway)),
        raising=False,
    )
    monkeypatch.setattr(app.state, "semantic_manifest", gateway.published, raising=False)
    monkeypatch.setattr(app.state, "ontology_context", old_context, raising=False)
    monkeypatch.setattr(app.state, "runtime", runtime, raising=False)
    monkeypatch.setattr(api_module, "principal_from_request", api_principal)
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        created = await client.post(
            "/ontology/manifest/change-requests",
            headers=headers("manifest-author", ["ontology:edit"]),
            json={
                "reason": "增加下一版业务语义",
                "base_version": 1,
                "document": semantic_manifest_document(draft_manifest()),
            },
        )
        assert created.status_code == 201, created.text
        change_id = created.json()["change_id"]

        fetched = await client.get(
            f"/ontology/manifest/change-requests/{change_id}",
            headers=headers("manifest-author", ["ontology:read"]),
        )
        submitted = await client.post(
            f"/ontology/manifest/change-requests/{change_id}/submit",
            headers=headers("manifest-author", ["ontology:edit"]),
            json={"expected_version": 1},
        )

        assert fetched.status_code == 200, fetched.text
        assert submitted.status_code == 200, submitted.text
        assert app.state.semantic_manifest.version == 1
        assert app.state.runtime.ontology_context["identity"]["version"] == 1

        approved = await client.post(
            f"/ontology/manifest/change-requests/{change_id}/approve",
            headers=headers("manifest-reviewer", ["ontology:approve"]),
            json={
                "expected_request_version": 2,
                "expected_manifest_version": 1,
            },
        )

    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "published"
    assert app.state.semantic_manifest.version == 2
    assert app.state.ontology_context.identity.version == 2
    assert app.state.runtime.ontology_context["identity"]["version"] == 2


@pytest.mark.asyncio
async def test_manifest_reject_http_keeps_the_previous_published_context(monkeypatch):
    gateway = InMemoryManifestChangeGateway()
    service = manifest_service(gateway)
    old_context = compile_ontology_context(gateway.published)
    runtime = SimpleNamespace(ontology_context=old_context.model_dump(mode="json"))
    monkeypatch.setattr(app.state, "manifest_change_service", service, raising=False)
    monkeypatch.setattr(
        app.state,
        "ontology_action_services",
        SimpleNamespace(lifecycle=SimpleNamespace(gateway=gateway)),
        raising=False,
    )
    monkeypatch.setattr(app.state, "semantic_manifest", gateway.published, raising=False)
    monkeypatch.setattr(app.state, "ontology_context", old_context, raising=False)
    monkeypatch.setattr(app.state, "runtime", runtime, raising=False)
    monkeypatch.setattr(api_module, "principal_from_request", api_principal)
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        created = await client.post(
            "/ontology/manifest/change-requests",
            headers=headers("manifest-author", ["ontology:edit"]),
            json={
                "reason": "候选版本",
                "base_version": 1,
                "document": semantic_manifest_document(draft_manifest()),
            },
        )
        change_id = created.json()["change_id"]
        await client.post(
            f"/ontology/manifest/change-requests/{change_id}/submit",
            headers=headers("manifest-author", ["ontology:edit"]),
            json={"expected_version": 1},
        )
        rejected = await client.post(
            f"/ontology/manifest/change-requests/{change_id}/reject",
            headers=headers("manifest-reviewer", ["ontology:approve"]),
            json={"expected_version": 2, "reason": "仍需确认"},
        )

    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "rejected"
    assert app.state.semantic_manifest.version == 1
    assert app.state.runtime.ontology_context["identity"]["version"] == 1
