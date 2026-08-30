# Ontology Governance Workbench Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let business users inspect published Local Ontology evidence, propose governed corrections, approve them safely, and rerun questions against the corrected published semantics.

**Architecture:** Published Ontology tables remain the only read path used by AgentScope. A new `OntologyChangeService` manages draft, submission, review, and atomic publication through `PostgresOntologyGateway`; the browser uses typed forms and never edits SQL or raw JSON. Cube remains unchanged and is consulted read-only during binding/metric validation.

**Tech Stack:** Python 3.11+, FastAPI, Pydantic v2, psycopg 3, PostgreSQL RLS, vanilla JavaScript/CSS, pytest, Node static UI tests.

**Spec:** `docs/superpowers/specs/2026-08-30-ontology-governance-workbench-design.md`

## Global Constraints

- Do not modify `cube/`, `app/cube/`, `skills/`, `data/init.sql`, or `docker-compose.yml`.
- Cube remains the only source of analytical numbers.
- AgentScope can read published Ontology data only; governance commands are not Agent tools.
- The first version supports only existing object, link, event, binding, and metric-reference types.
- No direct update endpoint, hard deletion, arbitrary JSON editor, or compatibility mode.
- Every write requires a stable tenant and subject; approval requires `ontology:approve`.
- Drafts and pending requests never appear in Ontology search or Hybrid Evidence.
- Existing untracked `.idea/` and `docs/superpowers/plans/2026-08-21-productionization-plan.md` stay untouched.

---

### Task 1: Define change contracts and lifecycle rules

**Files:**
- Create: `app/ontology/change_contracts.py`
- Create: `app/ontology/change_service.py`
- Create: `tests/test_ontology_change_service.py`

**Interfaces:**
- Produces `OntologyTargetKind`, `OntologyChangeStatus`, `OntologySource`, `OntologyChangeRequest`, `CreateOntologyChange`, and `ReviewOntologyChange`.
- Produces `OntologyChangeService.create_draft`, `.get`, `.submit`, `.approve`, and `.reject`.
- Consumes the existing strict `BusinessObject`, `OntologyLink`, `OntologyEvent`, `DimensionBinding`, and `MetricReference` contracts.
- Injects `member_exists: Callable[[str], Awaitable[bool]]` so Cube validation stays outside Ontology persistence.

- [ ] **Step 1: Write failing lifecycle tests**

```python
@pytest.mark.asyncio
async def test_author_cannot_approve_own_pending_change():
    gateway = InMemoryChangeGateway(published_region())
    service = OntologyChangeService(gateway, member_exists=always_exists)
    draft = await service.create_draft(region_name_change(), principal=editor())
    pending = await service.submit(draft.change_id, expected_version=1, principal=editor())

    with pytest.raises(SelfApprovalError):
        await service.approve(
            pending.change_id,
            expected_request_version=2,
            expected_target_version=1,
            principal=editor(scopes={"ontology:approve"}),
        )


@pytest.mark.asyncio
async def test_approved_change_replaces_published_payload_and_increments_version():
    gateway = InMemoryChangeGateway(published_region())
    service = OntologyChangeService(gateway, member_exists=always_exists)
    draft = await service.create_draft(region_name_change(), principal=editor())
    pending = await service.submit(draft.change_id, expected_version=1, principal=editor())

    approved = await service.approve(
        pending.change_id,
        expected_request_version=2,
        expected_target_version=1,
        principal=reviewer(),
    )

    assert approved.status == "approved"
    assert gateway.source.payload["name"] == "华南大区"
    assert gateway.source.version == 2
```

- [ ] **Step 2: Run the tests and verify RED**

Run: `conda run -n xxt pytest -q tests/test_ontology_change_service.py`

Expected: collection fails because `app.ontology.change_service` and its contracts do not exist.

- [ ] **Step 3: Implement strict contracts**

Use discriminated payload validation by `target_kind`. The public request model must be equivalent to:

