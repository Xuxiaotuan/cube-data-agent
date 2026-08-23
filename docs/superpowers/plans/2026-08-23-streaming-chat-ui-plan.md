# Streaming Chat UI Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Stream text, charts, status, and clickable evidence into a minimal local web chat without replacing native LangGraph events.

**Architecture:** The backend keeps `graph.astream_events(version="v2")` as the transport source and adds typed presentation events for the UI. `AnswerCard`, `VisualizationSpec`, and `EvidenceReference` are derived from the existing `EvidencePack`; the UI is static HTML/CSS/JS served by FastAPI and consumes POST SSE with `fetch` streaming.

**Tech Stack:** FastAPI, LangGraph SSE, Python dataclasses/Pydantic, vanilla HTML/CSS/JavaScript, SVG chart rendering.

**Spec:** User requirement for parallel presentation and a local conversation webpage.

## Global Constraints

- Do not add multi-Skill DAG or `OrchestrationPlan` in this change.
- Preserve native `astream_events(version="v2")` events.
- Do not introduce React, Node, CDN dependencies, or model-generated images.
- Source clicks must resolve to existing `EvidencePack` query/result data.

### Task 1: Presentation contracts

**Files:**
- Create: `app/presentation.py`
- Modify: `app/state.py`
- Test: `tests/test_presentation.py`

- [ ] Define `EvidenceReference`, `MetricValue`, `VisualizationSpec`, and `AnswerCard`.
- [ ] Build an answer card from `EvidencePack` and deterministic analysis output.
- [ ] Ensure every metric and chart carries a `source_ref`.

### Task 2: Business SSE events

**Files:**
- Modify: `app/api.py`, `app/agent/graph.py`
- Test: `tests/test_api.py`, `tests/test_agent_graph.py`

- [ ] Emit status/evidence/visualization/text_delta events alongside native `langgraph` events.
- [ ] Emit a structured `answer_card` in the completed event.
- [ ] Keep non-Cube Skill responses valid without evidence or visualization events.

### Task 3: Local chat webpage

**Files:**
- Create: `app/static/index.html`
- Create: `app/static/app.js`
- Create: `app/static/styles.css`
- Modify: `app/api.py`

- [ ] Mount `/static` and serve `/` from FastAPI.
- [ ] Stream POST SSE with `fetch` and render status, text, chart, and errors incrementally.
- [ ] Make metric values and chart points clickable to open source details.

### Task 4: Verification and documentation

**Files:**
- Modify: `README.md`, `docs/data-agent-cube-poc-技术方案.md`
- Test: full suite and smoke

- [ ] Document `http://localhost:8000/` as the conversation entry point.
- [ ] Add a reproducible local web startup command.
- [ ] Run pytest, Ruff, diff check, and CLI smoke.

