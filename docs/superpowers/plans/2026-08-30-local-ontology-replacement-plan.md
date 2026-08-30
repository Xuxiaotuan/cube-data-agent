# Local Ontology Verification Plan

**Goal:** Verify the current PostgreSQL Local Ontology architecture without
changing Cube models, query compilation, Skill recipes, or evidence contracts.

## Invariants

- Cube is the only path to analytical numbers.
- Local Ontology SQL exists only in
  `app/infrastructure/postgres_ontology_gateway.py`.
- The runtime has one PostgreSQL Ontology backend and no compatibility path.
- AgentScope may propose an Action; only signed HTTP commands may confirm it.
- Session, audit, and Action orchestration stores remain SQLite in this POC.

## Verification checklist

- [x] Apply the idempotent eight-table Ontology schema and seed.
- [x] Verify object, link, event, binding, metric-reference, and Action gateway
  methods against real PostgreSQL.
- [x] Verify tenant and regional RLS plus denial of analytical table access.
- [x] Verify default FastAPI lifespan, pool lifecycle, and real readiness probes.
- [x] Verify deterministic signed-JWT HTTP/SSE, Hybrid Evidence, explicit Action
  confirmation, idempotency, and audit states.
- [x] Verify the same vertical slice against real Cube REST.
- [ ] Record the final complete offline suite and static-check results.
- [ ] Record real model routing separately from deterministic acceptance.

## Evidence levels

Offline contracts, real PostgreSQL, real Cube, standard application startup,
HTTP/SSE, and external-model behavior are separate evidence levels. Passing one
must not be reported as proof of another.