```python
OntologyTargetKind = Literal["object", "link", "event", "binding", "metric_reference"]
OntologyChangeStatus = Literal["draft", "pending_review", "approved", "rejected"]

class OntologySource(StrictContract):
    kind: OntologyTargetKind
    target_id: NonEmptyStr
    version: int = Field(gt=0)
    payload: dict[str, Any]

class CreateOntologyChange(StrictContract):
    target_kind: OntologyTargetKind
    target_id: NonEmptyStr
    base_version: int = Field(gt=0)
    proposed_payload: dict[str, Any]
    reason: NonEmptyStr
    source_run_id: str | None = None
    source_evidence_id: str | None = None
```

`OntologyChangeRequest` contains stable author/reviewer identity, lifecycle timestamps, request `version`, and the complete validated proposed payload. Identity fields in the proposed payload must equal the published payload.

- [ ] **Step 4: Implement the minimal lifecycle service**

The service must:

```python
async def create_draft(command, *, principal) -> OntologyChangeRequest
async def get(change_id, *, principal) -> OntologyChangeRequest
async def submit(change_id, *, expected_version, principal) -> OntologyChangeRequest
async def approve(
    change_id,
    *,
    expected_request_version,
    expected_target_version,
    principal,
) -> OntologyChangeRequest
async def reject(
    change_id,
    *,
    expected_version,
    review_reason,
    principal,
) -> OntologyChangeRequest
```

Validate the complete payload with the existing Pydantic type for its kind. Call `member_exists` only for bindings and metric references during submission. Require separate authors and reviewers. Delegate the approval transaction to the gateway so target update, request transition, and audit are atomic.

- [ ] **Step 5: Run lifecycle tests and verify GREEN**

Run: `conda run -n xxt pytest -q tests/test_ontology_change_service.py`

Expected: all lifecycle, identity-mutation, invalid-transition, stale-version, member-validation, and self-approval cases pass.

- [ ] **Step 6: Commit only if separately authorized**

```bash
git add app/ontology/change_contracts.py app/ontology/change_service.py tests/test_ontology_change_service.py
git commit -m "feat: define ontology change lifecycle"
```

---

### Task 2: Persist drafts and publish atomically in PostgreSQL

**Files:**
- Modify: `data/local_ontology.sql`
- Modify: `app/ontology/gateway.py`
- Modify: `app/infrastructure/postgres_ontology_gateway.py`
- Modify: `tests/test_postgres_ontology_gateway.py`

**Interfaces:**
- Consumes the Task 1 contracts.
- Extends `OntologyGateway` with `list_sources`, `get_source`, `create_change`, `get_change`, `submit_change`, `approve_change`, and `reject_change`.
- `approve_change` is the sole method allowed to mutate a published Ontology row.

- [ ] **Step 1: Add failing real-PostgreSQL tests**

```python
async def test_pending_change_is_not_visible_until_atomic_approval(gateway, editor, reviewer):
    before = await gateway.get_source("object", "region:cn-south", principal=editor)
    draft = await gateway.create_change(region_change(before), principal=editor)
    pending = await gateway.submit_change(
        draft.change_id, expected_version=1, principal=editor
    )

    unchanged = await gateway.get_object("region:cn-south", principal=editor)
    assert unchanged.name == before.payload["name"]

    approved = await gateway.approve_change(
        pending.change_id,
        expected_request_version=2,
        expected_target_version=before.version,
        principal=reviewer,
    )
    changed = await gateway.get_object("region:cn-south", principal=editor)
    assert changed.name == "华南大区"
    assert approved.status == "approved"


async def test_approval_rejects_stale_target_version_without_partial_write(
    gateway, editor, reviewer, admin_connection
):
    before = await gateway.get_source("object", "region:cn-south", principal=editor)
    draft = await gateway.create_change(region_change(before), principal=editor)
    pending = await gateway.submit_change(
        draft.change_id, expected_version=1, principal=editor
    )
    admin_connection.execute(
        "UPDATE ontology.business_object SET version = version + 1 "
        "WHERE tenant_id = 'tenant-a' AND object_id = 'region:cn-south'"
    )

    with pytest.raises(StaleOntologyVersionError):
        await gateway.approve_change(
            pending.change_id,
            expected_request_version=2,
            expected_target_version=before.version,
            principal=reviewer,
        )

    unchanged = await gateway.get_object("region:cn-south", principal=editor)
    stored_request = await gateway.get_change(pending.change_id, principal=editor)
    assert unchanged.name == before.payload["name"]
    assert stored_request.status == "pending_review"
```

