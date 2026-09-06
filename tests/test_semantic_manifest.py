from __future__ import annotations

import hashlib
import json
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from psycopg.errors import UndefinedTable
from pydantic import ValidationError

import app.api as api_module
from app.api import app
from app.auth import Principal
from app.cube.catalog import SemanticCatalog
from app.infrastructure.postgres_ontology_gateway import PostgresOntologyGateway
from app.ontology.manifest import (
    OntologyContextLimitError,
    SemanticManifest,
    compile_ontology_context,
    load_bundled_semantic_manifest,
    semantic_manifest_document,
)


def manifest_payload(**updates):
    payload = {
        "manifest_id": "commerce-poc",
        "version": 1,
        "status": "published",
        "name": "Commerce semantic model",
        "owner": "data-platform",
        "content_hash": "",
        "capabilities": [
            {
                "capability_id": "sales_lookup",
                "name": "Sales lookup",
                "description": "Read governed sales facts.",
                "outcome": "A sourced sales answer.",
                "object_type_ids": ["region"],
                "relation_type_ids": [],
                "event_type_ids": [],
                "action_type_ids": ["campaign_review"],
                "cube_semantic_ids": ["net_revenue", "sales_region"],
                "rule_ids": ["facts_only"],
                "depends_on_capability_ids": [],
            }
        ],
        "object_types": [
            {
                "object_type_id": "region",
                "name": "Region",
                "description": "A governed sales region.",
                "key_property": "region_id",
                "properties": [
                    {
                        "property_id": "region_id",
                        "name": "Region ID",
                        "description": "Stable region identifier.",
                        "data_type": "string",
                        "required": True,
                    },
                    {
                        "property_id": "name",
                        "name": "Name",
                        "description": "Display name.",
                        "data_type": "string",
                        "required": True,
                    },
                ],
            }
        ],
        "relation_types": [],
        "event_types": [],
        "action_types": [
            {
                "action_type_id": "campaign_review",
                "name": "Campaign review",
                "description": "Request a governed campaign review.",
                "target_object_type_id": "region",
                "required_scope": "campaign:review",
                "confirmation_required": True,
                "rule_ids": ["facts_only"],
            }
        ],
        "cube_semantics": {
            "view": "sales",
            "authority": "Cube owns analytical numbers and aggregation.",
            "measures": [
                {
                    "semantic_id": "net_revenue",
                    "cube_member_id": "sales.net_revenue",
                    "name": "Net revenue",
                    "description": "Certified net revenue.",
                    "data_type": "number",
                    "aggregation": "sum",
                    "currency": "CNY",
                    "required_filter": "order_status = completed",
                    "caveats": ["Refunds are deducted."],
                }
            ],
            "dimensions": [
                {
                    "semantic_id": "sales_region",
                    "cube_member_id": "sales.region",
                    "name": "Sales region",
                    "description": "Region dimension.",
                    "data_type": "string",
                    "usage": "Use for regional breakdowns.",
                },
                {
                    "semantic_id": "order_date",
                    "cube_member_id": "sales.order_date",
                    "name": "Order date",
                    "description": "Business order date.",
                    "data_type": "date",
                },
            ],
            "constraints": {
                "required_time_range": True,
                "default_measure": "sales.net_revenue",
                "default_time_dimension": "sales.order_date",
                "allowed_granularities": ["day", "week", "month", "quarter", "year"],
                "preferred_dimensions": ["sales.region"],
                "forbidden_dimensions": [],
                "max_measures": 5,
                "max_dimensions": 3,
                "max_rows": 500,
                "timezone": "Asia/Shanghai",
                "supported_intents": ["metric_lookup", "breakdown"],
            },
        },
        "bindings": [
            {
                "binding_id": "region_name",
                "object_type_id": "region",
                "property_id": "name",
                "cube_semantic_id": "sales_region",
            }
        ],
        "rules": [
            {
                "rule_id": "facts_only",
                "name": "Facts remain facts",
                "description": "Do not turn an association into causation.",
                "claim_type": "fact",
            }
        ],
        "examples": [
            {
                "example_id": "regional_sales",
                "question": "What were sales in this region?",
                "capability_id": "sales_lookup",
                "expected_behavior": "Query Cube and cite the result.",
            }
        ],
    }
    payload.update(updates)
    return refresh_hash(payload)


def refresh_hash(payload):
    canonical = json.dumps(
        {key: value for key, value in payload.items() if key != "content_hash"},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    payload["content_hash"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return payload


def cube_catalog_for_manifest(*, measures=None) -> SemanticCatalog:
    return SemanticCatalog.from_meta(
        {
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
                            "preferred_dimensions": ["sales.region"],
                            "forbidden_dimensions": [],
                            "supported_intents": ["metric_lookup", "breakdown"],
                        }
                    },
                    "measures": measures
                    if measures is not None
                    else [
                        {
                            "name": "sales.net_revenue",
                            "type": "number",
                            "meta": {
                                "ai_context": {
                                    "constraints": {
                                        "aggregation": "sum",
                                        "currency": "CNY",
                                        "required_filter": "order_status = completed",
                                    }
                                }
                            },
                        }
                    ],
                    "dimensions": [
                        {"name": "sales.region", "type": "string"},
                        {"name": "sales.order_date", "type": "time"},
                    ],
                }
            ]
        }
    )


