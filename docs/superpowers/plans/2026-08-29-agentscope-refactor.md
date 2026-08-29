# AgentScope Refactor Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Replace LangGraph orchestration, state, memory, and event streaming with AgentScope while preserving Cube, Team Skills, EvidencePack, FastAPI/SSE, and the existing web experience.

**Architecture:** AgentScope owns message exchange, routing, agent execution, session memory, and model streaming. Existing domain services remain responsible for Cube semantic resolution, validation, deterministic execution, audit, and presentation. A small internal event adapter maps AgentScope events to the existing frontend SSE contract.

**Tech Stack:** Python 3.11, AgentScope, FastAPI, Pydantic, PostgreSQL/Cube, SQLite session/audit storage, pytest, ruff, vanilla JavaScript frontend.

**Spec:** `docs/superpowers/specs/2026-08-29-agentscope-refactor-design.md`

## Global Constraints

- `main` remains unchanged; all implementation occurs on `codex/agentscope-refactor`.
- No LangGraph compatibility layer is retained after migration.
- Ordinary questions must not call Cube; Cube questions must continue through Semantic Model, Validator, Executor, and EvidencePack.
- Only user messages and required structured context enter conversation memory; AI answers and EvidencePack are output/audit artifacts, not user facts.
- Preserve the public SSE event names consumed by the current frontend: `status`, `trace`, `text_delta`, `evidence`, `visualization`, `completed`, and `failed`.
- Do not modify Cube models, metric definitions, Docker/Postgres setup, or unrelated frontend styling.

## File Map

- Create `app/agent/agentscope_messages.py`: typed message and session-context helpers.
- Create `app/agent/agentscope_runtime.py`: AgentScope runtime, route dispatch, session memory, and stream generation.
- Create `app/agent/agentscope_events.py`: internal event types and SSE payload conversion.
- Modify `app/api.py`: invoke the AgentScope runtime and consume its events.
- Modify `app/agent/capabilities.py`: remove LangChain `RunnableConfig` coupling while preserving capability lookup.
- Modify `app/agent/general_chat.py`, `app/agent/router.py`, `app/agent/team_skills.py`: adapt existing runners to AgentScope messages without changing business contracts.
- Modify `app/state.py`: replace LangGraph checkpoint types with explicit session storage.
- Modify `pyproject.toml`: add pinned AgentScope dependency and remove LangGraph/LangChain dependencies after migration.
- Delete `app/agent/graph.py`, `app/agent/orchestrator.py`, and `app/agent/subgraphs/` after no imports remain.
- Add/modify tests under `tests/` for routing, memory isolation, Cube execution, streaming, and API SSE.
- Modify `README.md` with the AgentScope architecture and verified commands/examples.

### Task 1: Freeze the current contract with AgentScope-facing tests

**Files:**
- Create: `tests/test_agentscope_runtime.py`
- Modify: `tests/test_api.py`
- Modify: `tests/test_orchestrator.py`

**Interfaces:**
- Define the target async iterator `run_turn(question: str, thread_id: str, principal: dict[str, str | None]) -> AsyncIterator[RuntimeEvent]`.
- Define the target `RuntimeEvent(kind: str, payload: dict[str, Any])` shape used by the API adapter.

- [ ] **Step 1: Write failing tests** for ordinary-chat routing, Cube routing, user-only memory, and forwarding explicit streaming chunks as multiple `text_delta` events.
- [ ] **Step 2: Run `conda run -n xxt pytest -q tests/test_agentscope_runtime.py`** and confirm failures because the new runtime does not exist.
- [ ] **Step 3: Add only the event/message type stubs needed for the tests to import.**
- [ ] **Step 4: Run the focused tests again and record the expected assertion failures.**
- [ ] **Step 5: Commit the contract tests with `git commit -m "test: define AgentScope runtime contract"`.**

### Task 2: Add AgentScope dependency and message/session primitives

**Files:**
- Modify: `pyproject.toml`
- Create: `app/agent/agentscope_messages.py`
- Create: `app/agent/session_store.py`
- Test: `tests/test_agentscope_messages.py`

**Interfaces:**
- `UserTurn(question: str, principal: dict[str, str | None])`.
- `SessionContext(messages: list[str], structured: dict[str, Any])`.
- `SessionStore.load(thread_id: str) -> SessionContext` and `SessionStore.append_user_turn(thread_id: str, turn: UserTurn) -> SessionContext`.

- [ ] **Step 1: Write tests** proving only user questions and structured context are persisted; assistant text and EvidencePack are not appended.
- [ ] **Step 2: Run the focused tests and confirm failure.**
- [ ] **Step 3: Add AgentScope dependency and implement the minimal SQLite-backed session store.**
- [ ] **Step 4: Convert `UserTurn` to/from AgentScope `Msg` without placing the assistant answer in the user-message list.**
- [ ] **Step 5: Run `conda run -n xxt pytest -q tests/test_agentscope_messages.py`.**
- [ ] **Step 6: Commit with `git commit -m "feat: add AgentScope message and session primitives"`.**

### Task 3: Implement AgentScope runtime and routing

**Files:**
- Create: `app/agent/agentscope_runtime.py`
- Modify: `app/agent/capabilities.py`
- Modify: `app/agent/router.py`
- Modify: `app/agent/team_skills.py`
- Test: `tests/test_agentscope_runtime.py`