The complete test file must also assert tenant isolation, regional RLS inheritance, audit append-only behavior, and rollback after a trigger violation.

- [ ] **Step 2: Run the PostgreSQL test and verify RED**

Run:

```bash
RUN_LOCAL_ONTOLOGY_EVALS=1 conda run -n xxt pytest -q \
  tests/test_postgres_ontology_gateway.py -k 'change or approval or audit'
```

Expected: failure because schema v3 tables and gateway methods are absent.

- [ ] **Step 3: Add schema version 3**

In `data/local_ontology.sql`:

- add `version INTEGER NOT NULL DEFAULT 1 CHECK (version > 0)` to every mutable published table;
- create `ontology.change_request` with the fields and status constraint from the design;
- create append-only `ontology.change_audit`;
- enable RLS on both tables;
- allow authors to read their own requests and reviewers with `ontology:approve` to read pending requests through transaction-local scopes;
- grant `ontology_app` only the exact `SELECT`, `INSERT`, and transition `UPDATE` privileges it needs;
- insert schema version `3` and make `probe()` require `3`.

Do not use destructive table recreation. Add `version` with one idempotent
`ALTER TABLE <fixed published table> ADD COLUMN IF NOT EXISTS version` statement
per allow-listed table, and create new relations with `CREATE TABLE IF NOT EXISTS`,
because the local Compose database may already contain schema v2.

- [ ] **Step 4: Implement typed catalog and lifecycle SQL**

Use the existing `_principal_transaction` and extend its transaction-local settings with sorted scopes. All target table selection must come from a fixed Python mapping, never from request-provided SQL identifiers:

```python
_TARGETS = {
    "object": TargetTable("business_object", "object_id", BusinessObject),
    "link": TargetTable("object_link", "link_id", OntologyLink),
    "event": TargetTable("business_event", "event_id", OntologyEvent),
    "binding": TargetTable("dimension_binding", "binding_id", DimensionBinding),
    "metric_reference": TargetTable("metric_reference", "metric_id", MetricReference),
}
```

Lock the selected target row with a statement ending in `FOR UPDATE`, compare the stored target and request versions, update only allow-listed columns, increment versions, insert `change_audit`, and transition the request in the same transaction. Convert hidden targets into `LookupError` and stale rows into a dedicated conflict error.

- [ ] **Step 5: Run PostgreSQL tests and verify GREEN**

Run:

```bash
RUN_LOCAL_ONTOLOGY_EVALS=1 conda run -n xxt pytest -q \
  tests/test_postgres_ontology_gateway.py
```

Expected: published reads, RLS, schema safety, change lifecycle, atomicity, audit, and existing campaign-review tests pass.

- [ ] **Step 6: Commit only if separately authorized**

```bash
git add data/local_ontology.sql app/ontology/gateway.py \
  app/infrastructure/postgres_ontology_gateway.py tests/test_postgres_ontology_gateway.py
git commit -m "feat: persist governed ontology corrections"
```

---

### Task 3: Wire governance service and authenticated HTTP commands

**Files:**
- Modify: `app/ontology/runtime.py`
- Modify: `app/api.py`
- Create: `tests/test_ontology_governance_api.py`
- Modify: `tests/test_api.py`

**Interfaces:**
- Adds `change_service: OntologyChangeService` to `OntologyActionServices`.
- Adds `member_exists(member_id: str) -> Awaitable[bool]`, built from `CubeClient.get_meta()` and `SemanticCatalog.from_meta()` without modifying `app/cube`.
- Exposes the catalog, source, change-request, submit, approve, and reject `/ontology` routes from the design.

- [ ] **Step 1: Write failing API authorization and state tests**

