# Cube Data Agent POC

Python + LangGraph + DeepSeek Flash + Cube + PostgreSQL。

这是一个“Cube 作为唯一数据入口”的 LangGraph Data Agent POC。先看三张图，再看下面的启动命令和真实对话：

![总体架构](docs/assets/cube-data-agent-readme-overview.png)

![一次请求的 LangGraph 流程](docs/assets/cube-data-agent-readme-request-flow.png)

![P0–P3 演进与边界分工](docs/assets/cube-data-agent-readme-roadmap.png)

| 组件 | 只负责什么 | 不负责什么 |
|---|---|---|
| DeepSeek Flash | 理解问题、提出结构化计划、生成中文回答 | 不直接查 PostgreSQL，不绕过校验 |
| LangGraph | 状态、路由、节点流程、原生 SSE 事件 | 不承载业务数据 |
| Skill / SemanticIndex | 业务约束、canonical member、`ai_context` | 不执行 SQL |
| Python Runtime | Validator、ExecutorRegistry、EvidencePack、Audit | 不替代 Cube 语义层 |
| Cube | Semantic Model、查询 API、数据访问 | 不接收未校验的任意查询 |
| PostgreSQL | 业务事实数据 | 不被 Agent 直接连接 |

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

详细架构图见上方“总体架构”；原始大图和矢量版本仍保留在 `docs/assets/`，方便下载到设计文档。

关键实现只保留三条原则：

- SSE 使用 LangGraph 原生 `graph.astream_events(..., version="v2")`，服务端只转发事件并追加稳定终止事件。
- Skill 通过 `executor_type` 选择 `generic_query` 或 `driver_decomposition`，新增同类 Skill 不改主图。
- 任何计划都必须经过 Skill 约束、SemanticIndex 和 Validator，才能由 CubeTools 触达 Cube。

当前边界：EvidencePack 支持 Query、Result 和确定性计算结果的基础回放，不等同于逐句 Claim/Decision Provenance；原生 LangGraph SSE 是 POC 阶段的实验性对外协议；`x-role` / `x-region` 仅用于开发和演示护栏，不是正式身份认证；Skill Runtime 当前支持已有业务域和已有 Executor 的配置扩展，不定位为通用插件平台。

## LangGraph 流程图

![LangGraph Data Agent 流程图](docs/assets/cube-data-agent-langgraph-流程图.png)

矢量图：[总体架构 SVG](docs/assets/cube-data-agent-readme-overview.svg) · [请求流程 SVG](docs/assets/cube-data-agent-readme-request-flow.svg) · [P0–P3 演进 SVG](docs/assets/cube-data-agent-readme-roadmap.svg)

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

In development, the API defaults to an admin principal. Outside development, an explicit `x-role` is required as a misuse guard; it is not a substitute for OIDC/JWT authentication.
To test the regional row filter, use ASCII region aliases:

```bash
curl -N -H 'x-role: regional_manager' -H 'x-region: south' \
  -H 'Content-Type: application/json' \
  -d '{"question":"按区域查询2026年7月销售额"}' \
  http://localhost:8000/threads/demo/messages
```

`south`, `east`, `north`, and `west` map to 华南、华东、华北和西部.
