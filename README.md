# Cube Data Agent POC

Python + LangGraph + DeepSeek Flash + Cube + PostgreSQL。

这是一个以 LangGraph 为统一编排核心、以 Team Skill 为扩展边界的 Data Agent POC。`cube_data` Skill 使用 Cube 语义层和查询能力；其他团队 Skill 可以独立运行或调用自己的工具。先看下面两张当前架构图，再看启动命令和真实对话：

![总体架构](docs/assets/cube-data-agent-readme-overview.png)

![一次请求的 LangGraph 流程](docs/assets/cube-data-agent-readme-request-flow.png)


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

## Run commands

```bash
docker compose logs -f cube
python -m app.cli smoke
uvicorn app.api:app --reload
```

The first runnable vertical slice is a sales query through Cube's REST API. The agent never connects to PostgreSQL directly.

启动 API 后打开 [http://localhost:8000/](http://localhost:8000/) 即可使用本地对话网页。网页通过 POST SSE 接收原生 LangGraph 事件和业务展示事件，按顺序渲染 Skill 路由、语义理解、查询计划、数据结果和最终回答；回答同时支持 Markdown，并在同一个分析结果块中切换图表或原始表格，以及点击查看 Query、过滤条件和原始结果来源。

### 真实对话示例

![数据问答与执行轨迹](docs/assets/readme-data-trace-example.png)

![普通对话回答](docs/assets/readme-general-chat-example.png)

### 多轮上下文与限制

每个 `thread_id` 对应一条 LangGraph 对话线程。顶层 Team Orchestrator 和 Cube Data 子图都使用同一个 SQLite Checkpoint，因此后续问题可以继承上一轮的 Skill、已确认语义、时间范围和待补充状态。系统保存的是结构化的紧凑上下文（上一轮问题、Skill、`semantic_context` 和澄清状态），不会把完整回答写回记忆，也不是把整段历史无限拼进提示词；发送新问题时必须继续使用同一个 `thread_id`。

当前限制如下：

- 单次请求的问题长度最多 2000 个字符（`MessageRequest.question`）；
- 应用层没有额外配置固定的“总轮数”或“总 Token”上限；
- 路由器只接收紧凑上下文，Cube Planner 接收当前语义上下文和当前问题；
- 时间追问先转换为结构化 `replace_time` 操作，再由 Planner 解析为具体日期范围；
- 最终 Token 上限由 `.env` 中配置的 DeepSeek 模型及其服务端上下文窗口决定，仓库没有自行声明或覆盖模型上下文窗口；
- 如需清空当前记忆，可发送“重置 / 重新开始 / 清空上下文”，或更换 `thread_id`。

## Team Skill Orchestrator

LangGraph 先判断用户问题应该交给哪个团队 Skill，再加载该 Skill 的专属上下文和工具：

```text
查询 2026 年 7 月销售额 → cube_data → Cube Semantic Model → Cube Query
帮我写一封请假邮件     → general_chat → LLM Answer
其他团队问题            → 对应 Team Skill → 该 Skill 自己的工具链
```

因此，`AnalysisPlan`、`SemanticFrame`、`CubeQuery` 和 `EvidencePack` 是 `cube_data` Skill 的合同，不是所有通用对话都必须具备的字段。团队级 Skill 配置见 `skills/team_catalog.yaml`；Cube 内部销售、库存和根因 Skill 仍由 `skills/catalog.yaml` 管理。

这里有两层 Skill：`cube_data` 是 Team Router 选择的团队级 Skill；`sales_analytics`、`inventory_analytics` 和 `root_cause_analysis` 是 `cube_data` 内部的业务分析 Skill。Cube 查询通过共享的 `cube_query` Capability 提供，其他团队 Skill 可以声明该 Capability 后复用 Cube，也可以完全不依赖 Cube。

### Cube `ai_context`

Cube View 和 Member 的 `meta.ai_context` 是 Cube Data Skill 的业务语义上下文，用于别名解析、指标口径说明和查询策略提示；当前查询语义不再依赖 Python 内置业务别名。它不会决定所有请求是否使用 Cube。

```yaml
ai_context:
  aliases: [销售额, 成交额]
  definition: 已支付订单的成交金额，不含退款
  use_when: [用户询问订单成交金额]
  avoid_when: [用户询问毛利或开票金额]
```

调用链是：

```text
Team Skill Router → cube_data → SemanticIndex / ai_context → Query Validator → Cube
```

`ai_context` 负责表达业务语义，`SemanticIndex` 负责 canonical member 解析，`Validator` 负责强制执行查询边界；关键约束不依赖模型是否遵守提示。

## 当前架构

详细架构图见上方“总体架构”；原始大图和矢量版本仍保留在 `docs/assets/`，方便下载到设计文档。Cube 通过 `cube_query` Capability 按需提供给声明它的 Skill。

关键实现只保留三条原则：

- SSE 使用 LangGraph 原生 `graph.astream_events(..., version="v2")`，服务端只转发事件并追加稳定终止事件。
- Team Skill Router 先选择 `cube_data`、`general_chat` 或其他团队 Skill；只有进入 `cube_data` 后，内部 Skill 才通过 `executor_type` 选择 `generic_query` 或 `driver_decomposition`。
- 任何计划都必须经过 Skill 约束、SemanticIndex 和 Validator，才能由 CubeTools 触达 Cube。

当前边界：EvidencePack 支持 Query、Result 和确定性计算结果的基础回放，不等同于逐句 Claim/Decision Provenance；原生 LangGraph SSE 是 POC 阶段的实验性对外协议；`x-role` / `x-region` 仅用于开发和演示护栏，不是正式身份认证；Cube Capability 按需加载元数据并只在实际查询时创建 Cube Token；Skill Runtime 当前支持已有业务域和已有 Executor 的配置扩展，不定位为通用插件平台；顶层暂不支持多 Skill DAG 或并行编排。

团队 Skill 的设计说明见：[Team Skill Orchestrator 设计](docs/team-skill-orchestrator-design.md)。

矢量图：[总体架构 SVG](docs/assets/cube-data-agent-readme-overview.svg) · [请求流程 SVG](docs/assets/cube-data-agent-readme-request-flow.svg)

## 真实对话示例

以下示例记录于 `conda activate xxt` 环境，使用本地 Docker Cube API、PostgreSQL 和配置的 DeepSeek 模型执行，不是 Fake LLM 或模拟结果。示例数值对应当时的本地数据快照；重新导入数据或更换日期后，结果可能不同。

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
route_request → dispatch_skill(cube_data)
→ classify_turn → understand_question → apply_turn_operation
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
route_request → dispatch_skill(cube_data)
→ classify_turn(replace_filter) → understand_question → apply_turn_operation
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
route_request → dispatch_skill(cube_data)
→ classify_turn → understand_question → apply_turn_operation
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
