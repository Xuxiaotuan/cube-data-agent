# Cube Data Agent POC

Python + LangGraph + DeepSeek Flash + Cube + PostgreSQL。

这是一个“Cube 作为唯一数据入口”的 LangGraph Data Agent POC：LLM 负责理解问题和生成结构化计划，LangGraph 负责状态与流程，Cube 负责语义模型、查询校验和数据访问。

Skill 由 `skills/catalog.yaml` 驱动。启动时会加载每个 Skill 的允许 View、支持的 Intent、默认指标/时间维度、最大分析维度和分析模式；LangGraph 路由和计划校验都使用这份 Registry，而不是只依赖硬编码分支。超过 Skill 约束的计划会在 Cube 查询前被拦截。

Cube Semantic Model 中的 `meta.ai_context` 现在也会进入 DeepSeek 的规划上下文，包含指标定义、同义词、使用/禁用场景、过滤条件、默认维度和业务注意事项；程序仍会用 SemanticCatalog 和 Cube Validator 做最终硬校验。

## Local setup

```bash
conda activate xxt
python -m pip install -e '.[dev]'
docker compose up -d
pytest
```

The local secret belongs in `.env`; copy `.env.example` when setting up a new machine.

## Planned commands

```bash
docker compose logs -f cube
python -m app.cli smoke
uvicorn app.api:app --reload
```

The first runnable vertical slice is a sales query through Cube's REST API. The agent never connects to PostgreSQL directly.

## 当前架构

![Cube Data Agent 当前架构](docs/assets/cube-data-agent-当前架构.png)

架构核心链路：

```text
用户问题 → FastAPI/SSE → LangGraph State

SSE 使用 LangGraph 原生 `graph.astream_events(..., version="v2")`：服务端不再手工伪造
`planning/querying/analyzing/answering` 节点事件，而是直接转发 `on_chain_*`、
`on_chat_model_*` 等事件。每条 `langgraph` SSE 的 `data` 保留原生事件名、节点名、
`run_id`、`parent_ids`、metadata 和 data；流末尾追加 `completed`（或 `clarification`）
作为前端消费结果的稳定终止事件。

当前 P0 结果链路也已配置驱动：`EvidencePack.result_sets` 保留完整聚合结果集；根因分析
从 Skill recipe 读取 breakdown，并对当前期与上期成员取并集后计算贡献度，执行
`top_k`、`min_abs_contribution` 和 `cumulative_coverage`。

Skill Runtime 使用 `executor_type` Dispatcher：普通查询使用 `generic_query`，根因分析
使用 `driver_decomposition`。新增使用已有执行器的 Skill 只需更新 `skills/catalog.yaml`，
不需要在 LangGraph 主图增加新的 Skill 分支；每个 Skill 同时记录版本号。

P2 已将 Cube `/meta` 中的 `ai_context` 构建为 `SemanticIndex`，成员解析优先使用
canonical Member ID 和 Cube 别名。LangGraph checkpoint 同时保存 canonical `SemanticFrame`
（例如 `sales.net_revenue`、`sales.region`），而 `semantic_context` 继续作为兼容投影。
Skill 的 `SKILL.md` 会进入 Planner/Answerer 上下文，`analysis_patterns.yaml` 会参与默认
指标、维度和粒度编译。

P3 生产治理已启用：生产环境缺少 `x-role` 会拒绝请求；AuditStore 记录完整 Query Bundle、
Result Hash、Evidence References 和追加式 Run Event；Validator 会校验时间维度、排序成员
和 Cube 禁止维度；FastAPI lifespan 复用共享 Cube HTTP Client，根因 Query Bundle 使用有界并发。
       → 多轮操作与问题理解 → Skill 路由
       → CubeTools → Cube API → PostgreSQL
       → Executor Registry → EvidencePack → 中文回答
```

## LangGraph 流程图

![LangGraph Data Agent 流程图](docs/assets/cube-data-agent-langgraph-流程图.png)

矢量图：[当前架构 SVG](docs/assets/cube-data-agent-当前架构.svg) · [LangGraph 流程 SVG](docs/assets/cube-data-agent-langgraph-流程图.svg)

## 真实对话示例

以下示例是在 `conda activate xxt` 环境中，使用真实 DeepSeek、运行中的 Cube API 和 PostgreSQL 执行得到的，不是 Fake LLM 或模拟结果。优化后的 4 个场景均已重新运行通过。

### 示例 1：查询销售额

