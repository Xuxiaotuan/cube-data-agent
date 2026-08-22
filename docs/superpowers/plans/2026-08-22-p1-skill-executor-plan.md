# P1 Skill Executor Runtime Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Replace LangGraph's hard-coded analysis branch with a Skill-configured executor dispatcher.

**Architecture:** Skill Registry remains the source of supported skills and loads an `executor_type` and version. The LangGraph node resolves that type through an ExecutorRegistry; executors produce the existing evidence contract, so API and Cube boundaries remain unchanged.

**Tech Stack:** Python 3.12, Pydantic 2, LangGraph, pytest.

**Spec:** P1 Skill Runtime section of the approved assessment.

## Global Constraints

- Cube remains the only data access entry point.
- Preserve `EvidencePack` and legacy `evidence` API fields.
- Do not add Semantica or runtime dependencies.
- Never commit `.env` or model credentials.

### Task 1: Add versioned executor metadata to Skill Registry

**Files:**
- Modify: `app/agent/skills.py`
- Modify: `skills/catalog.yaml`
- Test: `tests/test_skill_registry.py`

- [x] Write a failing test for executor type and version loading.
- [x] Add `version`, `description`, and `executor_type` to `SkillDefinition`.
- [x] Add executor metadata to all current Skill manifests.
- [x] Run focused registry tests.

### Task 2: Implement Executor Registry and analysis executors

**Files:**
- Create: `app/analysis/executors.py`
- Modify: `app/agent/graph.py`
- Test: `tests/test_executors.py`

- [x] Write failing tests for generic-query and driver-decomposition dispatch.
- [x] Implement a small registry with explicit unknown-executor failure.
- [x] Move ordinary evidence packaging into `generic_query`.
- [x] Move configured driver calculation into `driver_decomposition`.
- [x] Make the graph invoke the executor selected by the Skill definition.
- [x] Run focused executor and graph tests.

### Task 3: Remove hard-coded Skill routing and document the runtime

**Files:**
- Modify: `app/agent/graph.py`
- Modify: `README.md`
- Modify: `docs/data-agent-cube-poc-技术方案.md`
- Test: `tests/test_agent_graph.py`

- [x] Route analysis through one dispatcher node while preserving existing API output.
- [x] Verify a custom Skill using `generic_query` works without adding a graph branch.
- [x] Document Skill manifest, executor type, and version behavior.
- [x] Run full tests, Ruff, and smoke verification.

### Task 4: Commit and push the verified P1 increment

- [x] Scan staged content for secrets.
- [x] Commit only P1 implementation, tests, plan, and docs.
- [x] Push `main`.
