# Data Agent + Cube POC 技术方案

**文档状态：** POC 设计基线  
**目标读者：** 数据平台、后端、AI 应用和业务分析团队  
**范围：** 受治理的数据问答与分析 POC；不包含生产级多租户、完整 BI 和自动建模能力。

---

## 1. 背景与目标

传统 Text-to-SQL 数据问答链路为：

```text
LangGraph + LLM → 生成底层 SQL → 直接查询数据库
```

该方式的问题是指标口径、表关联、权限和数据库方言都暴露给 LLM，难以稳定校验，也无法保证业务定义的一致性。

本 POC 将 LangGraph 作为团队 Skill 的**统一编排入口**；Cube 通过共享的 `cube_query` Capability 为声明它的 Skill 提供数据能力，主链路调整为：

```text
用户问题
→ LangGraph 理解业务语义和多轮上下文
→ Team Skill Router 选择团队能力
→ `cube_data` Skill 决定分析方法并由 Cube 提供指标、维度、关联、权限与查询编译
→ 数据库执行底层计算
→ LangGraph 对结果做确定性计算和业务解释
```

### 1.1 核心目标

- `cube_data` Skill 的业务指标、维度、Join 和数据权限只在 Cube 中定义一次。
- LangGraph 可以编排不依赖 Cube 的团队 Skill；非 Cube Skill 不加载 Cube Semantic Context。
- LLM 和 LangGraph 不直接访问数据库、不生成底层 SQL。
- Agent 通过 Cube REST JSON Query 查询面向业务消费者的 View。
- 支持指标查询、趋势、拆分、期间对比、有限范围的归因分析和多轮追问。
- 每个结论可以追溯到 Cube Query、计算步骤和数据模型版本。

### 1.2 非目标

- 不做通用 Text-to-SQL。
- 不让 Agent 自动修改 Cube Model、创建指标或调整权限。
- 不在 POC 首期启用多 Agent、MCP、Source SQL、动态预聚合优化。
- 不把 POC 的模拟权限体系视为生产级 IAM 方案。

---

## 2. 架构原则与职责边界

### 2.1 唯一事实来源

| 内容 | 唯一来源 | 禁止重复定义的位置 |
|---|---|---|
| 指标公式、维度、Join、口径 | Cube Model | Prompt、Skill、Python 业务代码 |
| 分析步骤与默认分析偏好 | Skill | Cube 中的指标公式 |
| 对话状态、任务流程、失败恢复 | LangGraph | Cube |
| 原始数据存储与计算 | 数据库 | LLM |
| 自然语言理解、结果叙述 | LLM | 数据库 SQL |

### 2.2 设计约束

1. **最小权限：** 前端、Agent 和 Cube 使用不同身份；只有 Cube 可连接数据源。
2. **结构化输出：** LLM 输出受 JSON Schema 约束的分析计划，不直接输出可执行 SQL 或 Cube Query。
3. **确定性编译：** 业务计划到 Cube Query 的转换由 Python 完成。
4. **可验证计算：** 同比、环比、贡献度、排序、异常规则由确定性代码完成；LLM 只解释计算后的结论。
5. **可回放：** 每轮的计划、已编译查询、模型版本和计算证据均可审计。

---

## 3. 总体架构

当前可运行 POC 的架构图：

![Cube Data Agent 当前架构](assets/cube-data-agent-当前架构.png)

矢量版本：[cube-data-agent-当前架构.svg](assets/cube-data-agent-当前架构.svg)