```python
async def test_create_change_requires_authenticated_editor(client, signed_token):
    response = await client.post(
        "/ontology/change-requests",
        headers={"Authorization": f"Bearer {signed_token(scopes=['ontology:edit'])}"},
        json=region_change_body(),
    )
    assert response.status_code == 201
    assert response.json()["status"] == "draft"


async def test_approve_requires_distinct_reviewer_and_matching_versions(
    client, signed_token, pending_change
):
    response = await client.post(
        f"/ontology/change-requests/{pending_change.change_id}/approve",
        headers={"Authorization": f"Bearer {signed_token(subject='reviewer-2', scopes=['ontology:approve'])}"},
        json={"expected_request_version": 2, "expected_target_version": 1},
    )
    assert response.status_code == 200
    assert response.json()["status"] == "approved"


async def test_hidden_cross_tenant_change_returns_not_found(
    client, signed_token, tenant_a_change
):
    response = await client.get(
        f"/ontology/change-requests/{tenant_a_change.change_id}",
        headers={"Authorization": f"Bearer {signed_token(tenant='tenant-b', scopes=['ontology:read'])}"},
    )
    assert response.status_code == 404
```

Also test `401` for invalid identity, `403` for missing scope, `404` for hidden targets, `409` for stale or invalid transitions, `422` for invalid payloads, and sanitized `500` responses.

- [ ] **Step 2: Run the API tests and verify RED**

Run: `conda run -n xxt pytest -q tests/test_ontology_governance_api.py tests/test_api.py`

Expected: new routes and runtime service are missing.

- [ ] **Step 3: Wire the service during FastAPI lifespan**

Change `build_local_ontology_action_services` to accept the injected Cube member validator and construct one shared `OntologyChangeService`. Store it as `app.state.ontology_change_service`. Keep `OntologyCapability` read-only and leave the AgentScope toolkit unchanged.

The member validator must fetch current Cube metadata under a token for the request principal and check the exact member with `SemanticCatalog`; it must not mutate the Cube catalog or workflow.

- [ ] **Step 4: Add explicit HTTP request models and routes**

Implement:

```text
GET  /ontology/catalog
GET  /ontology/sources/{kind}/{target_id}
GET  /ontology/change-requests/{change_id}
POST /ontology/change-requests
POST /ontology/change-requests/{change_id}/submit
POST /ontology/change-requests/{change_id}/approve
POST /ontology/change-requests/{change_id}/reject
```

Use `ontology:read`, `ontology:edit`, and `ontology:approve` scopes. Unlike hidden action endpoints, governance endpoints return conventional `401` and `403`; target existence is still hidden with `404`. Return only allow-listed public fields and set `X-Run-ID` on write commands for audit correlation.

- [ ] **Step 5: Run API tests and verify GREEN**

Run: `conda run -n xxt pytest -q tests/test_ontology_governance_api.py tests/test_api.py`

Expected: all new and existing API tests pass.

- [ ] **Step 6: Commit only if separately authorized**

```bash
git add app/ontology/runtime.py app/api.py \
  tests/test_ontology_governance_api.py tests/test_api.py
git commit -m "feat: expose ontology governance commands"
```

---

### Task 4: Render Ontology-only evidence as structured sources

**Files:**
- Modify: `app/presentation.py`
- Modify: `tests/test_presentation.py`

**Interfaces:**
- `AnswerCard.from_state` accepts both top-level `ontology_evidence` and `hybrid_evidence`.
- Existing Hybrid source IDs and Claim source resolution remain unchanged.
- Adds `metric_reference` to `EvidenceReference.kind` only when a metric source is present.

- [ ] **Step 1: Write a failing Ontology-only presentation test**

```python
def test_ontology_only_answer_has_clickable_structured_sources():
    card = AnswerCard.from_state({
        "answer": "夏季促销覆盖华南和服饰品类。",
        "ontology_evidence": {
            "objects": [campaign_payload()],
            "links": [region_link_payload()],
            "events": [ended_early_payload()],
            "dimension_bindings": [region_binding_payload()],
        },
    }, source_namespace="run-7")

    assert {item.kind for item in card.evidence} == {
        "ontology_object", "ontology_link", "ontology_event", "dimension_binding"
    }
    assert all(item.id.startswith("run-7:ontology:") for item in card.evidence)
```

- [ ] **Step 2: Run the test and verify RED**

Run: `conda run -n xxt pytest -q tests/test_presentation.py -k ontology_only`

Expected: `card.evidence` is empty because the current code only reads Ontology rows from `hybrid_evidence`.

- [ ] **Step 3: Normalize both evidence shapes**

