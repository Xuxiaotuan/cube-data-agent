# Team Skill Orchestrator 设计

## 目标

将当前 Cube Data Agent 收敛为一个可被团队统一编排的 `cube_data_skill`，同时允许接入不使用 Cube 的其他 Skill。LangGraph 是所有 Skill 的统一编排入口，Cube 查询通过共享 `cube_query` Capability 提供。

## 核心边界

```text
LangGraph Orchestrator = 统一入口、路由、状态、事件
Skill = 一个可执行的业务能力
Cube = 可被声明后复用的共享数据 Capability
```

不再使用“Cube 是整个 Agent 的唯一数据入口”这一表述，改为：

> LangGraph 是团队 Skill 的统一编排入口；Cube 是可由 Skill 声明并复用的共享数据 Capability。

## 目标流程

```text
用户请求
  ↓
Conversation / Skill Router
  ├─ cube_data_skill
  │    └─ SemanticFrame → Cube Query → Python Executor → EvidencePack
  ├─ general_chat_skill
  │    └─ LLM Response
  └─ 其他团队 Skill
       └─ 各自声明的工具和执行流程
```

路由之后才加载 Skill 专属上下文。未声明 `cube_query` 的 Skill 不加载 Cube `/meta`、SemanticIndex、Cube Validator 或 Cube Client；声明后由运行时按需注入。

## Skill 合同

团队级 Skill 使用独立的 `skills/team_catalog.yaml`，不和 Cube 内部的
`skills/catalog.yaml` 混用。团队级 Registry 只负责路由和能力声明；Cube 内部 Registry
继续负责 `sales_analytics`、`inventory_analytics` 和 `root_cause_analysis` 的分析约束。

团队级 Skill 合同：

```yaml
name: cube_data
description: Cube 数据分析
runner: cube_data
capabilities:
  - cube_query
input_schema: AnalysisPlan
output_type: EvidencePack
```

不调用 Cube 的 Skill 可以声明：

```yaml
name: general_chat
description: 通用对话
runner: general_chat
capabilities: []
input_schema: ChatRequest
output_type: ChatResponse
```

`capabilities` 决定 Skill 可获得哪些共享工具，并由运行时注入；模型不能任意调用未声明工具。

## 状态边界

顶层状态只保存跨 Skill 通用信息：

```text
question
thread_id
selected_skill
route_type
answer
events
```

Cube 专属状态继续保留在 Cube Data Skill 内部：

```text
AnalysisPlan
SemanticFrame
ResolvedPlan
CubeQuery
EvidencePack
```

这样不会要求邮件、知识库或其他 Skill 伪造 `AnalysisPlan`、`date_range` 或 Cube 字段。

## 路由规则

路由器输出结构化结果：

```json
{
  "route_type": "skill",
  "skill_name": "cube_data",
  "confidence": 0.96,
  "reason": "用户询问销售指标和时间范围"
}
```

路由器只负责选择 Skill，不负责生成 Cube Query。Skill 声明 `cube_query` 后，运行时才注入 Cube Capability。

## 迁移原则

1. 现有 Cube 流程先整体保留，封装成 `cube_data_skill`，并通过共享 `cube_query` Capability 执行。
2. 将 Cube 流程统一命名为 `build_cube_data_graph`，所有调用方直接使用新入口，不保留旧兼容入口。
3. 新增一个最小 `general_chat_skill` 验证“不加载 Cube 也能完成请求”。
4. 只有路由和 Skill 合同稳定后，才接入团队真实 Skill。
5. 不引入 Claim、Decision Trace、图数据库、向量数据库或正式身份认证。

## 验收标准

- “查询 2026 年 7 月销售额”仍走现有 Cube 流程并得到原有结果。
- “帮我写一封请假邮件”不初始化 Cube 查询，也不加载 Cube Semantic Context。
- 路由失败时返回澄清，不默认进入 Cube。
- 每个 Skill 只能获得自己在 Registry 声明的能力。
- 现有 Cube、根因分析、SSE、审计和 65 个测试不回归。