```mermaid
flowchart TB
    USER[用户] --> UI[Chat UI]
    UI --> API[FastAPI SSE API]

    subgraph ORCH[LangGraph Team Skill Orchestrator]
        TEAMROUTER[Team Skill Router]
        CUBE_BRANCH[cube_data Skill]
        OTHER_BRANCH[general_chat / 其他团队 Skill]
    end

    subgraph AGENT[Cube Data Skill 内部流程]
        CONTEXT[多轮上下文]
        UNDERSTAND[问题理解与澄清]
        ROUTER[Skill 路由]
        PLAN[分析计划生成]
        RESOLVE[语义成员解析]
        VALIDATE[查询校验]
        EXECUTE[Cube 查询执行]
        ANALYZE[确定性分析]
        ANSWER[答案与图表生成]
    end

    subgraph CUBE[Cube Semantic Layer]
        META["/v1/meta"]
        LOAD["/v1/load"]
        VIEWS[Agent-facing Views]
        MODEL[Measures Dimensions Joins]
        POLICY[Access Policies]
    end

    subgraph STATE[状态与审计]
        CHECKPOINT[LangGraph Checkpoint]
        CATALOG[Semantic Catalog Cache]
        AUDIT[Query Audit]
    end

    subgraph DATA[数据源]
        DB[(POC Database)]
    end

    API --> TEAMROUTER
    TEAMROUTER --> CUBE_BRANCH --> CONTEXT
    TEAMROUTER --> OTHER_BRANCH --> API
    CONTEXT --> UNDERSTAND --> ROUTER --> PLAN --> RESOLVE --> VALIDATE --> EXECUTE --> ANALYZE --> ANSWER --> API
    CONTEXT <--> CHECKPOINT
    RESOLVE --> CATALOG
    CATALOG --> META
    EXECUTE --> LOAD
    EXECUTE --> AUDIT
    META --> VIEWS
    LOAD --> VIEWS --> MODEL --> POLICY --> DB
```

当前 LangGraph 流程图：

![LangGraph Data Agent 流程图](assets/cube-data-agent-langgraph-流程图.png)

矢量版本：[cube-data-agent-langgraph-流程图.svg](assets/cube-data-agent-langgraph-流程图.svg)

### 3.1 团队 Skill 路由边界

团队级 Registry 使用 `skills/team_catalog.yaml`，只负责声明团队能力、路由名称和工具能力；
Cube 内部的 `skills/catalog.yaml` 继续负责销售、库存和根因分析的领域约束，两层不要混用。

```text
用户问题
→ Team Skill Router
   ├─ cube_data → Cube Data Skill（声明 cube_query）
   │              → AnalysisPlan / SemanticFrame / CubeQuery / EvidencePack
   ├─ general_chat → 通用 LLM
   └─ 其他团队 Skill → 其自身输入合同和工具链
```

`cube_data` 是当前 Cube 数据分析 Team Skill，不是所有团队 Skill 的强制依赖。Cube Capability 可由其他声明了 `cube_query` 的 Skill 复用；未声明的 Skill 不应
加载 Cube `/meta`、SemanticIndex、Cube Validator 或 Cube Client。

### 3.2 真实对话联调记录

以下记录于 2026-08-21 在 `conda activate xxt` 环境执行，使用 `.env` 中配置的 DeepSeek、运行中的 Cube API 和 PostgreSQL 数据。文档只保留业务输入、路由、查询摘要和结果，不包含任何密钥。

#### 示例 A：销售额单指标查询

对外请求：`POST http://localhost:8000/threads/demo-sales/messages`

```json
{"question":"查询2026年7月销售额"}
```

内部路径：`classify_turn → understand_question → apply_turn_operation → select_skill → resolve_members → compile_and_validate → CubeTools.execute_cube_query → ExecutorRegistry.generic_query → EvidencePack → compose_answer`

用户：

> 查询 2026 年 7 月销售额

实际 LangGraph 结果：

```text
selected_skill = sales_analytics
intent = metric_lookup
Cube query count = 1
measure = sales.net_revenue
time range = 2026-07-01 ~ 2026-07-31
```

Cube 返回：

```text
sales.net_revenue = 576508.00
```

DeepSeek 最终回答：2026 年 7 月销售额为 576,508.00 元，口径为净收入，按月汇总。

#### 示例 B：库存 Skill 路由

对外请求：`POST http://localhost:8000/threads/demo-inventory/messages`

```json
{"question":"查询2026年7月可用库存"}
```

内部路径：`classify_turn → understand_question → apply_turn_operation → select_skill(inventory_analytics) → resolve_members → compile_and_validate → CubeTools.execute_cube_query → ExecutorRegistry.generic_query → EvidencePack → compose_answer`

用户：

> 查询 2026 年 7 月可用库存

实际 LangGraph 结果：

```text
selected_skill = inventory_analytics
intent = metric_lookup
Cube query count = 1
measure = inventory.stock_available
time range = 2026-07-01 ~ 2026-07-31
```

Cube 返回：

```text
inventory.stock_available = 53152
```

#### 示例 C：多轮筛选替换

两次请求使用同一个 `thread_id=demo-followup`：

```text
POST http://localhost:8000/threads/demo-followup/messages
{"question":"查询2026年7月销售额"}

POST http://localhost:8000/threads/demo-followup/messages
{"question":"换成华东看看"}
```

