# Team Skill Orchestrator Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将当前 Cube Data Agent 封装为团队 Skill Orchestrator 中的 `cube_data_skill`，并支持不使用 Cube 的通用 Skill。

**Architecture:** 增加一个薄的顶层 LangGraph Router，先选择 Skill，再加载 Skill 专属上下文和工具。现有 Cube 流程保留为 Cube Data Skill；`AnalysisPlan`、`SemanticFrame`、Cube Validator 和 EvidencePack 只属于该 Skill，不上移为所有对话的公共合同。

**Tech Stack:** Python 3.12、LangGraph、FastAPI/SSE、Pydantic、Cube REST、现有 Skill Registry、pytest、Ruff。

**Spec:** `docs/team-skill-orchestrator-design.md`

## Global Constraints

- Cube 只作为 `cube_data_skill` 的数据入口，不作为所有 Skill 的强制前置步骤。
- 非 Cube Skill 不加载 Cube `/meta`、SemanticIndex、Cube Validator 或 Cube Client。
- 保留现有 Cube 查询、根因分析、EvidencePack、审计和原生 LangGraph SSE 行为。
- 不新增 Claim/Decision Trace、Public Event Adapter、OIDC/JWT、图数据库或向量数据库。
- 每个任务先写失败测试，再写最小实现；每个任务独立运行相关测试。

---

### Task 1: 建立通用路由与团队 Skill 合同

**Files:**
- Create: `app/agent/team_skills.py`
- Create: `skills/team_catalog.yaml`
- Modify: `app/state.py`
- Create: `app/agent/router.py`
- Test: `tests/test_skill_router.py`

**Interfaces:**
- `TeamSkillDefinition` fields: `name`, `description`, `runner`, `capabilities`, `input_schema`, `output_type`
- `TeamSkillRegistry.from_file(path: str | Path = "skills/team_catalog.yaml") -> TeamSkillRegistry`
- `RouteDecision(BaseModel)`，字段为 `route_type`, `skill_name`, `confidence`, `reason`
- `SkillRouter.route(question: str, context: dict[str, Any], registry: TeamSkillRegistry) -> RouteDecision`

- [ ] **Step 1: Write failing tests**

```python
def test_router_selects_cube_data_for_metric_question():
    router = SkillRouter(
        classifier=FakeClassifier({"查询2026年7月销售额": "cube_data"}),
        registry=fixture_team_skill_registry(),
    )
    decision = router.route("查询2026年7月销售额", {})
    assert decision.skill_name == "cube_data"


def test_router_selects_general_chat_without_cube_capability():
    router = SkillRouter(
        classifier=FakeClassifier({"帮我写一封请假邮件": "general_chat"}),
        registry=fixture_team_skill_registry(),
    )
    decision = router.route("帮我写一封请假邮件", {})
    assert decision.skill_name == "general_chat"
```

- [ ] **Step 2: Run tests and verify the expected failure**

Run: `conda run -n xxt pytest -q tests/test_skill_router.py`

Expected: FAIL because `RouteDecision` and `SkillRouter` do not exist.

- [ ] **Step 3: Implement the smallest router and manifest fields**

Use a structured classifier with only the team registry descriptions and capabilities in its prompt. Do not pass Cube metadata to the router. Keep a deterministic test classifier injection so tests do not call DeepSeek.

- [ ] **Step 4: Run targeted tests**

