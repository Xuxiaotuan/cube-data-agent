# AgentScope 重构设计

## 目标

在独立分支中将当前项目的 LangGraph 编排层替换为 AgentScope，同时保留已经验证的业务能力：Cube 语义层、Team Skill 路由、Python 确定性分析、EvidencePack、来源回放、普通问答、FastAPI/SSE 和现有网页交互。

本次不是新增通用 Agent 平台，也不保留 LangGraph 兼容模式。完成后，运行时、状态、记忆和事件流只有 AgentScope 一套实现。

## 当前事实与约束

- 当前入口是 `app/api.py`，通过 `build_team_orchestrator` 调用 LangGraph。
- Cube 查询能力已经独立在 `app/cube/`，Skill 配置在 `skills/`，这些模块不应因编排迁移而重写。
- 前端依赖 `status`、`trace`、`evidence`、`visualization`、`text_delta`、`completed` 和 `failed` SSE 事件。
- 用户问题单次长度限制、请求身份护栏和 Cube 权限检查保持不变。
- 目标 Python 版本为 3.11；AgentScope 官方要求 Python 3.10+，其核心通信模型是 `Msg`，并提供 Agent、Pipeline、MsgHub 和异步流能力。

## 方案

采用直接替换方案：

```text
HTTP 请求
  -> AgentScope Runtime
  -> Team Skill Router
  -> 普通问答 Agent 或 Cube Skill Runner
  -> EvidencePack / AnswerCard
  -> 统一事件适配器
  -> SSE
```

AgentScope 只负责 Agent 生命周期、消息交换、流程执行和运行事件；Cube、Skill、权限、审计和展示数据仍由现有领域模块负责。这样可以把“如何编排”与“数据如何定义和执行”分开。

## 组件设计

### Runtime

新增一个项目内的 AgentScope runtime 模块，负责：

1. 接收 `question`、`thread_id` 和 `request_principal`；
2. 创建或恢复会话消息；
3. 调用路由 Agent；
4. 执行选中的 Skill；
5. 汇总最终 `AgentState`/`AnswerCard` 所需字段；
6. 产出统一的内部事件。

不把 Cube 查询细节塞进通用 Agent prompt。Cube Skill 继续通过已有 `CapabilityRegistry` 获取 `CubeCapability`。

### 路由与 Skill

保留现有 `SkillRouter`、`TeamSkillRegistry` 和 `CapabilityRegistry` 的业务契约。AgentScope 路由 Agent 输出一个严格结构化的 skill 名称和必要参数；运行时按名称调用已有 runner：

- `general_chat`：普通对话，不强制调用 Cube；
- `cube_data`：调用 Cube 语义查询、验证、执行和分析；
- 未来团队 Skill：只要注册 runner，即可不调用 Cube。

### 记忆

会话记忆只保留用户消息和系统需要的结构化上下文，不把 AI 最终回答写回“用户问题上下文”。每个 `thread_id` 维护：

- 用户消息序列；
- 当前请求身份；
- 必要的结构化分析上下文（如时间范围、区域、指标）；
- 最近一次可复用的查询语义。

EvidencePack 和 AI 回答作为当前轮输出展示与审计数据，不作为下一轮自动拼接的自然语言历史。

### 事件与 SSE

内部事件统一为：

```text
run_started
status
trace_step
text_delta
evidence
visualization
completed
failed
```

AgentScope 的消息/流事件通过一个适配器转换为上述事件。前端协议不再暴露 LangGraph 的 `astream_events` 字段，也不依赖 `langgraph_node`。`text_delta` 必须在模型生成时逐块发送；结构化结果在可用时分别发送，最后发送 `completed`；异常发送 `failed`。

### 失败处理

- 路由无法确定：返回澄清消息，不调用 Cube；
- Skill 不存在或能力未注册：返回明确错误并记录 trace；
- Cube/数据库失败：保留错误来源和请求标识，不生成无证据结论；
- 流中断：前端显示已收到的内容，并允许同一 `thread_id` 重试；
- AgentScope 运行时异常：统一转换为 `failed` 事件，避免泄露密钥和内部堆栈。

## 文件迁移边界

### 新增或重写

- `app/agent/agentscope_runtime.py`：AgentScope runtime 和消息流；
- `app/agent/agentscope_events.py`：内部事件到 SSE 的适配；
- `app/agent/agentscope_agents.py`：路由、普通问答和 Skill 调度 Agent；
- 相关测试文件。

### 修改

- `app/api.py`：调用 AgentScope runtime，保留现有 SSE 事件名称；
- `app/state.py`：移除 LangGraph checkpointer，接入 AgentScope 会话存储；
- `app/agent/capabilities.py`：去除 LangChain `RunnableConfig` 类型耦合；
- `pyproject.toml`：加入 AgentScope，移除 LangGraph、LangChain 和 LangGraph checkpoint 依赖（仅在代码迁移完成后删除）。

### 保留

- `app/cube/`、`app/analysis/`、`app/presentation.py`、`app/audit.py`；
- `app/agent/router.py`、`app/agent/team_skills.py` 的业务配置契约；
- `skills/`、`cube/model/`、Docker/Postgres 配置；
- 前端展示结构和用户问题长度限制。

### 删除

- `app/agent/graph.py`、`app/agent/orchestrator.py`、`app/agent/subgraphs/`；
- 所有 LangGraph 专用事件映射、StateGraph 构建和 checkpoint 代码；
- LangGraph/LangChain 依赖及对应的兼容测试。

## 验收标准

1. `pytest` 全量通过，覆盖普通问答、Cube 查询、Skill 路由、上下文续问、EvidencePack、SSE 和错误路径。
2. `ruff check .`、`node --check app/static/app.js` 和 `git diff --check` 通过。
3. 普通问题不触发 Cube；Cube 问题仍经过 Semantic Model、Validator、Executor 和 EvidencePack。
4. 连续两轮对话可复用用户问题中的结构化上下文，但不会把上一轮 AI 回答当作用户事实写入上下文。
5. 前端能收到逐块 `text_delta`，并正确显示 trace、来源、图表和最终回答。
6. `rg -n "langgraph|langchain" app pyproject.toml tests` 无运行时代码残留（文档迁移说明除外）。
7. README 更新为 AgentScope 架构，并包含一段真实的普通问答和一段 Cube 查询示例。

## 不在本次范围

- 不增加 Claim/Decision Trace、OIDC/JWT、通用插件市场或新的数据源；
- 不重写 Cube 模型、指标口径和现有 Skill；
- 不改变前端视觉设计，只修复因事件协议变化造成的显示问题；
- 不在 `main` 上直接开发，不做强制推送。

## 参考

- AgentScope 官方文档：<https://doc.agentscope.io/>
- AgentScope Pipeline/MsgHub：<https://doc.agentscope.io/tutorial/task_pipeline.html>
- AgentScope GitHub：<https://github.com/agentscope-ai/agentscope>
