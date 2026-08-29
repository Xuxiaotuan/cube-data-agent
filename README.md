# Cube Data Agent POC

Python + AgentScope + DeepSeek Flash + Cube + PostgreSQL。

这是一个 **AgentScope ReAct Agent + Cube 语义层的数据分析 POC**。用户只有一个对话入口：Agent 可以直接回答普通问题；遇到企业数据问题时，自主调用 `query_cube_data`。系统不再维护独立的 LLM Skill Router。

## 一张图看懂

[打开可交互架构图](docs/assets/agentscope-react-tool-architecture.html)

![AgentScope ReAct + Cube 架构](docs/assets/agentscope-react-tool-architecture.visual-check.1440x900.light.png)

```text
用户 → FastAPI / SSE → AgentScope ReActAgent
                           ├─ 不调用工具 → 普通回答
                           └─ query_cube_data
                                  ↓
                         Cube Semantic Model
                                  ↓
                    语义解析 → Skill Recipe → Validator
                                  ↓
                         Cube API → PostgreSQL
                                  ↓
                  EvidencePack → Agent 最终回答
                                  ↓
                 文字 + 图表/表格 + 来源 + 执行轨迹
```

| 组件 | 职责 |
|---|---|
| ReActAgent | 结合对话上下文判断直接回答还是调用工具，并生成最终回答 |
| AgentScope Toolkit | 向 Agent 暴露受控能力；当前注册 `query_cube_data` |
| Cube Workflow | 将数据问题编译成受治理的 Cube 查询并执行确定性分析 |
| Cube Semantic Model | 定义指标、维度、别名、口径和 `ai_context` |
| PostgreSQL | 保存销售、库存等业务事实数据 |
| EvidencePack | 保存 Query、原始结果和确定性计算结果，支持基础回放 |
| AnswerCard | 为网页组织文字、图表/表格、来源和执行轨迹 |

核心边界：**Agent 负责决策和表达；企业数据只能通过 `query_cube_data → Cube` 访问，模型不生成 SQL，也不能绕过 Validator。**

## 两种请求

普通问题不调用任何工具，ReActAgent 直接流式回答：

```text
用户：帮我写一封请假邮件
Agent：直接回答
```

数据问题由 Agent 发起 Tool Call。Cube 返回证据后，Agent 基于证据生成最终回答：

```text
用户：按区域查询 2026 年 7 月销售额
Agent：call query_cube_data
工具：Semantic Model → Skill Recipe → Validator → Cube → EvidencePack
Agent：依据 EvidencePack 回答
```

`销售额`、`区域` 等业务词来自 Cube 模型的 `ai_context`，不是 Python 里的字段名匹配：

```yaml
ai_context:
  definition: 已支付订单的成交金额，不含退款
  use_when: [用户询问订单成交金额]
  caveats: [不包含未完成订单]
```

这里不是只把 `ai_context` 塞进提示词：

| 层级 | 当前作用 |
|---|---|
| Cube 指标 SQL / filters | 定义真实计算公式和强制业务过滤，是指标口径的硬事实 |
| `definition`、`formula`、`use_when`、`do_not_use_when`、`caveats` | 帮助 Planner 选择正确业务对象，关键说明随 EvidencePack 返回供来源核查 |
| `required_time_range`、`allowed_granularities`、`forbidden_dimensions`、成员 `agent_policy.selectable` | 由 Validator 硬校验，模型无法绕过 |
| `supported_intents`、默认指标和默认时间维度 | 启动 Cube Workflow 时与 Skill Recipe 对账，不一致直接失败 |

因此 Cube Data Model 是计算口径来源，`ai_context` 是面向 Agent 的语义与治理补充。提示信息负责理解，关键规则进入确定性校验；来源详情会带上指标定义、限制、注意事项，以及 Cube 返回的模型版本（如果提供）。

相关实现：[Cube 销售模型](cube/model/sales.yml)、[语义索引](app/cube/catalog.py)、[查询校验器](app/cube/query.py)、[Cube 工作流](app/cube/workflow.py)。

## 多轮上下文

相同 `thread_id` 与相同请求身份（`role` + `region`）会保存：

- 用户消息和 Agent 最终回答；
- Cube 已确认的结构化语义上下文，例如指标、维度和时间范围。

不会保存 Agent 内部思考、工具协议消息、原始 EvidencePack 或图表载荷。数据追问同时利用对话历史和结构化语义：

```text
第 1 轮：按区域查询 2026 年 7 月销售额
第 2 轮：华南的数据是怎么来的？
```

不同身份即使复用同一个 `thread_id` 也不会共享历史。发送“重置”“重新开始”或“清空上下文”只会清除当前身份在该 `thread_id` 下的对话和语义上下文；已在执行的旧请求也不能把被清除的历史写回来。