实际请求路径：

```text
POST http://localhost:8000/threads/demo-sales/messages
```

请求体：

```json
{"question":"查询2026年7月销售额"}
```

内部 LangGraph 路径：

```text
classify_turn → understand_question → apply_turn_operation
→ select_skill → resolve_members → compile_and_validate
→ CubeTools.execute_cube_query → ExecutorRegistry.generic_query → EvidencePack → compose_answer
```

用户：

> 查询 2026 年 7 月销售额

LangGraph 路由：

```text
Skill: sales_analytics
Intent: metric_lookup
Cube Query: 1 条
Measure: sales.net_revenue
时间: 2026-07-01 ~ 2026-07-31
```

真实结果：

```text
2026 年 7 月销售额：576508.00 元
```

### 示例 2：查询库存

实际请求路径：

```text
POST http://localhost:8000/threads/demo-inventory/messages
```

请求体：

```json
{"question":"查询2026年7月可用库存"}
```

内部 LangGraph 路径：

```text
classify_turn → understand_question → apply_turn_operation
→ select_skill(inventory_analytics) → resolve_members → compile_and_validate
→ CubeTools.execute_cube_query → ExecutorRegistry.generic_query → EvidencePack → compose_answer
```

用户：

> 查询 2026 年 7 月可用库存

LangGraph 路由：

```text
Skill: inventory_analytics
Intent: metric_lookup
Cube Query: 1 条
Measure: inventory.stock_available
```

真实结果：

```text
2026 年 7 月可用库存：53152
```

### 示例 3：多轮替换区域

两轮请求使用同一个 `thread_id=demo-followup`，因此第二轮可以继承第一轮的时间和指标。

第 1 次请求：

```text
POST http://localhost:8000/threads/demo-followup/messages
{"question":"查询2026年7月销售额"}
```

第 2 次请求：

```text
POST http://localhost:8000/threads/demo-followup/messages
{"question":"换成华东看看"}
```

第二轮内部 LangGraph 路径：

```text
classify_turn(replace_filter) → understand_question → apply_turn_operation
→ select_skill → resolve_members → compile_and_validate
→ CubeTools.execute_cube_query → ExecutorRegistry.generic_query → EvidencePack → compose_answer
```

第一轮：

> 查询 2026 年 7 月销售额

第二轮：

> 换成华东看看

LangGraph 状态变化：

```text
TurnOperation: replace_filter
Filter: sales.region = 华东
```

真实结果：

```text
华东区域 2026 年 7 月销售额：146744.00 元
```

### 示例 4：根因分析与事实纠错

实际请求路径：

```text
POST http://localhost:8000/threads/demo-root-cause/messages
```

请求体：

```json
{"question":"2026年7月销售额为什么比6月低？"}
```

内部 LangGraph 路径：

```text
classify_turn → understand_question → apply_turn_operation
→ select_skill(root_cause_analysis) → resolve_members → compile_and_validate
→ CubeTools.execute_cube_query × 6 → root_cause_analysis
→ ExecutorRegistry.driver_decomposition → EvidencePack → compose_answer
```

用户：

> 2026 年 7 月销售额为什么比 6 月低？

LangGraph 路由：

```text
Skill: root_cause_analysis
Intent: root_cause
Cube Query: 6 条
```

真实确定性计算：

```text
7 月销售额：576508.00
6 月销售额：554400.00
环比变化：+3.99%
```

因此 Agent 没有顺着问题假设编造“下降原因”，而是返回：实际数据表明 7 月比 6 月高 3.99%。

更多组件说明、Query 结构、权限边界和完整真实对话记录见：[完整技术方案与真实对话示例](docs/data-agent-cube-poc-技术方案.md)。

## Local services

| Service | Address | Purpose |
|---|---|---|
| PostgreSQL | `localhost:5432` | Source data |
| Cube API | `localhost:4000` | Semantic REST API |
| Cube Store | Docker-only | Production-mode Cube cache/queue |

## Role-based smoke test

In development, the API defaults to an admin principal. Production requires an explicit `x-role`.
To test the regional row filter, use ASCII region aliases:

```bash
curl -N -H 'x-role: regional_manager' -H 'x-region: south' \
  -H 'Content-Type: application/json' \
  -d '{"question":"按区域查询2026年7月销售额"}' \
  http://localhost:8000/threads/demo/messages
```

`south`, `east`, `north`, and `west` map to 华南、华东、华北和西部.