Run: `conda run -n xxt pytest -q tests/test_skill_router.py`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add app/agent/team_skills.py skills/team_catalog.yaml app/state.py app/agent/router.py tests/test_skill_router.py
git commit -m "feat: add generic skill routing contract"
```

### Task 2: 将现有 Cube 流程封装为 cube_data_skill

**Files:**
- Modify: `app/agent/graph.py`
- Modify: `app/cli.py`
- Modify: `app/api.py`
- Modify: `skills/team_catalog.yaml`
- Test: `tests/test_agent_graph.py`
- Test: `tests/test_api.py`

**Interfaces:**
- `build_cube_data_graph(llm, cube_client, catalog, allowed_views, planner, checkpointer, answerer, skill_registry, executor_registry, max_query_concurrency) -> CompiledStateGraph` 保留现有 Cube Data Agent 参数和行为。
- `build_sales_graph(llm, cube_client, catalog, allowed_views, planner, checkpointer, answerer, skill_registry, executor_registry, max_query_concurrency) -> CompiledStateGraph` 暂时保留为兼容别名，内部按同名参数调用 `build_cube_data_graph`。
- `cube_data` 作为顶层路由使用的 Skill 名称，映射到现有销售、库存和根因 Skill Registry。

- [ ] **Step 1: Write failing compatibility tests**

```python
def test_cube_data_graph_keeps_existing_sales_query_path():
    result = invoke_cube_data_graph("查询2026年7月销售额")
    assert result["cube_query"]["measures"] == ["sales.net_revenue"]


def test_build_sales_graph_remains_compatible():
    assert build_sales_graph is not None
```

- [ ] **Step 2: Run targeted tests and record the baseline**

Run: `conda run -n xxt pytest -q tests/test_agent_graph.py tests/test_api.py`

Expected: existing tests pass before the rename/refactor.

- [ ] **Step 3: Rename the primary builder and add the compatibility alias**

Move only the public builder name and keep all Cube-specific nodes in the same module. Do not move `AnalysisPlan` or `SemanticFrame` into top-level state.

- [ ] **Step 4: Run targeted tests**

Run: `conda run -n xxt pytest -q tests/test_agent_graph.py tests/test_api.py`

Expected: PASS with unchanged Cube query behavior.

- [ ] **Step 5: Commit**

```bash
git add app/agent/graph.py app/cli.py app/api.py skills/team_catalog.yaml tests/test_agent_graph.py tests/test_api.py
git commit -m "refactor: package cube flow as cube data skill"
```

### Task 3: 增加顶层 LangGraph Orchestrator 分支

**Files:**
- Create: `app/agent/orchestrator.py`
- Modify: `app/api.py`
- Modify: `app/state.py`
- Test: `tests/test_orchestrator.py`
- Test: `tests/test_api.py`

**Interfaces:**
- `build_team_orchestrator(router: SkillRouter, cube_graph: CompiledStateGraph, skill_runners: dict[str, SkillRunner]) -> CompiledStateGraph`
- `SkillRunner = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]`
- `general_chat_skill` 只接收问题和通用对话上下文，不接收 Cube Catalog。

- [ ] **Step 1: Write failing branch-isolation tests**

```python
async def test_general_chat_branch_does_not_call_cube():
    result = await invoke_orchestrator("帮我写一封请假邮件")
    assert result["selected_skill"] == "general_chat"
    assert cube_client.calls == []


async def test_cube_question_enters_existing_cube_graph():
    result = await invoke_orchestrator("查询2026年7月销售额")
    assert result["selected_skill"] == "cube_data"
    assert cube_client.calls
```

- [ ] **Step 2: Run tests and verify branch-isolation failures**

Run: `conda run -n xxt pytest -q tests/test_orchestrator.py`

Expected: FAIL because the top-level orchestrator and branch dispatch do not exist.

- [ ] **Step 3: Implement the thin router/dispatch graph**

The dispatch node must select a registered runner by `skill_name`. It must reject unknown Skills and must not construct `CubeTools` for the `general_chat` runner.

- [ ] **Step 4: Run targeted tests**

Run: `conda run -n xxt pytest -q tests/test_orchestrator.py tests/test_api.py`

Expected: PASS; general chat has zero Cube calls and data questions retain the existing path.

- [ ] **Step 5: Commit**

```bash
git add app/agent/orchestrator.py app/api.py app/state.py tests/test_orchestrator.py tests/test_api.py
git commit -m "feat: route team skills before cube data flow"
```

### Task 4: 增加最小 general_chat_skill

**Files:**
- Create: `skills/general_chat/SKILL.md`
- Modify: `skills/team_catalog.yaml`
- Modify: `app/agent/team_skills.py`
- Test: `tests/test_team_skill_registry.py`
- Test: `tests/test_orchestrator.py`

**Interfaces:**
- Team Skill manifest: `name=general_chat`, `runner=general_chat`, `capabilities=[]`, `input_schema=ChatRequest`, `output_type=ChatResponse`。
- Runner calls the existing general LLM with a generic system prompt; it does not import Cube modules.

- [ ] **Step 1: Write failing registry and execution tests**

```python
def test_general_chat_manifest_declares_no_cube_capability():
    skill = TeamSkillRegistry.from_file().get("general_chat")
    assert "cube_query" not in skill.capabilities