第二轮内部路径：`classify_turn(replace_filter) → understand_question → apply_turn_operation → select_skill → resolve_members → compile_and_validate → CubeTools.execute_cube_query → ExecutorRegistry.generic_query → EvidencePack → compose_answer`

第一轮：

> 查询 2026 年 7 月销售额

第二轮：

> 换成华东看看

实际状态变更：

```text
turn_operation = replace_filter
field = region
value = 华东
filters = sales.region equals 华东
```

Cube 返回华东区域销售额：

```text
sales.net_revenue = 146744.00
```

#### 示例 D：根因问题与事实校验

对外请求：`POST http://localhost:8000/threads/demo-root-cause/messages`

```json
{"question":"2026年7月销售额为什么比6月低？"}
```

内部路径：`classify_turn → understand_question → apply_turn_operation → select_skill(root_cause_analysis) → resolve_members → compile_and_validate → CubeTools.execute_cube_query × 6 → ExecutorRegistry.driver_decomposition → EvidencePack → compose_answer`

用户：

> 2026 年 7 月销售额为什么比 6 月低？

实际 LangGraph 结果：

```text
selected_skill = root_cause_analysis
intent = root_cause
Cube query count = 6
```

确定性分析结果：

```text
7月销售额 = 576508.00
6月销售额 = 554400.00
环比变化 = +3.99%
```

因此 Agent 没有顺着用户的“比 6 月低”直接编造下降原因，而是指出：当前数据实际显示 7 月比 6 月高 3.99%。这也是该流程中“Cube 查询 + Python 计算 + EvidencePack + LLM 解释”的真实效果。

### 3.2 组件说明

| 组件 | 责任 | 不承担的责任 |
|---|---|---|
| Chat UI | 输入、SSE 展示、表格和图表渲染 | 业务权限、查询拼装 |
| FastAPI | 开发/演示角色护栏、SSE、请求编排 | 正式身份认证、指标计算公式 |
| LangGraph | 多轮状态、澄清、Skill 路由、查询流程和恢复 | 数据库访问 |
| LLM | 意图理解、分析计划、结果表达 | SQL、贡献度心算、权限判断 |
| Skill | 分析模式、默认偏好、分解顺序 | 指标 SQL、表结构、Join |

### SSE（新版本）

`POST /threads/{thread_id}/messages` 直接消费 `graph.astream_events(input, config,
version="v2")`。服务端将原生 LangGraph 事件以 `event: langgraph` 转发，保留
`event`、`name`、`run_id`、`parent_ids`、`tags`、`metadata` 和 `data`，不再维护一套
手工的 planning/querying/analyzing/answering 节点事件映射。该协议当前定位为 POC 阶段的
实验性对外协议，前端不应将完整 `metadata` / `data` 视为长期稳定契约。同时发送面向本地
对话网页的 `status`、`trace`、`evidence`、`visualization` 和 `text_delta` 业务事件；其中 `trace`
只展示可审计的结构化执行步骤（输入、Skill/语义/Query/结果输出），不暴露模型私有逐字思维链。图流结束后发送
包含 `AnswerCard` 的稳定 `completed` 或 `clarification` 事件；异常仍发送 `failed`。

本地网页入口为 `http://localhost:8000/`，由 FastAPI 直接提供静态 HTML/CSS/JavaScript，
不引入独立前端工程。`AnswerCard` 中的指标和图表都携带 `source_ref`，点击后可查看对应
EvidencePack 的 Query、过滤条件和原始结果；结果表格与图表使用同一份结构化数据。

P0 结果正确性约束：`EvidencePack.result_sets` 保存每个查询的完整聚合行；根因分析不依赖
固定的 category/channel 分支，而是读取 Skill recipe 的 breakdown 元数据，使用当前期与
上期成员并集，并按 `top_k`、`min_abs_contribution`、`cumulative_coverage` 筛选驱动因素。

P1 Skill Runtime：Skill Manifest 通过 `version` 和 `executor_type` 声明执行方式。LangGraph
只调用 Executor Registry，不再按 Skill 名称维护分支；当前提供 `generic_query` 和
`driver_decomposition` 两类执行器。新增复用已有执行器的 Skill 不需要修改主图路由。