**Interfaces:**
- `AgentScopeRuntime.run_turn(question, thread_id, principal) -> AsyncIterator[RuntimeEvent]`.
- `SkillRunner(context: SkillExecutionContext) -> Awaitable[dict[str, Any]]`.

- [ ] **Step 1: Add tests** that inject fake AgentScope model/router and fake runners, asserting `general_chat` never resolves `cube_query` and `cube_data` does.
- [ ] **Step 2: Run tests and confirm failure.**
- [ ] **Step 3: Implement the runtime with an AgentScope message, explicit route result, and runner dispatch.**
- [ ] **Step 4: Keep `CapabilityRegistry.resolve()` unchanged in behavior but replace `RunnableConfig` with a project-owned config mapping.**
- [ ] **Step 5: Emit `status` and `trace` runtime events around route and runner boundaries.**
- [ ] **Step 6: Run focused runtime and capability tests.**
- [ ] **Step 7: Commit with `git commit -m "feat: route turns through AgentScope runtime"`.**

### Task 4: Adapt ordinary chat and Cube runners

**Files:**
- Modify: `app/agent/general_chat.py`
- Modify: `app/cube/capability.py`
- Modify: `app/agent/agentscope_runtime.py`
- Test: `tests/test_general_chat.py`, `tests/test_cube_capability.py`

**Interfaces:**
- General chat produces streamed text and a final answer payload without Cube fields.
- Cube runner receives the existing state/principal contract and returns `EvidencePack`/`AnswerCard` data.

- [ ] **Step 1: Add tests** for ordinary answer streaming and Cube EvidencePack preservation using fake models and Cube clients.
- [ ] **Step 2: Run focused tests and confirm failures.**
- [ ] **Step 3: Adapt the existing runners to AgentScope message input while preserving semantic resolution and deterministic analysis.**
- [ ] **Step 4: Ensure Cube permission checks still reject missing principals.**
- [ ] **Step 5: Run all agent and Cube tests.**
- [ ] **Step 6: Commit with `git commit -m "feat: adapt chat and Cube skills to AgentScope"`.**

### Task 5: Replace LangGraph event transport with the AgentScope adapter

**Files:**
- Create: `app/agent/agentscope_events.py`
- Modify: `app/api.py`
- Test: `tests/test_api.py`

**Interfaces:**
- `RuntimeEvent(kind: Literal[...], payload: dict[str, Any])`.
- `event_to_sse(event: RuntimeEvent, run_id: str, thread_id: str) -> str`.

- [ ] **Step 1: Add API tests** for token-by-token `text_delta`, trace, evidence, visualization, completed, and failed events.
- [ ] **Step 2: Run tests and confirm failures because API still calls `astream_events`.**
- [ ] **Step 3: Implement event conversion with no `langgraph_node`, `parent_ids`, or native LangGraph payload dependency.**
- [ ] **Step 4: Change `app/api.py` to iterate `AgentScopeRuntime.run_turn()` and preserve the frontend event names.**
- [ ] **Step 5: Run API tests and `node --check app/static/app.js`.**
- [ ] **Step 6: Commit with `git commit -m "feat: stream AgentScope events through SSE"`.**

### Task 6: Remove LangGraph state and dependencies

**Files:**
- Modify: `app/state.py`
- Modify: `pyproject.toml`
- Delete: `app/agent/graph.py`
- Delete: `app/agent/orchestrator.py`
- Delete: `app/agent/subgraphs/`
- Modify: tests importing deleted modules

- [ ] **Step 1: Run `rg -n "langgraph|langchain|StateGraph|RunnableConfig|astream_events" app tests pyproject.toml` and record all remaining references.**
- [ ] **Step 2: Migrate state imports and tests to `SessionContext`/AgentScope runtime.**
- [ ] **Step 3: Delete the obsolete LangGraph modules only after imports are gone.**
- [ ] **Step 4: Remove LangGraph/LangChain dependencies and retain only dependencies required by AgentScope and the existing LLM adapter.**
- [ ] **Step 5: Run the full test suite and confirm no runtime references remain.**
- [ ] **Step 6: Commit with `git commit -m "refactor: remove LangGraph orchestration"`.**

### Task 7: Verify end-to-end behavior and update documentation

**Files:**
- Modify: `README.md`
- Add/modify: `tests/evals/` fixtures if needed

- [ ] **Step 1: Start the local dependencies and API using the documented conda environment.**
- [ ] **Step 2: Run a real ordinary question and verify no Cube request occurs.**
- [ ] **Step 3: Run a real Cube question and verify Semantic Model → Query → Validator → Executor → EvidencePack output.**
- [ ] **Step 4: Verify a follow-up question reuses structured user context but not the previous AI answer.**
- [ ] **Step 5: Run `conda run -n xxt pytest -q`, `conda run -n xxt ruff check .`, `node --check app/static/app.js`, and `git diff --check`.**
- [ ] **Step 6: Update README architecture, SSE examples, memory rules, and exact run commands.**
- [ ] **Step 7: Commit with `git commit -m "docs: document AgentScope runtime"`.**

### Task 8: Final branch review

- [ ] **Step 1: Review `git diff main...HEAD` and ensure only the approved migration scope changed.**
- [ ] **Step 2: Check that secrets, local databases, `.idea/`, and unrelated untracked files are not staged.**
- [ ] **Step 3: Run the complete verification commands one final time.**
- [ ] **Step 4: Report changed files, test evidence, and remaining risks; do not push until explicitly requested.**
