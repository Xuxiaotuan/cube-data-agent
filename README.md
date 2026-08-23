# Cube Data Agent POC

Python + LangGraph + DeepSeek Flash + Cube + PostgreSQL。

这是一个**通用对话入口**：LangGraph 负责路由、状态和流程；Team Skill 决定使用什么能力；需要企业数据时才调用 Cube；普通问题不调用 Cube。

## 先记住这一张图

```text
用户问题
   ↓
Team Router
   ├─ 普通问题 → general_chat → LLM → 文字回答
   │
   └─ 数据问题 → cube_data
                  ↓
        Cube Semantic Model
                  ↓
             业务 Skill
                  ↓
          查询编译与校验
                  ↓
              Cube → PostgreSQL
                  ↓
             EvidencePack
                  ↓
              AnswerCard → 网页
```

![总体架构](docs/assets/cube-data-agent-readme-overview.png)

![一次请求的 LangGraph 流程](docs/assets/cube-data-agent-readme-request-flow.png)

## 各组件负责什么

| 组件 | 作用 |
|---|---|
| LangGraph | 路由、节点流程、状态和原生 SSE 事件 |
| Team Skill | 判断使用 `cube_data`、`general_chat` 或其他团队能力 |
| Business Skill | 定义销售、库存、根因分析等具体方法 |
| Cube | 指标口径、维度语义和查询入口 |
| PostgreSQL | 保存业务事实数据 |
| EvidencePack | 保存查询、结果和确定性计算证据 |
| AnswerCard | 给网页展示的结论、表格、图表和来源 |

关键原则：**LLM 负责理解和规划，Cube 与 Validator 负责约束和执行。**

## 一个真实问题如何执行

用户输入：

```text
按区域查询 2026 年 7 月销售额
```

请求入口：

```text
POST http://localhost:8000/threads/demo/messages
```

内部路径：

```text
route_request → dispatch_skill(cube_data)
→ classify_turn → understand_question → apply_turn_operation
→ select_skill(sales_analytics) → resolve_members
→ compile_and_validate → Cube → PostgreSQL
→ analyze_results → EvidencePack → AnswerCard
```

语义解析不是 Python 写死的。`销售额`、`区域` 等业务词来自 Cube 模型的 `meta.ai_context`：

```yaml
ai_context:
  aliases: [销售额, 成交额]
  definition: 已支付订单的成交金额，不含退款
  use_when: [用户询问订单成交金额]
```

对应文件：

- [Cube 销售模型](cube/model/sales.yml)
- [语义索引](app/cube/catalog.py)
- [查询校验器](app/cube/query.py)
- [Cube LangGraph 子图](app/agent/graph.py)

最终结果会在网页中展示为：

```text
AI 结论 + Markdown
图表 / 原始表格切换
数据来源和 Query
折叠的执行轨迹
```

回答文本也是真正的 Token 流式输出：后端通过 LangGraph custom event 转发模型片段，API 转成 SSE `text_delta`，网页收到片段后立即追加显示。路由、结构化计划和查询结果仍按完整对象传输，不把半成品 JSON 展示给用户。

## 普通对话不会调用 Cube

```text
帮我写一封请假邮件
→ general_chat
→ LLM Answer
```

`general_chat` 没有 `cube_query` capability，因此不会加载 Cube、生成 Cube Query 或展示数据表格。Team Skill 配置见：[skills/team_catalog.yaml](skills/team_catalog.yaml)。

同一个 `thread_id` 可以先查数据、再进行普通聊天。每一轮都会重新路由，普通回答不会继承上一轮的图表和表格。

## 多轮上下文

LangGraph 使用 SQLite Checkpointer 保存线程状态。相同 `thread_id` 可以延续上下文，例如：

```text
第 1 轮：查询 2026 年 7 月销售额
第 2 轮：换成华东看看
```

系统保存的是紧凑的结构化上下文：

```text
last_question
last_skill
semantic_context
pending_clarification
```

不会把完整上一轮回答重新塞入提示词。

当前限制：

- 单次用户问题最多 2000 个字符；
- 应用层没有额外固定总轮数或总 Token 上限；
- 最终上下文窗口由 `.env` 中配置的 DeepSeek 模型及服务端决定；
- 更换 `thread_id` 或发送“重置 / 重新开始 / 清空上下文”即可开始新对话。

## 真实网页示例

![数据问答、图表、表格与执行轨迹](docs/assets/readme-data-trace-example.png)

![普通对话](docs/assets/readme-general-chat-example.png)

以上示例来自本地 Docker Cube、PostgreSQL 和 DeepSeek 配置，不是 Fake LLM 或模拟结果。数据快照变化后，数值可能不同。

## 本地运行

```bash
conda activate xxt
python -m pip install -e '.[dev]'
docker compose up -d
pytest
python -m app.cli smoke
uvicorn app.api:app --reload
```

打开 <http://localhost:8000/> 使用网页对话。

本地服务：

| 服务 | 地址 |
|---|---|
| PostgreSQL | `localhost:5432` |
| Cube API | `localhost:4000` |
| Cube Store | Docker 内部服务 |

密钥只放在本地 `.env`，不要提交到 Git；新环境可复制 `.env.example`。

## 代码阅读顺序

建议只沿着一条请求学习：

1. [app/api.py](app/api.py)：用户请求如何进入 LangGraph，并通过 SSE 返回。
2. [app/agent/orchestrator.py](app/agent/orchestrator.py)：Team Router 如何选择能力并保存上下文。
3. [skills/team_catalog.yaml](skills/team_catalog.yaml)：有哪些团队 Skill。
4. [skills/catalog.yaml](skills/catalog.yaml)：业务 Skill 如何约束分析方法。
5. [cube/model/sales.yml](cube/model/sales.yml)：Cube 如何描述指标、维度和 `ai_context`。
6. [app/agent/graph.py](app/agent/graph.py)：数据问题如何经过 LangGraph 子图。
7. [app/presentation.py](app/presentation.py)：EvidencePack 如何变成网页结果。
8. [app/streaming.py](app/streaming.py)：模型 Token 如何转换为 LangGraph custom event。
9. [app/static/app.js](app/static/app.js)：前端如何消费流式事件。

## 当前边界

- 当前 POC 覆盖销售、库存、根因分析和通用对话；
- Cube 是 `cube_data` Skill 的数据入口，但其他 Team Skill 可以独立运行，也可以声明后复用 Cube；
- EvidencePack 支持 Query、Result 和计算结果基础回放，不是逐句 Claim Provenance；
- 原生 LangGraph SSE 是 POC 阶段实验协议；
- `x-role` / `x-region` 只是开发和演示护栏，不是 OIDC/JWT；
- 当前 Skill Runtime 支持已有业务域和 Executor 的配置扩展，不定位为通用插件平台。

## 最近一次验证记录

最近一次代码提交的验证结果：

```text
pytest -q              81 passed
ruff check .           passed
node --check app.js    passed
python -m app.cli smoke passed
```

完整技术方案和详细对话记录见：[docs/data-agent-cube-poc-技术方案.md](docs/data-agent-cube-poc-技术方案.md)。