def test_manifest_is_strict_immutable_and_accepts_a_valid_cross_referenced_model():
    manifest = SemanticManifest.model_validate(manifest_payload())

    assert manifest.capabilities[0].capability_id == "sales_lookup"
    assert manifest.bindings[0].cube_semantic_id == "sales_region"
    with pytest.raises(ValidationError):
        manifest.version = 2

    invalid = manifest_payload()
    invalid["object_types"][0]["properties"][0]["unexpected"] = True
    refresh_hash(invalid)
    with pytest.raises(ValidationError, match="unexpected"):
        SemanticManifest.model_validate(invalid)


@pytest.mark.parametrize(
    ("section", "field", "unknown_id"),
    [
        ("capabilities", "object_type_ids", "missing-object"),
        ("action_types", "target_object_type_id", "missing-object"),
        ("bindings", "cube_semantic_id", "missing-semantic"),
        ("examples", "capability_id", "missing-capability"),
    ],
)
def test_manifest_rejects_cross_references_to_unknown_ids(section, field, unknown_id):
    payload = manifest_payload()
    current = payload[section][0][field]
    payload[section][0][field] = [unknown_id] if isinstance(current, list) else unknown_id
    refresh_hash(payload)

    with pytest.raises(ValidationError, match="unknown"):
        SemanticManifest.model_validate(payload)


def test_manifest_rejects_duplicate_ids_and_a_content_hash_mismatch():
    duplicate = manifest_payload()
    duplicate["rules"].append(dict(duplicate["rules"][0]))
    refresh_hash(duplicate)
    with pytest.raises(ValidationError, match="duplicate rule_id"):
        SemanticManifest.model_validate(duplicate)

    wrong_hash = manifest_payload()
    wrong_hash["content_hash"] = "0" * 64
    with pytest.raises(ValidationError, match="content_hash"):
        SemanticManifest.model_validate(wrong_hash)


def test_manifest_rejects_ambiguous_bindings_for_one_object_property():
    payload = manifest_payload()
    payload["bindings"].append(
        {
            **payload["bindings"][0],
            "binding_id": "second_region_name_binding",
        }
    )
    payload = manifest_payload(bindings=payload["bindings"])

    with pytest.raises(ValidationError, match="ambiguous binding"):
        SemanticManifest.model_validate(payload)


def test_context_compiler_preserves_identity_and_only_definition_sections():
    manifest = SemanticManifest.model_validate(manifest_payload())

    envelope = compile_ontology_context(manifest)
    payload = envelope.model_dump(mode="json")

    assert payload["identity"] == {
        "manifest_id": "commerce-poc",
        "version": 1,
        "content_hash": manifest.content_hash,
    }
    assert set(payload) == {
        "identity",
        "capabilities",
        "business_model",
        "cube_semantics",
        "action_policies",
        "rules",
        "runtime_support",
    }
    assert payload["runtime_support"] == {
        "object_type_ids": ["campaign", "product_category", "region"],
        "relation_type_ids": [
            "campaign_active_in_region",
            "campaign_targets_product_category",
        ],
        "event_type_ids": ["campaign_ended_early"],
        "action_type_ids": ["campaign_review_proposal"],
    }
    assert "examples" not in json.dumps(payload)
    assert len(envelope.model_dump_json()) <= 20_000


def test_context_compiler_counts_unicode_characters_and_fails_closed_at_the_limit():
    payload = manifest_payload()
    payload["capabilities"][0]["description"] = "华" * 500
    payload = manifest_payload(capabilities=payload["capabilities"])
    manifest = SemanticManifest.model_validate(payload)

    with pytest.raises(OntologyContextLimitError, match="200"):
        compile_ontology_context(manifest, max_characters=200)


def test_bundled_loader_validates_json_from_the_expected_path_interface(tmp_path: Path):
    path = tmp_path / "default_semantic_manifest.json"
    path.write_text(json.dumps(manifest_payload(), ensure_ascii=False), encoding="utf-8")

    manifest = load_bundled_semantic_manifest(path)

    assert manifest.manifest_id == "commerce-poc"
    assert manifest.status == "published"


def test_repository_bundled_manifest_loads_and_compiles_within_the_poc_limit():
    manifest = load_bundled_semantic_manifest()
    envelope = compile_ontology_context(manifest)

    assert manifest.version == 1
    assert manifest.status == "published"
    assert len(envelope.model_dump_json()) <= 20_000