Add one private normalizer that maps top-level keys (`objects`, `links`, `events`) and Hybrid keys (`ontology_objects`, `ontology_links`, `ontology_events`) into one internal dictionary. Do not duplicate the existing source-materialization loop or change Cube source handling.

- [ ] **Step 4: Run presentation tests and verify GREEN**

Run: `conda run -n xxt pytest -q tests/test_presentation.py`

Expected: Ontology-only, Hybrid, namespacing, row sources, and existing chart/table tests pass.

- [ ] **Step 5: Commit only if separately authorized**

```bash
git add app/presentation.py tests/test_presentation.py
git commit -m "fix: present ontology-only evidence"
```

---

### Task 5: Build the business semantic workspace and correction drawer

**Files:**
- Modify: `app/static/index.html`
- Modify: `app/static/app.js`
- Modify: `app/static/styles.css`
- Create: `tests/static_ontology_governance_test.mjs`
- Modify: `tests/static_app_action_test.mjs`

**Interfaces:**
- Reuses `setCubeDataAgentBearerToken` and `jsonRequestHeaders`.
- Adds `openSemanticSource(source)`, `loadOntologyCatalog(kind)`, `openCorrectionForm(source)`, `submitChangeDraft`, and lifecycle command handlers.
- Keeps the chat composer, streaming card, chart/table switcher, and folded trace behavior unchanged.

- [ ] **Step 1: Write failing DOM interaction tests**

The Node test must prove:

```javascript
const source = {
  kind: "ontology_object",
  canonical_id: "ontology:object:region%3Acn-south",
  rows: [{ object_id: "region:cn-south", object_type: "region", name: "华南" }],
};

const view = context.renderSemanticSource(source);
assert.equal(view.querySelector("[data-field='name']").textContent, "华南");
assert.equal(view.textContent.includes("{\"object_id\""), false);

context.setCubeDataAgentBearerToken("editor-token");
await context.submitChangeDraft(regionChangeForm());
assert.equal(requests.at(-1).url, "/ontology/change-requests");
assert.equal(requests.at(-1).options.headers.Authorization, "Bearer editor-token");
```

Also assert no write request occurs while rendering, no token is stored in browser storage, unsupported fields are not editable, controls are hidden without the required token/scope signal, and stale `409` responses render a rebase message.

- [ ] **Step 2: Run the static test and verify RED**

Run: `node tests/static_ontology_governance_test.mjs`

Expected: structured source and governance functions are absent.

- [ ] **Step 3: Add the two-view page shell**

Add `对话` and `业务语义` navigation in `index.html`. Keep one document and no frontend framework. The semantic workspace contains filters for the five supported target kinds, a source list, request-status panel, and an empty detail area. The existing evidence drawer gains `查看语义详情` and `提出修正` controls for Ontology kinds.

- [ ] **Step 4: Render typed Chinese source details**

Map fixed fields to labels:

```javascript
const semanticLabels = {
  object_id: "业务对象 ID",
  object_type: "对象类型",
  name: "名称",
  link_type: "关系类型",
  source_object_id: "来源对象",
  target_object_id: "目标对象",
  occurred_at: "发生时间",
  planned_end_on: "计划结束",
  actual_end_on: "实际结束",
  cube_member_id: "Cube 成员",
  cube_filter_value: "Cube 筛选值",
  valid_from: "生效日期",
  valid_to: "失效日期",
};
```

Use text nodes for all values. Do not inject semantic values through `innerHTML`.

- [ ] **Step 5: Add typed correction and review controls**

Build forms only from fixed field allow-lists per target kind. Show immutable IDs/types as read-only. Require a reason. Show published version and request version. Submit, approve, and reject via the explicit API commands; never issue `PUT`, `PATCH`, or `DELETE` against a published source. After approval, refresh the source and show `重新执行原问题`, which copies the originating question into the existing composer and requires a user click to send.

- [ ] **Step 6: Style without changing chat behavior**

Use the existing color and card system. The workbench must remain usable at 1280px and 390px widths. Keep execution trace folded, source drawer keyboard-closeable, forms labeled, status text accessible, and buttons disabled during requests.

- [ ] **Step 7: Run static tests and verify GREEN**

Run:

