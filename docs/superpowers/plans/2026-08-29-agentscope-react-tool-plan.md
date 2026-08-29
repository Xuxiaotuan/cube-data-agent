# AgentScope ReAct Tool Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace explicit Skill routing with one native AgentScope ReAct agent that answers directly or calls the governed Cube tool.

**Architecture:** FastAPI delegates each turn to a ReAct runtime. The runtime hydrates AgentScope memory, registers a request-scoped Cube tool in `Toolkit`, streams only final text blocks to the public SSE adapter, and persists the user/final answer plus structured Cube context.

**Tech Stack:** Python 3.12, AgentScope 1.x, FastAPI, DeepSeek OpenAI-compatible API, Cube, PostgreSQL, pytest.

**Spec:** `docs/superpowers/specs/2026-08-29-agentscope-react-tool-design.md`

## Global Constraints

- Do not retain an explicit route decision or legacy compatibility path.
- Do not expose model thinking or internal tool blocks through SSE.
- Cube remains the only database access path.
- Preserve the existing public SSE and AnswerCard contracts.

---

### Task 1: Define ReAct runtime behavior

**Files:**
- Add: `tests/test_react_runtime.py`
- Add: `tests/test_session_store.py`

**Interfaces:**
- Produces: tests for direct answers, Cube tool invocation, persisted exchanges, reset, failures, and streamed deltas.

- [x] Write tests that instantiate the runtime with a controllable agent factory and Cube capability.
- [x] Verify they fail because the previous runtime requires a router and Skill registries.
- [x] Keep the failing assertions limited to the new public behavior.

### Task 2: Implement ReActAgent and Cube tool

**Files:**
- Modify: `app/agent/agentscope_runtime.py`
- Modify: `app/agent/session_store.py`
- Modify: `app/llm.py`

**Interfaces:**
- Consumes: `CubeCapability.invoke(state, principal)`.
- Produces: `AgentScopeRuntime.run_turn(question, thread_id, principal)` with the existing `RuntimeEvent` stream.

- [x] Add request-scoped `Toolkit` registration for `query_cube_data() -> ToolResponse`; the closure captures the exact user question, principal and semantic context.
- [x] Build `ReActAgent` with `OpenAIChatFormatter`, `InMemoryMemory`, the project model, `max_iters`, and no meta tool.
- [x] Capture AgentScope printing messages and stream only the explicitly marked final response pass.
- [x] Persist only user/final assistant messages and structured semantic context.
- [x] Run the focused runtime and session tests until green.

### Task 3: Remove explicit routing and wire the API

**Files:**
- Modify: `app/api.py`
- Delete: `app/agent/router.py`
- Delete: `app/agent/team_skills.py`
- Delete: `app/agent/general_chat.py`
- Delete: `app/agent/capabilities.py`
- Delete: `app/agent/agentscope_messages.py`
- Delete: `skills/team_catalog.yaml`
- Modify/Delete: routing and general-chat tests that no longer describe the architecture.

**Interfaces:**
- Consumes: new `AgentScopeRuntime` constructor.
- Preserves: `POST /threads/{thread_id}/messages` SSE contract.

- [x] Write/update API tests for direct and Cube-tool completed payloads.
- [x] Wire one runtime with the model and Cube capability.
- [x] Delete obsolete router/runner code and tests with no compatibility adapters.
- [x] Run API/runtime/Cube focused tests until green.

### Task 4: Documentation and final verification

**Files:**
- Modify: `README.md`
- Modify: architecture/request-flow assets only if their source text still describes routing.

**Interfaces:**
- Produces: documentation matching the actual ReActAgent + Toolkit runtime.

- [x] Replace Skill Router diagrams/text with direct response vs Tool Call.
- [x] Run `pytest -q`, `ruff check .`, `node --check app/static/app.js`, and `git diff --check`.
- [x] Verify `rg -ni 'SkillRouter|RouteDecision|general_chat|team_catalog|langgraph|langchain' app tests pyproject.toml skills` has no obsolete runtime matches.
- [x] Run live ordinary multi-turn and Cube queries against DeepSeek/Cube; record exact evidence and remaining limitations.
