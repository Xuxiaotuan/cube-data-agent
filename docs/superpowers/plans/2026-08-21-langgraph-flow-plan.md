# LangGraph Data Agent 流程增强计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox syntax for tracking.

**Goal:** 在不改动现有 Cube、PostgreSQL、Docker 和权限实现的前提下，把 LangGraph 主流程提升为可解释、可恢复、可测试的业务分析 Agent。

**Architecture:** Cube 作为稳定的数据工具层，只暴露元数据、成员搜索、查询校验和执行能力。LangGraph 负责问题理解、意图路由、澄清、多轮状态、Skill 子流程、证据汇总和回答生成；LLM 只输出结构化计划，不直接生成 SQL 或访问数据库。

**Tech Stack:** Python / LangGraph / LangChain structured output / Pydantic / FastAPI SSE / 现有 Cube Adapter / pytest。

**Scope Boundary:** 本计划不修改 docker-compose.yml、Cube 模型、PostgreSQL 初始化数据、JWT 实现、CubeStore 拓扑或现有 .env。

## 现有流程基线

用户问题 → 理解问题 AnalysisPlan → 选择 Skill → 解析成员与时间 → 编译/校验 Cube Query → 执行 Cube → 确定性分析 → 生成中文回答

## Task 1：稳定 LangGraph State Contract

**Files:** app/state.py、app/cube/contracts.py、app/agent/graph.py、tests/test_state_contract.py

- 将图状态拆成明确字段：question、conversation_context、analysis_plan、selected_skill、resolved_plan、cube_queries、raw_results、evidence_pack、answer、clarification、error。
- 使用 Pydantic 约束节点输入和输出，禁止通过隐式字典字段传递关键状态。
- 为每个节点定义单向职责，只读取上游字段，只写自己负责的字段。
- 保持现有 ainvoke question API 兼容。
- 验收：字段缺失、错误类型和非法阶段转换都有测试，原有 15 个测试继续通过。

## Task 2：改成显式路由图

**Files:** app/agent/graph.py、tests/test_graph_routing.py

- 明确节点：understand、clarify、select_skill、resolve_members、compile_query、execute_cube、analyze、compose_answer。
- 缺少时间范围进入 clarify；销售、库存、根因分别进入对应 Skill；非数据问题进入 unsupported。
- 将错误路径和澄清路径作为条件边，避免在节点内部隐藏大量分支。
- 验收：每类问题都能断言实际经过的节点序列；澄清和 unsupported 测试不依赖 Cube。

## Task 3：引入多轮操作分类

**Files:** app/cube/contracts.py、app/agent/graph.py、app/agent/turn_operations.py、tests/test_turn_operations.py

- 将追问分类为 new_query、replace_filter、extend_filter、drilldown、reset、clarify。
- 支持“换成华东”“再按渠道拆分”“继续看库存”“为什么下降”等结构化操作。
- 只修改操作指定的上下文层，其余指标、时间和 Skill 保持继承。
- 冲突操作进入澄清，不静默覆盖上下文。
- 验收：覆盖区域替换、维度追加、业务域切换、归因和重置，并能断言状态 diff。

## Task 4：把三个 Skill 改成 LangGraph 子图

**Files:** app/agent/subgraphs/sales.py、app/agent/subgraphs/inventory.py、app/agent/subgraphs/root_cause.py、app/agent/graph.py、tests/test_subgraphs.py

- 子图输入为 ResolvedPlan 和 CubeTools，输出为 AnalysisResult，至少包含 facts、calculations、evidence、warnings。
- 销售子图负责指标、趋势、区域/渠道/品类拆分。
- 库存子图负责可用库存、在库/预留库存和时间快照。
- 根因子图负责当前期/对比期总量、品类、渠道六组查询和贡献度分析。
- 主图只负责路由，业务计算移入子图。
- 验收：三个子图可以单独 ainvoke；根因子图仍生成六组证据查询。

## Task 5：强化 Cube 工具边界

**Files:** app/cube/tools.py、app/agent/graph.py、tests/test_tool_boundary.py

- 工具分为 get_meta、search_members、validate_query、execute_query。
- 图节点只能通过工具接口访问 Cube，不允许直接构造 HTTP 请求。
- 工具结果增加 tool_call_id、耗时、查询摘要和错误类型。
- 工具失败区分可重试、需澄清、无数据和不可恢复。
- 验收：测试证明 Agent 没有数据库连接或 SQL 执行入口，错误能路由到正确节点。

## Task 6：建立证据优先的回答节点

**Files:** app/analysis/calculations.py、app/analysis/root_cause.py、app/agent/graph.py、tests/test_evidence_answer.py

- 统一 EvidencePack：查询意图、Query 摘要、返回行数、关键数值、计算公式、时间范围。
- 回答节点只能引用 EvidencePack，不能重新推断未查询的数字。
- 区分事实、计算结果、相关因素和无法判断；证据不足时禁止确定性根因措辞。
- 无数据时输出原因和下一步。
- 验收：成功答案都能回放到证据，数字与 Cube 返回一致。

## Task 7：完善 LangGraph 流式事件

**Files:** app/api.py、app/agent/graph.py、tests/test_graph_events.py

- 统一事件：planning、clarifying、tool_call、analyzing、answering、completed、failed。
- 每个事件包含 run_id、thread_id、node、timestamp 和非敏感摘要。
- 不发送 API key、JWT、完整敏感过滤器和原始凭据。
- 验收：单轮、多轮、澄清、工具失败和根因分析都有完整事件序列。

## Task 8：建立 LangGraph 专项评测集

**Files:** tests/evals/langgraph_cases.yaml、tests/evals/test_routing_eval.py、tests/evals/test_state_eval.py、tests/evals/test_evidence_eval.py、README.md

- 覆盖销售、库存、趋势、拆分、根因、非数据问题、区域替换、维度追加、业务域切换、重置、缺少日期澄清。
- 默认使用 deterministic planner；真实 DeepSeek 评测单独运行，不让 CI 依赖线上 key。
- 门槛：Skill 路由 ≥90%、View/Measure 选择 ≥90%、未知输入拦截 100%、证据完整率 100%。

## Task 9：Human-in-the-loop（第二优先级）

**Files:** app/agent/graph.py、app/api.py、tests/test_human_review.py

- 对根因结论、跨区域请求和异常大范围查询提供可选人工确认点。
- 使用 LangGraph interrupt/resume 保存待确认状态。
- 验收：同一 thread_id 可恢复；拒绝确认不会执行 Cube 查询；批准后只执行已校验 Query。

## 不在本阶段修改

- Cube 模型、PostgreSQL 表结构、Docker Compose、JWT、CubeStore、预聚合和 .env。
- 直接 SQL Agent、向量数据库和多 Agent Supervisor。

## 执行顺序

Task 1 State Contract → Task 2 显式路由 → Task 3 多轮操作 → Task 4 Skill 子图 → Task 5 工具边界 → Task 6 Evidence-first Answer → Task 7 SSE 事件 → Task 8 评测 → Task 9 Human-in-the-loop

**Recommended first milestone:** 先完成 Task 1–4。完成后，LangGraph 将具备清晰状态、显式路由、多轮操作和可独立测试的三个业务子图；Cube 只作为稳定执行工具保持不变。