async def test_general_chat_returns_answer_without_cube_context():
    result = await invoke_orchestrator("你好")
    assert result["answer"]
```

- [ ] **Step 2: Run targeted tests and verify failure**

Run: `conda run -n xxt pytest -q tests/test_team_skill_registry.py tests/test_orchestrator.py`

Expected: FAIL because the manifest and runner do not exist.

- [ ] **Step 3: Add the manifest and minimal runner**

Use the same LLM dependency already configured for the project. Do not add a new model provider or memory system.

- [ ] **Step 4: Run targeted tests**

Run: `conda run -n xxt pytest -q tests/test_team_skill_registry.py tests/test_orchestrator.py`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add skills/general_chat skills/team_catalog.yaml app/agent/team_skills.py tests/test_team_skill_registry.py tests/test_orchestrator.py
git commit -m "feat: add cube-free general chat skill"
```

### Task 5: 更新 README、架构图和技术方案

**Files:**
- Modify: `README.md`
- Modify: `docs/data-agent-cube-poc-技术方案.md`
- Modify: `docs/assets/generate_readme_diagrams.py`
- Regenerate: `docs/assets/cube-data-agent-readme-overview.svg/png`
- Regenerate: `docs/assets/cube-data-agent-readme-request-flow.svg/png`
- Regenerate: `docs/assets/cube-data-agent-readme-roadmap.svg/png`

- [ ] **Step 1: Replace the global Cube wording**

Change “Cube 是唯一数据入口” to “Cube 是 Cube 数据域的唯一数据入口；LangGraph 是团队 Skill 的统一编排入口”。

- [ ] **Step 2: Add the team Skill flow diagram**

Show `用户 → Skill Router → Cube Data Skill / General Chat Skill / Other Team Skills`; show Cube only below `Cube Data Skill`.

- [ ] **Step 3: Add a concrete routing example**

Document both:

```text
查询销售额 → cube_data → Cube Semantic Model
写请假邮件 → general_chat → LLM
```

- [ ] **Step 4: Document the boundary**

State that `AnalysisPlan`, `SemanticFrame`, `CubeQuery` and `EvidencePack` are Cube Data Skill contracts, not universal conversation contracts.

- [ ] **Step 5: Validate docs and regenerate assets**

Run: `python3 docs/assets/generate_readme_diagrams.py && for f in docs/assets/cube-data-agent-readme-{overview,request-flow,roadmap}.svg; do rsvg-convert -z 2 "$f" -o "${f%.svg}.png"; done && git diff --check`

- [ ] **Step 6: Commit**

```bash
git add README.md docs/data-agent-cube-poc-技术方案.md docs/assets
git commit -m "docs: explain team skill orchestrator boundaries"
```

### Task 6: 全量回归和范围验收

**Files:**
- Test: `tests/`
- Check: `README.md`, `docs/data-agent-cube-poc-技术方案.md`

- [ ] **Step 1: Run the full verification suite**

Run: `conda run -n xxt pytest -q && conda run -n xxt ruff check . && git diff --check`

Expected: all tests pass, Ruff passes, and there are no whitespace errors.

- [ ] **Step 2: Run the Cube smoke path**

Run with Docker services and configured `.env`: `conda run -n xxt python -m app.cli smoke`

Expected: existing sales/Cube smoke remains successful.

- [ ] **Step 3: Manually verify the two routing boundaries**

Verify that a data question emits Cube-related events and a general chat question emits no Cube query event.

- [ ] **Step 4: Commit the final verification record**

```bash
git status --short
git log -1 --oneline
```