```bash
node tests/static_app_action_test.mjs
node tests/static_ontology_governance_test.mjs
node --check app/static/app.js
```

Expected: chat, action confirmation, source display, draft, review, and rerun interactions pass without browser storage access.

- [ ] **Step 8: Commit only if separately authorized**

```bash
git add app/static/index.html app/static/app.js app/static/styles.css \
  tests/static_app_action_test.mjs tests/static_ontology_governance_test.mjs
git commit -m "feat: add business semantic workbench"
```

---

### Task 6: Prove the correction changes Hybrid Evidence without changing Cube

**Files:**
- Modify: `tests/evals/test_local_ontology_vertical.py`
- Modify: `tests/test_hybrid_evidence.py`
- Modify: `README.md`

**Interfaces:**
- Reuses existing AgentScope Ontology tools and `finalize_hybrid_analysis`.
- Uses the governance HTTP API for writes; the Agent never receives governance tools.
- Documents the exact current capability boundary and user flow.

- [ ] **Step 1: Add a failing deterministic correction test**

Create a tenant-scoped test object or restore the seeded row in a `finally` block. The test must:

1. ask the Ontology capability for current context;
2. create and submit a correction as one subject;
3. approve it as a different subject;
4. fetch context again and assert the published value/version changed;
5. compose Hybrid Evidence and assert its Ontology source uses the new value;
6. assert the Cube Evidence query and numerical rows are byte-for-byte unchanged;
7. assert the pending draft was never visible between steps 2 and 3.

- [ ] **Step 2: Run the focused vertical test and verify RED**

Run:

```bash
RUN_LOCAL_ONTOLOGY_EVALS=1 conda run -n xxt pytest -q \
  tests/evals/test_local_ontology_vertical.py -k governed_correction
```

Expected: the new lifecycle is not yet connected end to end.

- [ ] **Step 3: Fix only integration defects exposed by the test**

Do not add new object types, generic schemas, autonomous write tools, or answer-comparison heuristics. The passing assertion is corrected structured evidence, not an LLM wording match.

- [ ] **Step 4: Update README without development-history narrative**

Add one concise current-state section showing:

```text
对话来源 -> 业务语义详情 -> 修订草稿 -> 审核发布
        -> 重新提问 -> 新 Hybrid Evidence -> 新结构化结论
```

State that Cube owns numbers, published Local Ontology owns business objects and events, drafts are excluded from answers, and association does not prove causality. Do not duplicate screenshots or add roadmap history.

- [ ] **Step 5: Run focused verification**

```bash
conda run -n xxt pytest -q \
  tests/test_ontology_change_service.py \
  tests/test_ontology_governance_api.py \
  tests/test_presentation.py \
  tests/test_hybrid_evidence.py
RUN_LOCAL_ONTOLOGY_EVALS=1 conda run -n xxt pytest -q \
  tests/test_postgres_ontology_gateway.py \
  tests/evals/test_local_ontology_vertical.py
node tests/static_app_action_test.mjs
node tests/static_ontology_governance_test.mjs
```

Expected: all focused unit, API, PostgreSQL, vertical, and static UI tests pass.

- [ ] **Step 6: Run repository-wide verification**

```bash
conda run -n xxt pytest -q
conda run -n xxt ruff check app tests
conda run -n xxt python -m compileall -q app tests
node --check app/static/app.js
git diff --check
git diff --name-only -- cube app/cube skills data/init.sql docker-compose.yml
```

Expected: offline suite and static checks pass; the final frozen-path command prints nothing. Report real PostgreSQL and real-model evidence separately. A deterministic passing suite is not evidence that every DeepSeek answer is correct.

- [ ] **Step 7: Review final scope and commit only if separately authorized**

Stage only the files listed in this plan. Preserve `.idea/` and the pre-existing untracked productionization plan.

```bash
git add README.md data/local_ontology.sql app/ontology app/infrastructure/postgres_ontology_gateway.py \
  app/api.py app/presentation.py app/static tests \
  docs/superpowers/specs/2026-08-30-ontology-governance-workbench-design.md \
  docs/superpowers/plans/2026-08-30-ontology-governance-workbench-plan.md
git commit -m "feat: add governed ontology workbench"
```
