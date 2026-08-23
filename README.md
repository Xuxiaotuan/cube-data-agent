# Cube Data Agent POC

Python + LangGraph + DeepSeek Flash + Cube + PostgreSQL。

这是一个“LangGraph 统一编排团队 Skill”的 Data Agent POC。Cube 只作为 `cube_data` Skill 的数据入口。先看三张图，再看下面的启动命令和真实对话：

![总体架构](docs/assets/cube-data-agent-readme-overview.png)

![一次请求的 LangGraph 流程](docs/assets/cube-data-agent-readme-request-flow.png)

![P0–P3 演进与边界分工](docs/assets/cube-data-agent-readme-roadmap.png)

| 组件 | 只负责什么 | 不负责什么 |
|---|---|---|
| DeepSeek Flash | 理解问题、提出结构化计划、生成中文回答 | 不直接查 PostgreSQL，不绕过校验 |
| LangGraph | 团队 Skill 路由、状态、节点流程、原生 SSE 事件 | 不承载业务数据 |
| Team Skill Registry | 选择 Skill、声明能力和输入/输出合同 | 不定义 Cube 指标 |
| Cube Data Skill | Cube 语义、canonical member、查询和确定性分析 | 不处理所有通用对话 |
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

## Team Skill Orchestrator

LangGraph 先判断用户问题应该交给哪个团队 Skill，再加载该 Skill 的专属上下文和工具：

```text
查询 2026 年 7 月销售额 → cube_data → Cube Semantic Model → Cube Query
帮我写一封请假邮件     → general_chat → LLM Answer
其他团队问题            → 对应 Team Skill → 该 Skill 自己的工具链
```

因此，`AnalysisPlan`、`SemanticFrame`、`CubeQuery` 和 `EvidencePack` 是 `cube_data` Skill 的合同，不是所有通用对话都必须具备的字段。团队级 Skill 配置见 `skills/team_catalog.yaml`；Cube 内部销售、库存和根因 Skill 仍由 `skills/catalog.yaml` 管理。

## 当前架构

详细架构图见上方“总体架构”；原始大图和矢量版本仍保留在 `docs/assets/`，方便下载到设计文档。Cube 只位于 `cube_data` 分支下。

关键实现只保留三条原则：

- SSE 使用 LangGraph 原生 `graph.astream_events(..., version="v2")`，服务端只转发事件并追加稳定终止事件。
- Team Skill Router 先选择 `cube_data`、`general_chat` 或其他团队 Skill；只有进入 `cube_data` 后，内部 Skill 才通过 `executor_type` 选择 `generic_query` 或 `driver_decomposition`。
- 任何计划都必须经过 Skill 约束、SemanticIndex 和 Validator，才能由 CubeTools 触达 Cube。

当前边界：EvidencePack 支持 Query、Result 和确定性计算结果的基础回放，不等同于逐句 Claim/Decision Provenance；原生 LangGraph SSE 是 POC 阶段的实验性对外协议；`x-role` / `x-region` 仅用于开发和演示护栏，不是正式身份认证；Skill Runtime 当前支持已有业务域和已有 Executor 的配置扩展，不定位为通用插件平台。

团队 Skill 设计与接入计划见：[Team Skill Orchestrator 设计](docs/team-skill-orchestrator-design.md) · [实施计划](docs/superpowers/plans/2026-08-23-team-skill-orchestrator-plan.md)。

## LangGraph 流程图

![LangGraph Data Agent 流程图](docs/assets/cube-data-agent-langgraph-流程图.png)

矢量图：[总体架构 SVG](docs/assets/cube-data-agent-readme-overview.svg) · [请求流程 SVG](docs/assets/cube-data-agent-readme-request-flow.svg) · [P0–P3 演进 SVG](docs/assets/cube-data-agent-readme-roadmap.svg)

## 真实对话示例

以下示例是在 `conda activate xxt` 环境中，使用真实 DeepSeek、运行中的 Cube API 和 PostgreSQL 执行得到的，不是 Fake LLM 或模拟结果。优化后的 4 个场景均已重新运行通过。

### 路由示例：不使用 Cube 的通用对话

```text
POST /threads/demo-general/messages
{"question":"帮我写一封请假邮件"}

route_request → dispatch_skill(general_chat) → LLM Answer
```

该分支不加载 Cube Query，不调用 Cube Client，也不要求 `AnalysisPlan` 或 `SemanticFrame`。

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
route_request → dispatch_skill(cube_data)
→ classify_turn → understand_question → apply_turn_operation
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
