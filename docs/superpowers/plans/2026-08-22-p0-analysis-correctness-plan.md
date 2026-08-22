# P0 Analysis Correctness Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Make configured Cube/LangGraph analysis produce complete multi-row evidence and configuration-driven root-cause results.

**Architecture:** Keep the existing LangGraph graph and Cube-only data boundary. Add typed result-set evidence, pass root-cause query metadata into deterministic analysis, and make breakdown selection/thresholds come from the Skill recipe rather than hard-coded dimension names.

**Tech Stack:** Python 3.12, Pydantic 2, LangGraph, pytest, Cube REST API.

**Spec:** User-approved assessment in `pasted-text.txt` (P0 correctness section).

## Global Constraints

- Do not add Semantica or new runtime dependencies.
- Do not expose or commit `.env` or DeepSeek credentials.
- Preserve the existing `evidence` API field for compatibility while making `EvidencePack` complete.
- Cube remains the only data access entry point.

### Task 1: Expand evidence contracts for complete result sets

**Files:**
- Modify: `app/cube/contracts.py`
- Modify: `app/agent/graph.py`
- Test: `tests/test_evidence_pack.py`

- [x] Add `ResultEvidence` with query id, purpose, columns, rows, and row count.
- [x] Add `result_sets` to `EvidencePack`.
- [x] Write a failing test proving a four-row breakdown remains visible in the pack.
- [x] Build the result-set evidence from ordinary query results without removing legacy `evidence`.
- [x] Run the focused test, then the full suite.

### Task 2: Make root-cause analysis use query metadata and member union

**Files:**
- Modify: `app/analysis/root_cause.py`
- Modify: `app/agent/graph.py`
- Modify: `skills/root_cause_analysis/decomposition_rules.yaml`
- Test: `tests/test_root_cause_analysis.py`

- [x] Add a typed query specification carrying breakdown id/member and period.
- [x] Generate root-cause query specs from configured breakdowns.
- [x] Write failing tests for a configured `sales.region` breakdown and an upper-period-only member.
- [x] Analyze the union of current and previous members.
- [x] Apply explicit driver selection settings (`top_k`, `min_abs_contribution`, `cumulative_coverage`).
- [x] Run focused and full tests.

### Task 3: Feed complete evidence to the answerer and document the contract

**Files:**
- Modify: `app/agent/graph.py`
- Modify: `README.md`
- Modify: `docs/data-agent-cube-poc-技术方案.md`
- Test: `tests/test_agent_graph.py`

- [x] Write a failing test that verifies the answerer receives all breakdown rows.
- [x] Pass `EvidencePack.result_sets` and calculations to the answerer.
- [x] Document the P0 evidence and root-cause behavior.
- [x] Run tests, Ruff, and `git diff --check`.

### Task 4: Verify the real vertical slice

- [x] Run the full test suite in conda environment `xxt`.
- [x] Run Ruff.
- [x] Run the Cube/PostgreSQL smoke query.
- [x] Run a real root-cause request with the configured recipe.
- [x] Scan staged changes for secrets.
- [x] Commit only the implementation, tests, plan, and documentation changed for this task.
