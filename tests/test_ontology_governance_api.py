from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone

import httpx
import jwt
import pytest

import app.api as api_module
import app.auth as auth_module
from app.api import app
from app.config import Settings
from app.ontology.change_contracts import OntologyChangeRequest, OntologySource
from app.ontology.change_service import OntologyChangeService, StaleChangeVersionError
from app.ontology.contracts import CampaignObject, DimensionBinding, RegionObject


_PUBLIC_CHANGE_FIELDS = {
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


def published_region() -> OntologySource:
    return OntologySource(
        kind="object",
        target_id="region:cn-south",
        version=1,
        payload=RegionObject(
            object_type="region",
            object_id="region:cn-south",
            name="华南",
            valid_from=date(2020, 1, 1),
            valid_to=None,
        ).model_dump(),
    )


def published_binding() -> OntologySource:
    return OntologySource(
        kind="binding",
        target_id="binding:cn-south",
        version=1,
        payload=DimensionBinding(
            binding_id="binding:cn-south",
            object_id="region:cn-south",
            object_type="region",
            cube_member_id="sales.region",
            cube_filter_value="华南",
            valid_from=date(2020, 1, 1),
            valid_to=None,
        ).model_dump(),
    )


def region_change_body(*, target_id: str = "region:cn-south", name: str = "华南大区"):
    return {
        "target_kind": "object",
        "target_id": target_id,
        "base_version": 1,
        "proposed_payload": {
            "object_type": "region",
            "object_id": target_id,
            "name": name,
            "valid_from": "2020-01-01",
            "valid_to": None,
        },
        "reason": "统一业务区域名称",
        "source_run_id": "run-7",
        "source_evidence_id": "run-7:ontology:object:region%3Acn-south",
    }


def binding_change_body():
    return {
        "target_kind": "binding",
        "target_id": "binding:cn-south",
        "base_version": 1,
        "proposed_payload": {
            "binding_id": "binding:cn-south",
            "object_id": "region:cn-south",
            "object_type": "region",
            "cube_member_id": "sales.region",
            "cube_filter_value": "华南",
            "valid_from": "2020-01-01",
            "valid_to": None,
        },
        "reason": "重新确认区域映射",
    }


def governance_source_fixtures() -> list[OntologySource]:
    return [
        OntologySource(
            kind="object",
            target_id="region:cn-south",
            version=4,
            payload={
                "object_type": "region",
                "object_id": "region:cn-south",
                "name": "华南",
                "valid_from": date(2020, 1, 1),
                "valid_to": None,
            },
        ),
        OntologySource(
            kind="object",
            target_id="campaign:summer-2026",
            version=3,
            payload={
                "object_type": "campaign",
                "object_id": "campaign:summer-2026",
                "name": "夏季活动",
                "valid_from": date(2026, 6, 1),
                "valid_to": date(2026, 8, 31),
            },
        ),
        OntologySource(
            kind="link",
            target_id="link:summer-south",
            version=5,
            payload={
                "link_id": "link:summer-south",
                "link_type": "campaign_active_in_region",
                "source_object_id": "campaign:summer-2026",
                "target_object_id": "region:cn-south",
                "valid_from": date(2026, 6, 1),
                "valid_to": date(2026, 8, 31),
            },
        ),
        OntologySource(
            kind="event",
            target_id="event:summer-ended",
            version=6,
            payload={
                "event_type": "campaign_ended_early",
                "event_id": "event:summer-ended",
                "campaign_id": "campaign:summer-2026",
                "occurred_at": datetime(2026, 7, 20, 9, 0, tzinfo=timezone.utc),
                "planned_end_on": date(2026, 8, 31),
                "actual_end_on": date(2026, 7, 20),
                "valid_from": date(2026, 6, 1),
                "valid_to": date(2026, 8, 31),
            },
        ),
        OntologySource(
            kind="binding",
            target_id="binding:cn-south",
            version=7,
            payload={
                "binding_id": "binding:cn-south",
                "object_id": "region:cn-south",
                "object_type": "region",
                "cube_member_id": "sales.region",
                "cube_filter_value": "华南",
                "valid_from": date(2020, 1, 1),
                "valid_to": None,
            },
        ),
        OntologySource(
            kind="metric_reference",
            target_id="metric:net-revenue",
            version=8,
            payload={
                "metric_id": "metric:net-revenue",
                "cube_member_id": "sales.net_revenue",
                "display_name": "净销售额",
                "owner": "财务",
                "certification_status": "certified",
                "valid_from": date(2020, 1, 1),
                "valid_to": None,
            },
        ),
    ]


class InMemoryGovernanceGateway:
    def __init__(self):
        self.source = published_region()
        self.additional_sources: list[OntologySource] = []
        self.requests: dict[str, OntologyChangeRequest] = {}
        self.corrupt_create_result = False

    def sources(self) -> list[OntologySource]:
        return [self.source, *self.additional_sources]

    async def list_sources(self, target_kind=None, *, principal):
        if principal.tenant != "tenant-a":
            return []
        return [
            source
            for source in self.sources()
            if target_kind is None or target_kind == source.kind
        ]

    async def get_source(self, target_kind, target_id, *, principal):
        if target_id == "region:backend-error":
            raise RuntimeError("postgresql://ontology_app:secret@database/internal")
        if principal.tenant != "tenant-a":
            raise LookupError("hidden ontology source")
        for source in self.sources():
            if (target_kind, target_id) == (source.kind, source.target_id):
                return source
        raise LookupError("hidden ontology source")

    async def create_change(self, request, *, principal):
        self.requests[request.change_id] = request
        if self.corrupt_create_result:
            return {"database_url": "postgresql://ontology_app:secret@database/internal"}
        return request

    async def get_change(self, change_id, *, principal):
        request = self.requests.get(change_id)
        if request is None or request.tenant_id != principal.tenant:
            raise LookupError("hidden ontology change")
        return request

    async def update_change(self, request, *, expected_version, principal):
        current = await self.get_change(request.change_id, principal=principal)
        if current.version != expected_version:
            raise StaleChangeVersionError("change version is stale")
        self.requests[request.change_id] = request
        return request

    async def publish_change(
        self,
        request,
        *,
        expected_request_version,
        expected_target_version,
        principal,
    ):
        current = await self.get_change(request.change_id, principal=principal)
        if current.version != expected_request_version:
            raise StaleChangeVersionError("change version is stale")
        if self.source.version != expected_target_version:
            raise StaleChangeVersionError("ontology source version is stale")
        self.source = self.source.model_copy(
            update={"payload": request.proposed_payload, "version": self.source.version + 1}
        )
        self.requests[request.change_id] = request
        return request


@pytest.fixture
def governance_api(monkeypatch):
    settings = Settings(
        _env_file=None,
        app_env="production",
        identity_jwt_secret="governance-identity-secret-32-bytes-long",
        identity_jwt_issuer="https://identity.governance.test",
        identity_jwt_audience="cube-data-agent-governance",
    )
    monkeypatch.setattr(auth_module, "get_settings", lambda: settings)
    gateway = InMemoryGovernanceGateway()

    async def member_exists(member_id: str) -> bool:
        return member_id in {"sales.region", "sales.product_category", "sales.net_revenue"}

    service = OntologyChangeService(gateway, member_exists=member_exists)
    monkeypatch.setattr(app.state, "ontology_change_service", service, raising=False)
    return settings, gateway, service


@pytest.fixture
def signed_token(governance_api):
    settings, _, _ = governance_api

    def create(
        *,
        subject: str = "author-1",
        tenant: str = "tenant-a",
        scopes: list[str] | None = None,
        signing_secret: str | None = None,
    ) -> str:
        now = datetime.now(timezone.utc)
        return jwt.encode(
            {
                "sub": subject,
                "tenant": tenant,
                "role": "admin",
                "scope": " ".join(scopes or []),
                "iss": settings.identity_jwt_issuer,
                "aud": settings.identity_jwt_audience,
                "iat": now,
                "exp": now + timedelta(minutes=5),
            },
            signing_secret or settings.identity_jwt_secret,
            algorithm="HS256",
        )

    return create


async def api_request(
    method: str,
    path: str,
    *,
    token: str | None = None,
    headers: dict[str, str] | None = None,
    body=None,
    raw_body: str | None = None,
    raise_app_exceptions: bool = True,
):
    request_headers = dict(headers or {})
    if token is not None:
        request_headers["authorization"] = f"Bearer {token}"
    if raw_body is not None:
        request_headers["content-type"] = "application/json"
    transport = httpx.ASGITransport(
        app=app,
        raise_app_exceptions=raise_app_exceptions,
    )
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        if raw_body is not None:
            return await client.request(method, path, headers=request_headers, content=raw_body)
        return await client.request(method, path, headers=request_headers, json=body)


async def create_draft(signed_token):
    response = await api_request(
        "POST",
        "/ontology/change-requests",
        token=signed_token(scopes=["ontology:edit"]),
        body=region_change_body(),
    )
    assert response.status_code == 201, response.text
    return response


@pytest.mark.asyncio
async def test_create_change_requires_signed_editor_and_returns_only_public_fields(signed_token):
    response = await create_draft(signed_token)

    payload = response.json()
    assert payload["status"] == "draft"
    assert payload["created_by_subject"] == "author-1"
    assert set(payload) == _PUBLIC_CHANGE_FIELDS
    assert "tenant_id" not in payload
    assert response.headers["x-run-id"].startswith("ontology_run_")


@pytest.mark.asyncio
async def test_governance_identity_and_scope_errors_are_conventional_and_safe(signed_token):
    missing = await api_request("GET", "/ontology/catalog")
    invalid = await api_request(
        "GET",
        "/ontology/catalog",
        token=signed_token(
            scopes=["ontology:read"],
            signing_secret="different-identity-secret-32-bytes-long",
        ),
    )
    forbidden = await api_request(
        "GET",
        "/ontology/catalog",
        token=signed_token(scopes=[]),
    )

    assert missing.status_code == 401
    assert invalid.status_code == 401
    assert forbidden.status_code == 403
    assert "different-identity-secret" not in invalid.text


@pytest.mark.asyncio
async def test_development_headers_work_only_when_allow_dev_admin_is_enabled(
    monkeypatch,
    governance_api,
):
    headers = {
        "x-role": "admin",
        "x-subject": "development-reviewer",
        "x-tenant": "tenant-a",
        "x-scopes": "ontology:read",
    }
    production = await api_request(
        "GET",
        "/ontology/catalog?kind=object",
        headers=headers,
    )
    development = Settings(_env_file=None, app_env="development")
    monkeypatch.setattr(auth_module, "get_settings", lambda: development)

    response = await api_request(
        "GET",
        "/ontology/catalog?kind=object",
        headers=headers,
    )

    assert production.status_code == 401
    assert response.status_code == 200, response.text


@pytest.mark.parametrize("source", governance_source_fixtures())
@pytest.mark.asyncio
async def test_all_five_change_payloads_accept_null_valid_to_through_api_validation(
    governance_api,
    signed_token,
    source,
):
    _, gateway, _ = governance_api
    gateway.source = source
    gateway.additional_sources = []
    body = {
        "target_kind": source.kind,
        "target_id": source.target_id,
        "base_version": source.version,
        "proposed_payload": source.model_dump(mode="json")["payload"] | {"valid_to": None},
        "reason": "验证开放结束日期可以往返",
    }

    response = await api_request(
        "POST",
        "/ontology/change-requests",
        token=signed_token(scopes=["ontology:edit"]),
        body=body,
    )

    assert response.status_code == 201, response.text
    assert response.json()["proposed_payload"]["valid_to"] is None


@pytest.mark.asyncio
async def test_catalog_and_source_reads_are_typed_and_source_detail_has_current_context(
    governance_api,
    signed_token,
):
    _, gateway, _ = governance_api
    fixtures = governance_source_fixtures()
    gateway.source = fixtures[0]
    gateway.additional_sources = fixtures[1:]
    token = signed_token(scopes=["ontology:read"])
    catalog = await api_request("GET", "/ontology/catalog?kind=object", token=token)
    source = await api_request(
        "GET",
        "/ontology/sources/object/region:cn-south",
        token=token,
    )
    hidden = await api_request(
        "GET",
        "/ontology/sources/object/region:missing",
        token=token,
    )

    assert catalog.status_code == 200
    assert catalog.json()[0] == {
        "kind": "object",
        "target_id": "region:cn-south",
        "version": 4,
        "payload": {
            "object_type": "region",
            "object_id": "region:cn-south",
            "name": "华南",
            "valid_from": "2020-01-01",
            "valid_to": None,
        },
    }
    detail = source.json()
    assert {key for key in detail} == {"kind", "target_id", "version", "payload", "context"}
    assert detail["version"] == 4
    assert {item["target_id"] for item in detail["context"]["objects"]} == {
        "region:cn-south",
        "campaign:summer-2026",
    }
    assert [item["target_id"] for item in detail["context"]["links"]] == [
        "link:summer-south"
    ]
    assert [item["target_id"] for item in detail["context"]["events"]] == [
        "event:summer-ended"
    ]
    assert [item["target_id"] for item in detail["context"]["bindings"]] == [
        "binding:cn-south"
    ]
    assert hidden.status_code == 404


@pytest.mark.parametrize(
    ("kind", "target_id", "version"),
    [
        ("object", "region:cn-south", 4),
        ("link", "link:summer-south", 5),
        ("event", "event:summer-ended", 6),
        ("binding", "binding:cn-south", 7),
        ("metric_reference", "metric:net-revenue", 8),
    ],
)
@pytest.mark.asyncio
async def test_source_detail_preserves_real_version_above_one_for_all_five_kinds(
    governance_api,
    signed_token,
    kind,
    target_id,
    version,
):
    _, gateway, _ = governance_api
    fixtures = governance_source_fixtures()
    gateway.source = fixtures[0]
    gateway.additional_sources = fixtures[1:]

    response = await api_request(
        "GET",
        f"/ontology/sources/{kind}/{target_id}",
        token=signed_token(scopes=["ontology:read"]),
    )

    assert response.status_code == 200, response.text
    assert response.json()["version"] == version
    assert set(response.json()["context"]) == {"objects", "links", "events", "bindings"}


@pytest.mark.asyncio
async def test_source_route_resolves_encoded_slash_in_target_id(governance_api, signed_token):
    _, gateway, _ = governance_api
    gateway.source = OntologySource(
        kind="object",
        target_id="campaign:summer/2026",
        version=1,
        payload=CampaignObject(
            object_type="campaign",
            object_id="campaign:summer/2026",
            name="2026 夏季活动",
            valid_from=date(2026, 6, 1),
            valid_to=date(2026, 8, 31),
        ).model_dump(),
    )

    response = await api_request(
        "GET",
        "/ontology/sources/object/campaign%3Asummer%2F2026",
        token=signed_token(scopes=["ontology:read"]),
    )

    assert response.status_code == 200
    assert response.json()["target_id"] == "campaign:summer/2026"


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/ontology/catalog"),
        ("GET", "/ontology/sources/object/region:cn-south"),
        ("GET", "/ontology/change-requests/change-1"),
        ("POST", "/ontology/change-requests"),
        ("POST", "/ontology/change-requests/change-1/submit"),
        ("POST", "/ontology/change-requests/change-1/approve"),
        ("POST", "/ontology/change-requests/change-1/reject"),
    ],
)
@pytest.mark.asyncio
async def test_authentication_precedes_body_parsing_and_service_lookup(
    monkeypatch,
    governance_api,
    method,
    path,
):
    monkeypatch.delattr(app.state, "ontology_change_service", raising=False)

    response = await api_request(method, path, raw_body="{")

    assert response.status_code == 401
    if method == "POST":
        assert response.headers["x-run-id"].startswith("ontology_run_")


