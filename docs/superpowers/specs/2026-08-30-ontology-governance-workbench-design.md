# Ontology Governance Workbench Design

## Goal

Add a small business-facing semantic governance workbench to the existing chat
page. A business user can understand the Ontology evidence behind an answer,
propose a correction, validate it, and have an authorized reviewer publish it.
Only published Ontology rows are visible to AgentScope, so a correction changes
future retrieval and Hybrid Evidence without changing Cube contracts.

## Scope

The first version governs only the Local Ontology types already implemented:

- objects: `region`, `product_category`, `campaign`;
- links: `campaign_active_in_region`,
  `campaign_targets_product_category`;
- events: `campaign_ended_early`;
- bindings: `sales.region`, `sales.product_category`;
- metric reference: `sales.net_revenue`.

It does not introduce a generic graph editor, arbitrary schemas, LLM-authored
certified facts, Cube model editing, hard deletion, or a second analytical data
path.

## User experience

The existing chat remains the primary entry point. Ontology evidence is rendered
as structured Chinese labels instead of raw JSON. Clicking an object, link,
event, binding, or metric reference opens a source drawer with:

1. the current published value;
2. related objects, links, events, and Cube bindings;
3. validity dates, owner, version, and evidence identifier;
4. a `提出修正` action for users with `ontology:edit`.

The page also gains a `业务语义` workspace listing the same published objects,
relationships, events, bindings, and metric references. It uses forms specific
to the existing types; users never edit SQL or arbitrary JSON.

A correction flow is:

```text
查看已发布语义
  -> 提出修正并填写原因
  -> 保存草稿
  -> 提交审核
  -> 自动校验和影响预览
  -> 审核人批准或拒绝
  -> 原子发布新版本
  -> 重新执行原问题
```

The answer page keeps `事实`, `关联`, `假设`, and `建议` separate. Publishing a
semantic correction does not rewrite an old answer; the user explicitly reruns
the original question and receives new evidence.

## Data model

Existing Ontology tables continue to contain only published data. Mutable
published rows receive an integer `version` starting at `1`. Identity fields
(`tenant_id`, object/link/event/binding/metric IDs, object type, and event type)
are immutable after creation.

Add `ontology.change_request`:

| Field | Meaning |
| --- | --- |
| `tenant_id` | RLS tenant boundary |
| `change_id` | Stable public identifier |
| `target_kind` | object, link, event, binding, or metric reference |
| `target_id` | Existing published record |
| `base_version` | Optimistic concurrency version |
| `proposed_payload` | Complete validated replacement payload |
| `reason` | Required business explanation |
| `source_run_id` | Optional originating chat run |
| `source_evidence_id` | Optional originating evidence identifier |
| `status` | draft, pending_review, approved, or rejected |
| `created_by_subject` | Stable author identity |
| `reviewed_by_subject` | Stable reviewer identity |
| timestamps | creation, update, submission, and review times |

Add `ontology.change_audit` as an append-only transition log. It records the
actor, tenant, transition, target version, and before/after payload. Published
rows are never hard-deleted; retirement is represented by validity dates or the
existing metric deprecation status.

Drafts are not copied into published tables. Approval performs one PostgreSQL
transaction which locks the target row, checks `base_version`, applies the
validated payload, increments `version`, records the audit event, and marks the
request approved. A stale version returns `409` and must be rebased explicitly.

## Validation and accuracy rules

Every stage fails closed:

1. Pydantic contracts reject unknown fields and invalid dates.
2. Existing PostgreSQL triggers enforce endpoint types, contained validity
   intervals, and event semantics.
3. The service rejects identity changes and cross-tenant references.
4. A dimension binding must reference an existing visible object and an allowed
   Cube member. Before submission, the current Cube metadata must still contain
   that member.
5. Link, event, binding, and metric conflicts are shown before review.
6. Approval requires a stable authenticated subject, tenant, the
   `ontology:approve` scope, and a matching optimistic version.
7. Authors may not approve their own requests in the first version.

AgentScope and Hybrid Evidence continue to read only the published Ontology
tables. Draft and pending requests are not searchable and cannot become answer
evidence. This makes the causal path explicit:

```text
业务修订 -> 校验与审批 -> 发布数据变化 -> Ontology 检索变化
        -> Hybrid Evidence 变化 -> 新回答变化
```

The system can improve entity resolution, relationship selection, time overlap,
and Cube dimension binding. It still cannot turn an association into a causal
fact; hypotheses remain labeled and require business confirmation.

## API

Read endpoints require `ontology:read` and keep existing RLS behavior:

- `GET /ontology/catalog?kind=...`
- `GET /ontology/sources/{kind}/{id}`
- `GET /ontology/change-requests/{change_id}`

Write endpoints use explicit commands:

- `POST /ontology/change-requests` with target, full proposed payload, reason,
  and optional originating run/evidence IDs;
- `POST /ontology/change-requests/{change_id}/submit` with expected request
  version;
- `POST /ontology/change-requests/{change_id}/approve` with expected request and
  target versions;
- `POST /ontology/change-requests/{change_id}/reject` with expected request
  version and review reason.

Development header auth remains a local convenience. Non-development write
commands require the existing signed JWT path with stable subject and tenant.
All public errors avoid exposing SQL, credentials, or other tenants' IDs.

## Components

- `OntologyGateway` remains the persistence boundary and gains catalog reads,
  target locking, and atomic publish operations.
- A focused `OntologyChangeService` owns lifecycle transitions, authorization,
  validation, optimistic concurrency, and audit recording.
- `OntologyCapability` remains read-only for AgentScope. Governance commands are
  never exposed as autonomous agent tools.
- `AnswerCard` consumes top-level `ontology_evidence` as well as
  `hybrid_evidence`, fixing structured source cards for Ontology-only answers.
- The static page adds semantic source rendering, typed correction forms,
  request status, and reviewer controls. It reuses the existing drawer and
  bearer token handling.

## Failure handling

- Missing or hidden targets return `404` to avoid existence disclosure.
- Invalid payloads return `422` with business-safe field errors.
- Invalid lifecycle transitions and stale versions return `409`.
- Missing scopes return `403`; missing or invalid production identity returns
  `401`.
- Cube metadata unavailability blocks submission but does not affect read-only
  chat responses whose readiness dependencies remain healthy.
- A publish transaction either updates the target and audit together or changes
  neither.

## Verification

Implementation uses test-first cycles and must prove:

1. contract and lifecycle validation;
2. tenant/RLS isolation for catalog, drafts, approval, and audit;
3. stale-write rejection and atomic publish;
4. authors cannot self-approve;
5. drafts never appear in AgentScope retrieval or Hybrid Evidence;
6. an approved correction changes deterministic Ontology retrieval and the
   resulting Hybrid Claim references;
7. Ontology-only answers render structured, clickable sources;
8. browser tests cover create, submit, approve/reject, and rerun affordances;
9. frozen Cube paths remain unchanged;
10. focused PostgreSQL/API tests and the full offline suite pass.

Real-model answer quality remains a separate evaluation. The deterministic test
proves that the corrected evidence reaches the model; it does not by itself
prove that every generated answer is correct.
