# P3 Production Governance Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Add production safety, auditable multi-query runs, complete query policy validation, and reusable Cube HTTP execution.

**Architecture:** FastAPI derives a non-admin principal unless development mode explicitly allows the local fallback. AuditStore records a run-level bundle with query/result hashes and references. CubeQueryValidator validates every member-bearing clause and Cube agent policies. CubeClient owns one shared AsyncClient in the API lifespan; root-cause query execution is bounded concurrent.

**Tech Stack:** Python 3.12, FastAPI, httpx, SQLite, Pydantic, pytest.

**Spec:** P3 Production Governance requirements from the approved assessment.

## Global Constraints

- Cube remains the sole data entry point.
- Preserve current API and SSE response compatibility.
- Development defaults may remain convenient only when `APP_ENV=development`.
- Never commit `.env` or credentials.

### Task 1: Gate identity fallback by environment

**Files:**
- Modify: `app/config.py`
- Modify: `app/auth.py`
- Test: `tests/test_auth.py`

- [x] Write failing tests for development fallback and production rejection.
- [x] Add `allow_dev_admin` setting derived from `APP_ENV`.
- [x] Require `x-role` outside development.
- [x] Run focused auth tests.

### Task 2: Harden Cube query policy validation

**Files:**
- Modify: `app/cube/query.py`
- Test: `tests/test_cube_query.py`

- [x] Write failing tests for unknown time dimension, order member, and forbidden dimension policy.
- [x] Validate all members from measures, dimensions, filters, time dimensions, and order.
- [x] Enforce `meta.ai_context.agent_policy` and `forbidden_dimensions` when present.
- [x] Run focused validator tests.

### Task 3: Expand audit to run bundles and query/result references

**Files:**
- Modify: `app/audit.py`
- Modify: `app/api.py`
- Test: `tests/test_audit.py`

- [x] Write failing tests for query count, query hash, result hash, and evidence references.
- [x] Add append-only `run_event`/run bundle storage while preserving `query_audit` compatibility.
- [x] Record all compiled queries and result row references from API completion.
- [x] Run focused audit tests.

### Task 4: Reuse HTTP client and bound independent Cube queries

**Files:**
- Modify: `app/cube/client.py`
- Modify: `app/api.py`
- Modify: `app/agent/graph.py`
- Test: `tests/test_cube_client.py`, `tests/test_agent_graph.py`

- [x] Write failing tests for injected client lifecycle and bounded concurrent query execution.
- [x] Add async context management for a shared `httpx.AsyncClient`.
- [x] Execute query bundles with a semaphore-limited gather.
- [x] Close the shared client during FastAPI lifespan shutdown.
- [x] Run focused tests.

### Task 5: Verify and deliver P3

- [x] Run full tests, Ruff, diff check, and smoke.
- [x] Run real sales, inventory, follow-up, and root-cause requests.
- [x] Scan staged changes for secrets.
- [ ] Commit and push only P3 files.