@pytest.mark.parametrize(
    "path",
    [
        "/ontology/change-requests",
        "/ontology/change-requests/change-1/submit",
        "/ontology/change-requests/change-1/approve",
        "/ontology/change-requests/change-1/reject",
    ],
)
@pytest.mark.asyncio
async def test_scope_check_precedes_write_body_parsing(path, signed_token):
    response = await api_request(
        "POST",
        path,
        token=signed_token(scopes=[]),
        raw_body="{",
    )

    assert response.status_code == 403
    assert response.headers["x-run-id"].startswith("ontology_run_")


@pytest.mark.asyncio
async def test_submit_and_approve_require_distinct_signed_reviewer_and_matching_versions(
    signed_token,
):
    created = await create_draft(signed_token)
    change_id = created.json()["change_id"]
    submitted = await api_request(
        "POST",
        f"/ontology/change-requests/{change_id}/submit",
        token=signed_token(scopes=["ontology:edit"]),
        body={"expected_version": 1},
    )
    self_review = await api_request(
        "POST",
        f"/ontology/change-requests/{change_id}/approve",
        token=signed_token(scopes=["ontology:approve"]),
        body={"expected_request_version": 2, "expected_target_version": 1},
    )
    reviewer_loaded = await api_request(
        "GET",
        f"/ontology/change-requests/{change_id}",
        token=signed_token(subject="reviewer-2", scopes=["ontology:approve", "ontology:read"]),
    )
    approved = await api_request(
        "POST",
        f"/ontology/change-requests/{change_id}/approve",
        token=signed_token(subject="reviewer-2", scopes=["ontology:approve"]),
        body={"expected_request_version": 2, "expected_target_version": 1},
    )

    assert submitted.status_code == 200
    assert submitted.json()["status"] == "pending_review"
    assert submitted.headers["x-run-id"].startswith("ontology_run_")
    assert self_review.status_code == 403
    assert self_review.headers["x-run-id"].startswith("ontology_run_")
    assert reviewer_loaded.status_code == 200
    assert reviewer_loaded.json()["change_id"] == change_id
    assert reviewer_loaded.json()["impact_preview"] == {
        "changed_fields": ["name"],
        "referenced_object_ids": [],
        "valid_from": "2020-01-01",
        "valid_to": None,
    }
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"
    assert approved.json()["reviewed_by_subject"] == "reviewer-2"
    assert approved.headers["x-run-id"].startswith("ontology_run_")