P2 语义运行时：`SemanticCatalog` 从 Cube `/meta` 构建 `SemanticIndex`，优先解析 Member
ID 和 `ai_context` 别名；checkpoint 保存 canonical `SemanticFrame`，并保留原有
`semantic_context` 兼容投影。Skill Registry 加载 `SKILL.md`，其 instructions 进入
Planner/Answerer 上下文；`analysis_patterns.yaml` 参与默认 measures、dimensions 和
granularity 的确定性编译。

P3 治理基线：生产环境必须提供显式角色护栏；当前 `x-role` / `x-region` 仍是开发和演示用请求头，
不是 OIDC/JWT 等正式身份认证。AuditStore 保存 Query/Result Hash、查询数量、
证据引用和追加式 Run Event；Query Validator 覆盖 measures、dimensions、filters、
timeDimensions 和 order 的所有 Member，并执行 Cube 禁止维度策略；FastAPI 复用共享 HTTP
Client，独立 Cube Query 使用有界并发。
| Cube | 业务语义、查询编译、访问策略、缓存 | 对话状态 |
| Database | 原始数据计算 | 暴露给 Agent |

---

## 4. 端到端数据流

### 4.1 正常路径

以下描述的是目标生产化链路；当前 POC 在调用 Cube 时使用本地角色护栏，不包含正式登录态验证和 Cube JWT 签发。

```text
1. 用户发送问题和 thread_id。
2. LangGraph 加载 Checkpoint，并合并已确认的语义上下文。
3. LLM 判断问题是否完整；不完整时发起澄清并保存状态。
4. Skill Router 选择业务分析方法及可访问 View 白名单。
5. Semantic Catalog 从缓存读取模型；缓存失效时请求 Cube /v1/meta。
6. LLM 生成 AnalysisPlan（业务计划）。
7. SemanticResolver 将业务概念映射为真实的 View 和成员。
8. Compiler 将 ResolvedPlan 确定性编译为 Cube REST Query。
9. Validator 按成员、权限、基数、时间跨度、Limit 等规则校验。
10. Executor 使用当前用户的 Cube JWT 调用 /v1/load。
11. Analysis 层计算变化率、贡献度、排序与异常。
12. LLM 基于结构化证据生成答案、图表配置和查询说明。
13. 保存已确认语义上下文、审计事件和结果引用。
```

### 4.2 执行契约

```text
自然语言
  ↓ LLM
AnalysisPlan        # 不可执行、业务级
  ↓ 规则解析
ResolvedPlan        # 所有成员已映射、可访问
  ↓ 确定性编译
CubeQuery           # 可执行 REST JSON
  ↓ Cube
ResultSet
  ↓ 确定性计算
EvidencePack
  ↓ LLM
Answer + ChartSpec + Provenance
```

---

## 5. 数据契约

### 5.1 AnalysisPlan

LLM 只允许输出业务语义，不允许输出底层表名、SQL、Cube 内部 Cube 名或任意过滤表达式。

```json
{
  "intent": "period_comparison",
  "subject": "sales",
  "metric_concept": "net_revenue",
  "breakdowns": ["region"],
  "filters": [
    {"field": "region", "op": "equals", "values": ["华南"]}
  ],
  "period": {"kind": "month", "value": "2026-07"},
  "comparison": "previous_period",
  "question_scope": "why_changed"
}
```

### 5.2 ResolvedPlan

SemanticResolver 根据 Skill 白名单和 Semantic Catalog 解析所有可执行成员：

```json
{
  "view": "sales",
  "measures": ["sales.net_revenue"],
  "dimensions": ["sales.region"],
  "time_dimension": "sales.order_date",
  "filters": [
    {"member": "sales.region", "operator": "equals", "values": ["华南"]}
  ]
}
```

解析失败必须返回可处理的错误码，例如 `UNKNOWN_CONCEPT`、`AMBIGUOUS_MEMBER`、`VIEW_NOT_ALLOWED`，而不是让 LLM 猜测成员名称。

### 5.3 CubeQuery

```json
{
  "measures": ["sales.net_revenue"],
  "dimensions": ["sales.region"],
  "filters": [
    {"member": "sales.region", "operator": "equals", "values": ["华南"]}
  ],
  "timeDimensions": [
    {
      "dimension": "sales.order_date",
      "dateRange": ["2026-07-01", "2026-07-31"]
    }
  ],
  "order": [["sales.net_revenue", "desc"]],
  "limit": 100,
  "timezone": "Asia/Shanghai"
}
```

时间过滤默认采用 `timeDimensions.dateRange`；当需要日期分组时再显式增加 `granularity`。所有查询均显式指定时区。

