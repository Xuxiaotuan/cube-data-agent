# Cube Data Agent POC

Python + AgentScope + DeepSeek Flash + Cube + PostgreSQL。

这是一个 **AgentScope + Cube-first 的通用对话入口**。AgentScope 负责消息、会话、Team Skill 路由和运行事件；`cube_data` Skill 以 Cube 作为受治理的数据入口；`general_chat` 处理普通问答，不会调用 Cube。

Cube-first 的含义是：只要进入数据分析 Skill，指标、维度和查询都从 Cube 语义模型出发，并经校验后执行；它不意味着每个问题都必须查询 Cube。

## 架构与请求流程

```text
用户 / CLI / 网页
        ↓
FastAPI + SSE
        ↓
AgentScope Runtime ──→ SessionStore（仅用户消息 + 结构化上下文）
        ↓
Team Skill Router
   ┌────┴─────────────────────────────────┐
   │                                      │
general_chat                          cube_data
   │                                      │
LLM 文字回答                    Cube 语义模型 → 校验 → 执行
   │                                      │
   └────────────── AnswerCard / SSE ──────┤
                                          ↓
                                  Cube → PostgreSQL
                                          ↓
                                   EvidencePack / 审计
```

![总体架构](docs/assets/cube-data-agent-readme-overview.png)

![一次请求流程](docs/assets/cube-data-agent-readme-request-flow.png)

| 组件 | 作用 |
|---|---|
| AgentScope Runtime | 消息边界、会话、Skill 路由、执行和内部运行事件 |
| Team Skill | 选择 `cube_data`、`general_chat` 或后续注册的团队能力 |
| Cube | 数据 Skill 的指标口径、维度语义和查询入口 |
| PostgreSQL | 保存业务事实数据 |
| Python Workflow | 对 Cube 查询做确定性编译、校验、执行与分析 |
| EvidencePack | 保存可回放的查询、结果和计算证据 |
| AnswerCard | 供网页展示的结论、表格、图表、来源和轨迹 |

关键原则：**模型负责理解、路由和表达；数据问题必须由 Cube 和 Validator 约束、执行与留证。**

## 两类请求

普通问题会被路由到 `general_chat`，不会加载 Cube 元数据、生成 Cube Query 或展示数据表格：

```text
帮我写一封请假邮件
→ general_chat
→ LLM 流式文字回答
```

数据问题会进入 `cube_data`。该 Skill 经过 Cube 语义模型、业务 Skill 选择、查询校验、执行、确定性分析和 EvidencePack：

```text
按区域查询 2026 年 7 月销售额
→ cube_data
→ Semantic Model → Skill → Validator → Cube → PostgreSQL
→ EvidencePack → AnswerCard
```

`销售额`、`区域` 等业务词来自 Cube 模型的 `meta.ai_context`，而不是在 Python 中写死：

```yaml
ai_context:
  aliases: [销售额, 成交额]
  definition: 已支付订单的成交金额，不含退款
  use_when: [用户询问订单成交金额]
```

相关实现：[Cube 销售模型](cube/model/sales.yml)、[语义索引](app/cube/catalog.py)、[查询校验器](app/cube/query.py)、[Cube 工作流](app/cube/workflow.py)。

## 多轮上下文

相同 `thread_id` 会延续会话，但持久化内容严格分层：

- 会保存用户消息序列、当前请求身份，以及可复用的结构化上下文（如 `last_question`、`last_skill`、`semantic_context` 和澄清状态）。
- 不会把 AI 最终回答、EvidencePack、图表或表格写回“用户问题上下文”；它们仅作为本轮输出和审计数据。
- 每轮请求都会重新路由。一个线程可以先查询数据，再进行普通聊天；普通聊天不会自动继承上一轮的图表或表格。

例如：

```text
第 1 轮：查询 2026 年 7 月销售额
第 2 轮：换成华东看看
```

第 2 轮可以复用第 1 轮确认过的结构化语义，但不能把模型上一轮的自然语言回答当成用户事实。

当前限制：单次用户问题最多 2000 个字符；更换 `thread_id` 或发送“重置 / 重新开始 / 清空上下文”即可开始新会话。最终可用上下文窗口由 `.env` 中配置的模型与服务端决定。

## SSE 协议

`POST /threads/{thread_id}/messages` 返回 `text/event-stream`。每个事件都包含 `run_id` 和 `thread_id`，并使用以下公开事件名：

| 事件 | 说明 |
|---|---|
| `status` | 当前阶段的人类可读状态 |
| `trace` | 路由或 Skill 执行轨迹 |
| `text_delta` | 模型生成时逐块发送的文本 |
| `evidence` | 可回放的数据来源 |
| `visualization` | 图表定义 |
| `completed` | 本轮最终答案、结构化上下文和 AnswerCard |
| `failed` | 脱敏后的错误码与提示；终止本轮流 |

结构化结果在可用时分别发送，最后以 `completed` 收束；若运行失败则以 `failed` 收束。前端不依赖运行时内部事件字段。

## 真实网页示例

![数据问答、图表、表格与执行轨迹](docs/assets/readme-data-trace-example.png)

![普通对话](docs/assets/readme-general-chat-example.png)

上述截图来自本地 Docker Cube、PostgreSQL 和 DeepSeek 配置；数据快照变化后，数值可能不同。

## 本地运行

```bash
conda activate xxt
python -m pip install -e '.[dev]'
docker compose up -d
pytest -q
ruff check .
node --check app/static/app.js
python -m app.cli smoke
uvicorn app.api:app --reload
```

打开 <http://localhost:8000/> 使用网页对话。

`python -m app.cli smoke` 和网页数据问答需要可用的 Cube/PostgreSQL 服务；普通问答还需要有效的 DeepSeek 配置。密钥只放在本地 `.env`，不要提交；新环境可复制 `.env.example`。

本地服务：

| 服务 | 地址 |
|---|---|
| PostgreSQL | `localhost:5432` |
| Cube API | `localhost:4000` |
| Cube Store | Docker 内部服务 |

## 代码阅读顺序

1. [app/api.py](app/api.py)：请求如何进入运行时并以 SSE 返回。
2. [app/agent/agentscope_runtime.py](app/agent/agentscope_runtime.py)：Team Skill 如何被路由、执行并产生事件。
3. [app/agent/session_store.py](app/agent/session_store.py)：用户消息和结构化上下文如何保存。
4. [skills/team_catalog.yaml](skills/team_catalog.yaml)：有哪些团队 Skill，以及各自声明的 capability。
5. [app/cube/workflow.py](app/cube/workflow.py)：数据问题如何经过 Cube 语义、校验、执行与分析。
6. [app/presentation.py](app/presentation.py)：EvidencePack 如何变成网页结果。
7. [app/static/app.js](app/static/app.js)：前端如何消费流式事件。

## 当前边界

- 当前 POC 覆盖销售、库存、根因分析和通用对话；
- Cube 是 `cube_data` Skill 的数据入口，其他 Team Skill 可以独立运行，也可在声明 capability 后复用 Cube；
- EvidencePack 支持 Query、Result 和计算结果基础回放，不是逐句 Claim Provenance；
- `x-role` / `x-region` 是开发和演示护栏，不是 OIDC/JWT；
- 当前 Skill Runtime 支持已有业务域和 Executor 的配置扩展，不定位为通用插件平台。

完整设计见：[AgentScope 重构设计](docs/superpowers/specs/2026-08-29-agentscope-refactor-design.md)。