@pytest.mark.asyncio
async def test_get_change_hides_cross_tenant_request(signed_token):
    created = await create_draft(signed_token)
    change_id = created.json()["change_id"]
    visible = await api_request(
        "GET",
        f"/ontology/change-requests/{change_id}",
        token=signed_token(scopes=["ontology:read"]),
    )
    hidden = await api_request(
        "GET",
        f"/ontology/change-requests/{change_id}",
        token=signed_token(tenant="tenant-b", scopes=["ontology:read"]),
    )

    assert visible.status_code == 200
    assert hidden.status_code == 404
    assert "tenant-a" not in hidden.text


@pytest.mark.asyncio
async def test_stale_and_invalid_transitions_return_conflict(signed_token):
    created = await create_draft(signed_token)
    change_id = created.json()["change_id"]
    stale = await api_request(
        "POST",
        f"/ontology/change-requests/{change_id}/submit",
        token=signed_token(scopes=["ontology:edit"]),
        body={"expected_version": 2},
    )
    submitted = await api_request(
        "POST",
        f"/ontology/change-requests/{change_id}/submit",
        token=signed_token(scopes=["ontology:edit"]),
        body={"expected_version": 1},
    )
    repeated = await api_request(
        "POST",
        f"/ontology/change-requests/{change_id}/submit",
        token=signed_token(scopes=["ontology:edit"]),
        body={"expected_version": 2},
    )

    assert stale.status_code == 409
    assert submitted.status_code == 200
    assert repeated.status_code == 409
    assert all(
        response.headers["x-run-id"].startswith("ontology_run_")
        for response in (stale, submitted, repeated)
    )


