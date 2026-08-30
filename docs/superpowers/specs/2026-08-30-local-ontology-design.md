# Local Ontology Design

## Goal

Keep Cube as the only source of analytical numbers while providing a small,
self-owned Palantir-style Local Ontology backed by PostgreSQL. The Ontology
stores business objects, relationships, events, Cube bindings, metric-governance
metadata, and confirmed business actions.

## Authority boundaries

- Cube owns measures, dimensions, filters, aggregation, time semantics, and
  analytical numbers.
- Local Ontology owns objects, links, events, bindings, metric references, and
  controlled actions.
- AgentScope selects tools and coordinates public results.
- Skills define deterministic analysis methods inside the Cube workflow.
- Ontology data never copies Cube SQL, filters, queries, or calculated results.
- PostgreSQL is the only Ontology implementation; no compatibility backend or
  fallback configuration exists.

## Data model and access

The `ontology` schema contains:

1. `schema_version`
2. `business_object`
3. `object_link`
4. `business_event`
5. `dimension_binding`
6. `metric_reference`
7. `object_grant`
8. `campaign_review`

Every business row is tenant-scoped. Each transaction sets tenant, subject,
role, and region in transaction-local PostgreSQL settings. RLS applies regional
grants to objects and inherited visibility to links, events, and bindings.

The `ontology_app` role is not a table owner, superuser, or `BYPASSRLS` role. It
has privileges only on `ontology` and must be rejected when reading any
`analytics` relation. The gateway probe checks schema version, role safety,
relation ownership, and analytical-data denial.

## Runtime

`PostgresOntologyGateway` implements `OntologyGateway` and owns all Ontology SQL.
FastAPI lifespan opens one async pool, probes it, then injects:

```text
PostgresOntologyGateway
  -> OntologyCapability
  -> AgentScope Toolkit
  -> Hybrid Evidence
  -> ActionService
```

`GET /readyz` performs real Cube metadata and Ontology probes. A missing database,
wrong schema version, unsafe database role, or unexpected analytical privilege
makes the application not ready.

## Evidence and Claim rules

`HybridEvidencePack` combines unchanged Cube evidence with Ontology object, link,
and event evidence. Valid Claim types are:

- `fact`: directly supported by evidence;
- `association`: references both Cube and Ontology evidence;
- `hypothesis`: depends on an association and requires confirmation;
- `recommendation`: depends on an earlier supported Claim.

Temporal overlap or a shared dimension cannot become a causal fact. Every
cross-system Claim must pass deterministic time, binding, and evidence-reference
validation.

## Action rules

The Agent can only propose `campaign_review`. Confirmation is an authenticated
HTTP command with stable tenant and subject, required scope, optimistic version,
and a tenant-scoped idempotency key. Repeating the same key and payload returns
the same operation; a conflicting payload is rejected. Reconciliation reads the
persisted review row.

## Acceptance

- Default offline suite and Cube frozen-contract tests pass.
- Real PostgreSQL tests prove reads, RLS isolation, schema safety, analytical
  denial, and Action idempotency.
- Standard FastAPI startup requires and probes Local Ontology.
- Signed-JWT HTTP/SSE proves sourced Hybrid Claims, explicit confirmation, one
  review row, and audited terminal Action state.
- A real Cube test proves analytical values still come through Cube REST.
- Real model routing is reported separately and never inferred from deterministic
  integration tests.

## Operational limits

The fixed Compose credentials are local-demo values. Deployment requires managed
secrets and a real migration mechanism. SQLite SessionStore, AuditStore, and
ActionStore are intentionally retained for the POC and are not multi-process
production storage.