---

## 6. Cube Semantic Model

### 6.1 POC 数据集

首期使用分析宽表 `analytics.sales_wide`：

```text
order_id, order_date, order_status,
pay_amount, refund_amount,
region, channel, product_category, product_name, customer_id
```

### 6.2 Cube 定义示例

```yaml
cubes:
  - name: sales_facts
    sql_table: analytics.sales_wide
    description: 销售订单分析事实数据

    measures:
      - name: net_revenue
        sql: pay_amount - COALESCE(refund_amount, 0)
        type: sum
        format: currency
        description: 已完成订单的净销售额
        filters:
          - sql: "{CUBE}.order_status = 'completed'"
        meta:
          ai_context: >
            用户提及销售额、收入、营收或 GMV 净额时使用本指标；
            不得使用原始支付金额代替。

      - name: order_count
        sql: order_id
        type: count_distinct
        description: 已完成的去重订单数量
        filters:
          - sql: "{CUBE}.order_status = 'completed'"

      - name: average_order_value
        sql: "{net_revenue} / NULLIF({order_count}, 0)"
        type: number
        format: currency
        description: 净销售额除以订单量

    dimensions:
      - { name: order_date, sql: order_date, type: time, description: 订单创建日期 }
      - { name: region, sql: region, type: string, description: 销售所属区域 }
      - { name: channel, sql: channel, type: string, description: 订单来源渠道 }
      - { name: product_category, sql: product_category, type: string, description: 商品一级类目 }
      - { name: product_name, sql: product_name, type: string, description: 商品名称 }
```

### 6.3 Agent-facing View

Agent 只查询 View，不直接发现或查询内部 Cube：

```yaml
views:
  - name: sales
    description: 销售额、订单量、客单价及其区域、渠道和商品分析
    meta:
      ai_context: >
        销售分析的主视图。销售、收入、订单、客单价、区域、渠道和商品问题优先使用本视图。
    cubes:
      - join_path: sales_facts
        includes:
          - net_revenue
          - order_count
          - average_order_value
          - order_date
          - region
          - channel
          - product_category
          - product_name
```

`description` 提供给用户和 Agent；`meta.ai_context` 仅供 Agent 使用。`ai_context` 应放在 View 或具体成员上，不能只定义在 Cube 层。

---

## 7. Skill 设计

Skill 是“分析方法”，不是另一个语义层。

```text
skills/
├── catalog.yaml
├── sales_analytics/
│   ├── SKILL.md
│   ├── analysis_patterns.yaml
│   └── examples.yaml
├── inventory_analytics/
│   ├── SKILL.md
│   ├── analysis_patterns.yaml
│   └── examples.yaml
└── root_cause_analysis/
    ├── SKILL.md
    └── decomposition_rules.yaml
```

示例：

```yaml
name: sales_analytics
allowed_views: [sales]
supported_intents: [metric_lookup, trend, breakdown, period_comparison, root_cause]
default_preferences:
  revenue_metric: sales.net_revenue
  time_dimension: sales.order_date
  max_dimensions: 2
  max_rows: 100
analysis_rules:
  - 销售额默认使用净销售额
  - 下降分析先拆分订单量与客单价
  - 商品分析先按一级类目，不直接拉取商品明细
```

Skill 不得包含 `metrics.yaml`、表关联定义或指标 SQL。

---

## 8. 多轮对话状态

Checkpoint 保存已确认的业务语义，不保存可执行 SQL：

```json
{
  "confirmed": {
    "view": "sales",
    "measure": "sales.net_revenue",
    "time_dimension": "sales.order_date",
    "date_range": ["2026-07-01", "2026-07-31"],
    "dimensions": ["sales.region"],
    "filters": [
      {"member": "sales.region", "operator": "equals", "values": ["华南"]}
    ]
  },
  "assumptions": ["销售额默认指净销售额"],
  "last_result_ref": "run_01H...",
  "cube_model_version": "meta:2026-08-21:abc123"
}
```

每轮先分类：

| 类型 | 示例 | 处理方式 |
|---|---|---|
| `replace` | “换成华东看看” | 替换指定过滤条件 |
| `extend` | “再按渠道拆分” | 在现有计划上增加维度 |
| `drilldown` | “华南为什么下降” | 触发归因 Skill |
| `reset` | “看看库存” | 清空当前分析域，选择新 Skill/View |