@pytest.mark.asyncio
async def test_reject_records_distinct_reviewer_and_business_reason(signed_token):
    created = await create_draft(signed_token)
    change_id = created.json()["change_id"]
    await api_request(
        "POST",
        f"/ontology/change-requests/{change_id}/submit",
        token=signed_token(scopes=["ontology:edit"]),
        body={"expected_version": 1},
    )
    rejected = await api_request(
        "POST",
        f"/ontology/change-requests/{change_id}/reject",
        token=signed_token(subject="reviewer-2", scopes=["ontology:approve"]),
        body={"expected_version": 2, "review_reason": "业务依据不足"},
    )

    assert rejected.status_code == 200
    assert rejected.json()["status"] == "rejected"
    assert rejected.json()["reviewed_by_subject"] == "reviewer-2"
    assert rejected.json()["review_reason"] == "业务依据不足"
    assert rejected.headers["x-run-id"].startswith("ontology_run_")


@pytest.mark.asyncio
async def test_business_validation_is_422_and_unhandled_failures_are_sanitized(signed_token):
    invalid = await api_request(
        "POST",
        "/ontology/change-requests",
        token=signed_token(scopes=["ontology:edit"]),
        body=region_change_body(name="   "),
    )
    hidden = await api_request(
        "POST",
        "/ontology/change-requests",
        token=signed_token(scopes=["ontology:edit"]),
        body=region_change_body(target_id="region:missing"),
    )
    failed = await api_request(
        "POST",
        "/ontology/change-requests",
        token=signed_token(scopes=["ontology:edit"]),
        body=region_change_body(target_id="region:backend-error"),
    )

    assert invalid.status_code == 422
    assert hidden.status_code == 404
    assert failed.status_code == 500
    assert "ontology_app" not in failed.text
    assert "secret" not in failed.text
    assert all(
        response.headers["x-run-id"].startswith("ontology_run_")
        for response in (invalid, hidden, failed)
    )


