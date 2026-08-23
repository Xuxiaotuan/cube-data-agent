# Shared Capability Boundary Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Make Cube a reusable, capability-scoped service for Team Skills while keeping the current single-skill POC orchestration unchanged.

**Architecture:** The Team Router still selects one Team Skill. A `CapabilityContext` is resolved from the selected Skill's declared capabilities; `cube_query` provides lazy Cube metadata/query access and owns request-scoped Cube authentication. Audit records distinguish a Skill run from Cube queries.

**Tech Stack:** Python, FastAPI, LangGraph, Pydantic, httpx, pytest, SQLite audit store.

**Spec:** The current shared-capability task breakdown supplied by the user.

## Global Constraints

- Do not add multi-skill DAG, fan-out/join, or `OrchestrationPlan` in this change.
- Do not preserve obsolete Cube-only assumptions in non-Cube Skill paths.
- Keep existing `cube_data` behavior and public API response shape for Cube requests.
- Do not commit secrets or modify unrelated untracked files.

### Task 1: Capability contracts and registry

**Files:**
- Create: `app/agent/capabilities.py`
- Modify: `app/agent/team_skills.py`
- Test: `tests/test_capabilities.py`

- [ ] Define `CapabilityContext` and `CapabilityRegistry` with explicit capability-name validation.
- [ ] Define `SkillExecutionContext` carrying state, config, and resolved capabilities.
- [ ] Add tests for declared capability resolution and rejection of unknown capabilities.

### Task 2: Cube capability and Cube Skill migration

**Files:**
- Create: `app/cube/capability.py`
- Modify: `app/api.py`, `app/agent/orchestrator.py`, `app/agent/graph.py`
- Test: `tests/test_cube_capability.py`, `tests/test_orchestrator.py`

- [ ] Wrap Cube client, catalog, graph, and request principal in a lazy `CubeCapability`.
- [ ] Move Cube token creation into the capability query boundary.
- [ ] Resolve capabilities from `TeamSkillDefinition.capabilities` before invoking a runner.
- [ ] Keep `cube_data` on the existing Cube graph through the capability.

### Task 3: Lazy application lifecycle and audit semantics

**Files:**
- Modify: `app/api.py`, `app/audit.py`
- Test: `tests/test_api.py`, `tests/test_audit.py`

- [ ] Build Team Router and non-Cube runners without requiring Cube metadata at application startup.
- [ ] Initialize Cube capability only when a Cube-capable Skill executes.
- [ ] Record `skill_run` independently from `cube_query_count`; non-Cube runs must not create `{}` queries.
- [ ] Record capabilities used and preserve existing Cube audit hashes.

### Task 4: Regression verification and documentation

**Files:**
- Modify: `README.md`, `docs/data-agent-cube-poc-技术方案.md`
- Test: `tests/test_team_skill_registry.py`, full suite

- [ ] Document Team Skill versus shared Capability boundaries.
- [ ] Add tests proving general chat works without Cube and a second Skill can receive `cube_query`.
- [ ] Run targeted tests, full pytest, Ruff, diff check, and CLI smoke.