未经确认的推测始终保留在 `assumptions`，不应在下一轮自动升级为事实。

---

## 9. 查询校验与安全控制

### 9.1 POC 限制

| 项目 | 限制 |
|---|---:|
| 单次 Measure 数 | ≤ 5 |
| 单次 Dimension 数 | ≤ 3 |
| 默认 / 最大行数 | 100 / 500 |
| 最大时间跨度 | 2 年 |
| 单轮 Cube Query 数 | ≤ 6 |
| 自动修复次数 | ≤ 2 |
| 高基数维度 | 默认禁止；仅 Top-N 下钻可用 |
| `ungrouped`、Source SQL、SQL API | 禁止 |

### 9.2 校验顺序

```text
View 是否存在且属于当前 Skill
→ Member 是否存在且属于该 View
→ Filter Operator 是否适用于该 Member 类型
→ Filter 值数量与基数是否合规
→ 时间范围、时区、维度数、Limit 是否合规
→ 当前用户是否拥有访问该 View 的产品权限
→ 调用 Cube
```

这里的产品白名单不能替代行级权限；它只能限制 Agent 能规划什么，不能决定用户最终能看到什么。

### 9.3 权限链路（目标生产化范围）

```text
用户身份
→ FastAPI 验证登录态
→ 签发短时、最小声明的 Cube JWT
→ Cube 解析 security context
→ Cube Access Policy 执行行级/成员级授权
→ 数据源
```

JWT 示例：

```json
{
  "sub": "user-001",
  "groups": ["regional_manager"],
  "tenant_id": "tenant-a",
  "region": "华南",
  "exp": 1780000000
}
```

`get_dimension_values` 也必须经 Cube 并携带同一用户上下文，避免枚举筛选值时发生越权泄露。

---

## 10. Semantic Catalog 与缓存

`/v1/meta` 原始结果不直接拼入 Prompt；应转换为 Agent 专用的 `SemanticCatalog`：

```text
SemanticCatalog
├── 可访问 Views
├── Members、类型、描述、AI Context
├── 业务同义词 → Canonical Member
├── 可用 Filter Operators
├── 高/中/低基数标签
└── Skill → View 映射
```

缓存键：

```text
cube_model_version + environment + group_hash + tenant_scope_hash
```

建议 TTL 为 5–15 分钟。收到 `MEMBER_NOT_FOUND` 或模型版本变更事件时，强制刷新一次目录，再允许一次重新解析；不能无限重试。

---

## 11. 归因分析

对于“华南为什么下降”这类问题，Agent 必须生成多个查询，而非生成一条复杂 SQL：

```text
Q1：本期与上期的净销售额、订单量、客单价
Q2：按商品类目的销售额变化
Q3：按渠道的销售额变化
  ↓
Python 计算变化率和贡献度
  ↓
LLM 基于证据解释
```

贡献度计算：

```text
dimension_contribution = dimension_delta / total_delta
```

输出应携带证据包：

```json
{
  "claim": "华南销售额下降主要来自服饰类订单量减少",
  "evidence": [
    {"query_id": "q1", "finding": "净销售额环比 -12.4%"},
    {"query_id": "q2", "finding": "订单量 -10.8%，客单价 -1.8%"},
    {"query_id": "q3", "finding": "服饰类贡献总降幅 68.1%"}
  ],
  "calculation_version": "contribution-v1"
}
```

若最大贡献项未达到预设阈值（建议 60%），回答必须使用“主要相关因素”，不得表述为确定性根因。

---

## 12. 错误恢复与可观测性

### 12.1 错误策略

| 错误类别 | 示例 | Agent 行为 |
|---|---|---|
| 澄清错误 | 时间范围缺失 | 询问用户，保存 checkpoint |
| 语义解析错误 | 指标概念不存在 | 提供候选口径或请求澄清 |
| 校验错误 | 非允许 View、高基数查询 | 直接拒绝或降级为 Top-N |
| Meta 失效 | Member 不存在 | 刷新一次 Meta 后重新解析 |
| Cube 执行错误 | 超时、数据源不可用 | 返回可读错误，保留 run_id |
| 分析错误 | 分母为零、数据不足 | 明确说明无法得出比较结论 |

Cube 的原始异常信息先被标准化为错误码和安全摘要，再提供给 Planner；禁止将底层 SQL、连接字符串或敏感数据直接放入 Prompt。

### 12.2 审计字段