class MetadataClient:
    def __init__(self, result):
        self.result = result

    @contextmanager
    def token_context(self, token):
        yield

    async def get_meta(self):
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


@pytest.mark.parametrize(
    "metadata_result",
    [
        LookupError("metadata cache secret"),
        {"cubes": [{"type": "view", "dimensions": [], "measures": []}]},
        {
            "cubes": [
                {
                    "name": "sales",
                    "type": "view",
                    "measures": [],
                    "dimensions": [
                        {
                            "name": "sales.region",
                            "meta": {"ai_context": {"aliases": ["重复别名"]}},
                        },
                        {
                            "name": "sales.product_category",
                            "meta": {"ai_context": {"aliases": ["重复别名"]}},
                        },
                    ],
                }
            ]
        },
    ],
    ids=["get-meta", "invalid-key", "ambiguous-alias"],
)
@pytest.mark.asyncio
async def test_cube_metadata_failures_return_sanitized_service_unavailable(
    governance_api,
    signed_token,
    metadata_result,
):
    settings, gateway, service = governance_api
    gateway.source = published_binding()
    gateway.additional_sources = [published_region()]
    service.member_exists = api_module._build_cube_member_exists(
        settings,
        MetadataClient(metadata_result),
    )
    created = await api_request(
        "POST",
        "/ontology/change-requests",
        token=signed_token(scopes=["ontology:edit"]),
        body=binding_change_body(),
    )
    change_id = created.json()["change_id"]

    response = await api_request(
        "POST",
        f"/ontology/change-requests/{change_id}/submit",
        token=signed_token(scopes=["ontology:edit"]),
        body={"expected_version": 1},
    )

    assert response.status_code == 503
    assert response.json() == {"detail": "ontology metadata unavailable"}
    assert "secret" not in response.text
    assert "重复别名" not in response.text
    assert response.headers["x-run-id"].startswith("ontology_run_")