SQLite 会保留完整的用户问题和 Agent 最终回答，但每轮只把最近的完整问答轮次送入模型，默认字符预算为 `8000`，可通过 `CONVERSATION_HISTORY_CHARACTER_BUDGET` 调整；超过预算的消息不会被截断，而是整轮移出模型上下文。单次用户问题最多 2000 个字符。字符预算是本项目的确定性保护上限，不等同于模型 Token 数；模型本身的总上下文窗口仍取决于 `.env` 中配置的模型与服务端。

## 网页输出

![数据回答、图表、表格、来源与执行轨迹](docs/assets/readme-data-trace-example.png)

![普通对话](docs/assets/readme-general-chat-example.png)

数据结果会合并成一个回答块：上方是结论，下方在支持时提供图表/原始表格切换。数字和表格行可打开对应 Query、筛选条件及原始结果；执行轨迹默认折叠。普通回答只显示流式文字，不生成空图表。

## SSE 接口

`POST /threads/{thread_id}/messages` 返回 `text/event-stream`：

| 事件 | 说明 |
|---|---|
| `status` | 当前阶段的人类可读状态 |
| `trace` | Agent、工具及数据工作流轨迹 |
| `text_delta` | 模型 Token/文本块增量 |
| `evidence` | 可回放的数据来源 |
| `visualization` | 图表定义 |
| `completed` | 最终答案、是否仍需澄清、结构化上下文和 AnswerCard |
| `failed` | 脱敏错误码与提示，并终止本轮 |

前端只依赖上述公开事件，不依赖 AgentScope 内部消息格式，也不会展示模型私有思维链。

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

真实 AgentScope 路由评测默认不随单测调用外部模型，需要显式执行。当前评测集包含 32 个普通问答、企业数据、提示注入和多轮追问样本：

```bash
RUN_LIVE_LLM_EVALS=1 pytest -q tests/evals/test_agentscope_routing_live.py
```

打开 <http://localhost:8000/>。数据问答需要 Cube/PostgreSQL；所有模型回答需要有效的 DeepSeek 配置。密钥只放在本地 `.env`，不要提交；新环境可复制 `.env.example`。

Compose 默认使用固定的 ARM64 CubeStore 镜像；x86_64 环境按 `.env.example` 设置 `CUBESTORE_IMAGE`。这是因为 CubeStore 上游当前没有同时包含 AMD64 与 ARM64 的单一版本清单。Cube、CubeStore 和 PostgreSQL 均使用不可变 digest，避免 `latest` 漂移。

| 服务 | 地址 |
|---|---|
| Web / API | `localhost:8000` |
| Cube API | `localhost:4000` |
| PostgreSQL | `localhost:5432` |

`GET /healthz` 只检查应用进程存活；`GET /readyz` 会实际读取 Cube 元数据，Cube 不可用时返回 `503`。GitHub Actions 只运行不依赖外部模型和容器的离线测试与 Ruff，真实 DeepSeek 路由和 Cube 端到端测试仍需显式执行。

## 代码阅读顺序

1. [app/api.py](app/api.py)：HTTP 请求如何进入运行时并转成 SSE。
2. [app/agent/agentscope_runtime.py](app/agent/agentscope_runtime.py)：ReActAgent、Toolkit、流式输出和最终状态。
3. [app/agent/session_store.py](app/agent/session_store.py)：对话和结构化语义上下文如何保存。
4. [app/cube/capability.py](app/cube/capability.py)：`query_cube_data` 如何进入 Cube 能力。
5. [app/cube/workflow.py](app/cube/workflow.py)：语义解析、业务 Skill、查询校验、执行和分析。
6. [app/presentation.py](app/presentation.py)：EvidencePack 如何变成网页结果。
7. [app/static/app.js](app/static/app.js)：前端如何消费流式事件。

## 当前能力边界

- 销售域支持指标查询、趋势、拆分、期间对比和根因分析；库存域当前只支持期末快照查询与拆分，按所选期间的期末日计算，不会累计每日快照。库存趋势需要“每个时间桶取最后快照”的独立口径，当前明确不开放。根因分析会将完整选择期间与紧邻的等长日历期间对比，但本项目并不是任意数据库问答。
- Cube 是当前唯一企业数据入口；普通问答不调用 Cube。
- Cube Workflow 内的业务 Skill 是受控分析 Recipe，不是顶层对话 Router。
- 新团队能力应注册为 AgentScope Tool；复杂能力可以封装为专用 Agent 后再以 Tool/Handoff 接入。
- EvidencePack 提供 Query、Result 和计算结果的基础回放，不是逐句 Claim/Decision Provenance。
- `x-role` / `x-region` 是开发和演示护栏，不是正式 OIDC/JWT 认证。
- AgentScope 的内部工具协议不会直接暴露给前端；公开 SSE 仍是 POC 协议。

当前设计说明：[AgentScope ReAct Tool Architecture](docs/superpowers/specs/2026-08-29-agentscope-react-tool-design.md)。