```text
run_id, thread_id, user_id_hash, skill,
cube_model_version, analysis_plan,
compiled_query_hash, query_count,
latency_ms, cube_error_code,
result_row_count, evidence_refs
```

不记录完整 JWT、底层 SQL 或敏感过滤值。用户答案提供可折叠的查询说明：使用的指标、时间、过滤条件、分组和模型版本。

---

## 13. POC 部署与目录

```text
data-agent-poc/
├── app/
│   ├── api/
│   ├── graph/
│   ├── cube/
│   │   ├── client.py
│   │   ├── meta_catalog.py
│   │   ├── semantic_resolver.py
│   │   ├── query_compiler.py
│   │   └── query_validator.py
│   ├── skills/
│   ├── analysis/
│   └── state/
├── cube/
│   ├── cube.js
│   └── model/
│       ├── sales.yml
│       ├── inventory.yml
│       └── data_quality.yml
├── skills/
├── data/
│   ├── init.sql
│   └── mock_data.py
├── tests/
├── docker-compose.yml
└── README.md
```

首期容器：

```text
data-agent-ui
data-agent-api
cube
database
```

POC 推荐使用 PostgreSQL、MySQL 或 DuckDB 演示库先验证架构。若目标生产数据源为 StarRocks，应单独完成 10–20 条固定查询的兼容性 Spike；该 Spike 不应阻塞主架构验证。

---

## 14. 交付范围与里程碑

### 14.1 POC 最小范围

```text
1 个 LangGraph 主图
1 个 LLM
1 个 Cube Core
2 个 Views：sales、inventory
3 个 Skills：sales、inventory、root_cause
5 个 Tools：get_meta、search_members、validate、execute、dimension_values
SQLite Checkpoint
模拟业务数据
```

### 14.2 实施顺序

1. **语义层基线：** 建立销售宽表、`sales` View、核心指标，并与 Cube Playground 对账。
2. **Cube Adapter：** 实现 Meta Catalog、Query Compiler、Validator、Executor 和错误标准化。
3. **单轮分析：** 支持指标查询、趋势和维度拆分。
4. **多轮状态：** 实现 `replace`、`extend`、`drilldown`、`reset`。
5. **归因 Skill：** 实现订单量/客单价和类目/渠道贡献度分解。
6. **后续生产化：** 接入正式身份认证、短时 Cube JWT、访问策略、证据与审计增强。
7. **库存 View：** 验证架构复用能力。

---

## 15. 验收标准

| 验收项 | 目标 |
|---|---:|
| Skill 路由正确率 | ≥ 90% |
| View 选择正确率 | ≥ 90% |
| Measure 选择正确率 | ≥ 90% |
| Cube Query 首次成功率 | ≥ 90% |
| 多轮上下文继承正确率 | ≥ 85% |
| 未知 Member 拦截率 | 100% |
| 非允许 View 拦截率 | 100% |
| 指标与 Cube Playground 对账 | 100% |
| LLM 直接访问数据库 | 0 次 |
| 归因结论具备可回放数据证据 | 100% |

验收样本应覆盖：单指标、趋势、区域/渠道/类目拆分、相邻期间对比、多轮替换筛选、越权请求、未知指标、高基数维度、Cube 超时和无数据场景。

---

## 16. 最终结论

该 POC 的关键不是让 LLM 更擅长写 SQL，而是建立一个可治理的语义访问路径：

```text
LangGraph：对话、状态、Skill、分析流程
LLM：意图理解、计划生成、结果表达
Cube：指标、维度、Join、权限、查询编译与缓存
Python：计划解析、查询校验、确定性计算
Database：原始数据存储和计算
```

最终主链路：

```text
用户问题
→ LangGraph 合并上下文
→ Skill 选择分析方法
→ Cube Meta 发现语义模型
→ LLM 生成 AnalysisPlan
→ Python 解析、编译、校验 Cube REST Query
→ Cube /v1/load 执行
→ Python 计算洞察
→ LLM 生成带证据的答案
→ Checkpoint 与 Audit 保存上下文和溯源信息
```

---

## 参考资料