class ManifestConnection:
    def __init__(self, row=None, *, select_error=None):
        self.row = row
        self.select_error = select_error
        self.statements = []

    def cursor(self, **_kwargs):
        return self

    async def execute(self, statement, parameters=None):
        self.statements.append((statement, parameters))
        if "FROM ontology.semantic_manifest" in statement and self.select_error:
            raise self.select_error
        if "bootstrap_semantic_manifest" in statement:
            self.row = (True,)
        return self

    async def fetchone(self):
        return self.row

    @asynccontextmanager
    async def transaction(self):
        yield


class ManifestPool:
    def __init__(self, connection):
        self.connection_value = connection

    @asynccontextmanager
    async def connection(self):
        yield self.connection_value


@pytest.mark.asyncio
async def test_postgres_manifest_store_reads_the_latest_published_jsonb_version():
    payload = manifest_payload(version=2)
    connection = ManifestConnection(
        {
            "manifest_id": "commerce-poc",
            "version": 2,
            "status": "published",
            "name": payload["name"],
            "owner": payload["owner"],
            "content_hash": payload["content_hash"],
            "document": payload,
        }
    )
    gateway = PostgresOntologyGateway(ManifestPool(connection))

    manifest = await gateway.get_published_manifest()

    assert (manifest.manifest_id, manifest.version) == ("commerce-poc", 2)
    select = connection.statements[0][0]
    assert "status = 'published'" in select
    assert "published_at DESC, version DESC" in select


@pytest.mark.asyncio
async def test_postgres_manifest_store_fails_when_no_manifest_was_explicitly_initialized():
    connection = ManifestConnection()
    gateway = PostgresOntologyGateway(ManifestPool(connection))

    with pytest.raises(RuntimeError, match="no published semantic manifest"):
        await gateway.get_published_manifest()

    assert not any("bootstrap_semantic_manifest" in statement for statement, _ in connection.statements)


@pytest.mark.asyncio
async def test_postgres_manifest_store_propagates_a_missing_manifest_table():
    connection = ManifestConnection(select_error=UndefinedTable("missing"))
    gateway = PostgresOntologyGateway(ManifestPool(connection))

    with pytest.raises(UndefinedTable):
        await gateway.get_published_manifest()

    assert not any("INSERT INTO" in statement for statement, _ in connection.statements)


@pytest.mark.asyncio
async def test_postgres_manifest_initialization_is_explicit_and_uses_safe_bootstrap():
    bundled = SemanticManifest.model_validate(manifest_payload())
    connection = ManifestConnection()
    gateway = PostgresOntologyGateway(ManifestPool(connection))

    initialized = await gateway.initialize_semantic_manifest(
        bundled,
        catalog=cube_catalog_for_manifest(),
    )

    assert initialized is True
    bootstrap = next(
        item for item in connection.statements if "bootstrap_semantic_manifest" in item[0]
    )
    assert bootstrap[1][0].obj == semantic_manifest_document(bundled)


@pytest.mark.asyncio
async def test_postgres_manifest_initialization_validates_cube_before_bootstrap_write():
    bundled = SemanticManifest.model_validate(manifest_payload())
    connection = ManifestConnection()
    gateway = PostgresOntologyGateway(ManifestPool(connection))

    with pytest.raises(ValueError, match="unknown Cube measure: sales.net_revenue"):
        await gateway.initialize_semantic_manifest(
            bundled,
            catalog=cube_catalog_for_manifest(measures=[]),
        )

    assert connection.statements == []


class ManifestGateway:
    def __init__(self, manifest):
        self.manifest = manifest
        self.calls = 0

    async def get_published_manifest(self):
        self.calls += 1
        return self.manifest


@pytest.mark.asyncio
async def test_manifest_and_context_http_reads_use_the_published_gateway_version(monkeypatch):
    manifest = SemanticManifest.model_validate(manifest_payload())
    gateway = ManifestGateway(manifest)
    monkeypatch.setattr(
        app.state,
        "ontology_action_services",
        SimpleNamespace(lifecycle=SimpleNamespace(gateway=gateway)),
        raising=False,
    )
    monkeypatch.setattr(
        api_module,
        "principal_from_request",
        lambda request: Principal(
            role="admin",
            region=None,
            subject="manifest-reader",
            tenant="tenant-a",
            scopes=frozenset({"ontology:read"}),
        ),
    )
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        manifest_response = await client.get("/ontology/manifest")
        context_response = await client.get("/ontology/context")

    assert manifest_response.status_code == 200, manifest_response.text
    assert manifest_response.json()["content_hash"] == manifest.content_hash
    assert context_response.status_code == 200, context_response.text
    assert context_response.json()["identity"] == {
        "manifest_id": "commerce-poc",
        "version": 1,
        "content_hash": manifest.content_hash,
    }
    assert gateway.calls == 2


@pytest.mark.parametrize("path", ["/ontology/manifest", "/ontology/context"])
@pytest.mark.asyncio
async def test_manifest_http_reads_require_an_ontology_reader_identity(path):
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get(path)

    assert response.status_code == 401