@pytest.mark.asyncio
async def test_false_cube_member_is_business_validation(governance_api, signed_token):
    _, gateway, service = governance_api
    gateway.source = published_binding()
    gateway.additional_sources = [published_region()]

    async def missing_member(_: str) -> bool:
        return False

    service.member_exists = missing_member
    created = await api_request(
        "POST",
        "/ontology/change-requests",
        token=signed_token(scopes=["ontology:edit"]),
        body=binding_change_body(),
    )
    change_id = created.json()["change_id"]

    response = await api_request(
        "POST",
        f"/ontology/change-requests/{change_id}/submit",
        token=signed_token(scopes=["ontology:edit"]),
        body={"expected_version": 1},
    )

    assert response.status_code == 422
    assert response.headers["x-run-id"].startswith("ontology_run_")


@pytest.mark.asyncio
async def test_write_projection_failure_is_sanitized_and_keeps_run_id(
    governance_api,
    signed_token,
):
    _, gateway, _ = governance_api
    gateway.corrupt_create_result = True

    response = await api_request(
        "POST",
        "/ontology/change-requests",
        token=signed_token(scopes=["ontology:edit"]),
        body=region_change_body(),
        raise_app_exceptions=False,
    )

    assert response.status_code == 500
    assert response.json() == {"detail": "ontology request failed"}
    assert "ontology_app" not in response.text
    assert "secret" not in response.text
    assert response.headers["x-run-id"].startswith("ontology_run_")