- [Cube REST JSON Query Format](https://docs.cube.dev/reference/core-data-apis/rest-api/query-format)
- [Cube AI Context](https://docs.cube.dev/docs/data-modeling/ai-context)
- [Cube Data Modeling Overview](https://docs.cube.dev/docs/data-modeling/overview)
- [Cube Access Control](https://docs.cube.dev/docs/data-modeling/access-control)

---

## 17. 本地实现状态（2026-08-22）

### LangGraph 流程增强（当前实现）

- 主图增加 `classify_turn` 与 `apply_turn_operation` 节点，支持新查询、筛选替换、维度下钻、根因追问和重置。
- 顶层增加 Team Skill Router；先选择 `cube_data`、`general_chat` 或其他团队 Skill，再进入对应执行流程。
- State Contract 集中定义在 `app/state.py`，包含计划、解析结果、Cube 查询、证据和回答等阶段字段。
- 销售、库存、根因分析统一通过 Executor Registry 执行，Cube 继续作为稳定的数据执行工具。
- Cube Tool 增加带 `tool_call_id` 与查询摘要的受治理执行入口。
- 分析阶段增加 `EvidencePack`，支持回放到 Query、Result、时间范围和确定性计算结果；当前不提供逐句 Claim/Decision Provenance。
- SSE 已改为原生 `astream_events(version="v2")` 事件转发，保留 `run_id`、节点名、父子运行关系和 metadata；新增 LangGraph 路由评测样例。
- P3 已补齐面向生产的治理基线：角色护栏、Query/Result 审计、Run Event、完整 Member 校验、共享 HTTP Client 和有界并发；正式身份认证仍属于后续范围。

### Skill Registry

团队级 Skill 元数据由 `skills/team_catalog.yaml` 声明，并由 `app/agent/team_skills.py` 加载；Cube 内部领域 Skill 仍由 `skills/catalog.yaml` 和 `app/agent/skills.py` 管理。Team Router 只选择团队能力，不加载 Cube 元数据；进入 `cube_data` 后，内部 Registry 才执行 View、Intent 和维度约束。优化后真实联调的销售、库存、根因和多轮场景均通过。

Cube View/Measure 的 `meta.ai_context` 会通过 `SemanticCatalog.build_prompt_context()` 注入 DeepSeek；`ai_context` 负责业务语义提示，Cube Query Validator 负责不可绕过的 Member、View、日期范围和行数约束。

当前 POC 已在 `conda activate xxt` 环境中实现首个可运行闭环：

```text
FastAPI + LangGraph
→ Team Skill Router
→ cube_data Skill：DeepSeek V4 Flash（function calling 结构化 AnalysisPlan）
→ Semantic Catalog / Query Validator
→ Cube REST /v1/load
→ PostgreSQL
或 general_chat Skill：DeepSeek 通用回答
```

已落地的本地服务为：

```text
postgres:16-alpine
cubejs/cube:latest
cubejs/cubestore:arm64v8
```

生产模式下 Cube 使用独立 Cube Store；POC 暂时使用内存查询缓存，避免在没有预聚合的本地数据集上引入持久化缓存陈旧问题。当前通过 FastAPI 的本地角色护栏传递 `x-role` / `x-region`，区域经理通过 Cube `queryRewrite` 执行行级过滤；OIDC/JWT 等正式身份认证不属于本 POC 范围。

已完成并验证：

- `sales`、`inventory` 两个 Agent-facing View。
- `sales_analytics`、`inventory_analytics`、`root_cause_analysis` 三个 Skill。
- 团队级 `cube_data` 与 `general_chat` 两个可路由 Skill；其他团队 Skill 可按同一合同接入。
- 单轮查询、多轮 SQLite Checkpoint、6 查询归因分解、SSE、审计记录。
- DeepSeek `deepseek-v4-flash` 模型可用性和真实结构化计划调用。
- PostgreSQL 对账值与 Cube 查询值一致；区域经理只能获得自身区域数据。

运行入口：

```bash
conda activate xxt
python -m pip install -e '.[dev]'
docker compose up -d
pytest -q
ruff check app tests
python -m app.cli smoke
uvicorn app.api:app --reload
```

### POC 范围冻结

当前项目正式定位为 **Cube-first Governed Semantic Data Agent POC**。宏观链路保持稳定：

```text
LangGraph → Skill → Cube Semantic Model → Query Bundle
→ Python Executor → EvidencePack → LLM Answer
```

后续不在本 POC 中新增 Agent 层、Claim/Decision Trace、Public Event Adapter、OIDC/JWT
认证或通用 Skill 插件协议。当前 Skill Runtime 支持已有业务域和已有 Executor 的配置扩展；
EvidencePack 提供 Query、Result 和确定性计算结果的基础回放，不等同于逐句结论级 Provenance。
