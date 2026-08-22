# P2 Semantic Runtime Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Make Cube `ai_context`, canonical multi-turn state, and Skill instructions/patterns participate in deterministic planning and resolution.

**Architecture:** `SemanticIndex` is derived from the live Cube catalog and is the first resolver for aliases. `SemanticFrame` stores canonical members after resolution while preserving the existing `semantic_context` API shape. Skill Registry loads `SKILL.md` and pattern metadata; the graph applies the selected pattern defaults before compiling Cube queries.

**Tech Stack:** Python 3.12, Pydantic 2, LangGraph, pytest, YAML.

**Spec:** P2 Semantic and state requirements from the approved assessment.

## Global Constraints

- Cube remains the sole data entry point.
- Preserve existing API fields and P0/P1 behavior.
- Do not add Semantica or runtime dependencies.
- Never commit `.env` or model credentials.

### Task 1: Build Cube-derived SemanticIndex

**Files:**
- Modify: `app/cube/catalog.py`
- Test: `tests/test_cube_query.py`

- [x] Write failing tests for aliases in member `ai_context.use_when` and view aliases.
- [x] Add `SemanticIndex` and build it from catalog metadata.
- [x] Resolve exact IDs first, then Cube aliases, then existing compatibility aliases.
- [x] Keep unknown concepts raising controlled errors.
- [x] Run focused semantic tests.

### Task 2: Add canonical SemanticFrame and deterministic turn merge

**Files:**
- Modify: `app/cube/contracts.py`
- Modify: `app/state.py`
- Modify: `app/agent/graph.py`
- Test: `tests/test_agent_graph.py`

- [x] Write failing tests proving `semantic_frame` stores canonical member IDs after a turn.
- [x] Add typed `SemanticFrame` and `TurnPatch` contracts.
- [x] Populate the frame after resolution and use it for follow-up context.
- [x] Preserve `semantic_context` as a compatibility projection.
- [x] Run multi-turn focused tests.

### Task 3: Load Skill instructions and apply analysis patterns

**Files:**
- Modify: `app/agent/skills.py`
- Modify: `app/agent/graph.py`
- Modify: `skills/catalog.yaml`
- Test: `tests/test_skill_registry.py`, `tests/test_agent_graph.py`

- [x] Write failing tests for `SKILL.md` loading and trend pattern granularity.
- [x] Add `instructions` and pattern selection to `SkillDefinition`.
- [x] Apply selected pattern measures, dimensions, and granularity before resolution/compile.
- [x] Include Skill instructions in the answer/planner context without exposing credentials.
- [x] Run focused tests.

### Task 4: Verify and deliver P2

- [x] Run full tests, Ruff, diff check, and Cube smoke.
- [x] Run real sales, inventory, follow-up, and root-cause requests.
- [x] Scan staged changes for secrets.
- [x] Commit and push only P2 files.
