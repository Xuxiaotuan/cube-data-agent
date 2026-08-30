# Cube Data Agent POC

这是一个 **AgentScope + Cube + PostgreSQL Palantir-style Local Ontology POC**。

用户从对话或业务语义工作区进入。AgentScope ReActAgent 可以直接回答普通问题，也可以自主调用受控团队工具，其中 Ontology 工具只读。Cube 是分析指标和数字的唯一入口；Local Ontology 管理已发布的业务对象、关系、事件、Cube Binding 和受控 Action。模型不生成 SQL，普通问答也不会被强制路由到 Cube。

## 架构

```mermaid
flowchart LR
    U["User"] --> API["FastAPI SSE"]
    API --> AG["AgentScope ReActAgent"]
    AG --> CHAT["Direct answer"]
    AG --> TK["Team Toolkit"]
    TK --> CUBE["Cube Semantic Layer"]
    TK --> ONT["Local Ontology"]
    CUBE --> FACTS["PostgreSQL analytics"]
    ONT --> OBJECTS["PostgreSQL ontology"]
    CUBE --> HYBRID["Hybrid Evidence"]
    ONT --> HYBRID
    HYBRID --> ANSWER["AnswerCard"]
    HYBRID --> PROPOSAL["Action proposal"]
    PROPOSAL --> CONFIRM["Signed JWT confirmation"]
    CONFIRM --> ONT
```

| 组件 | 唯一职责 |
|---|---|
| AgentScope ReActAgent | 结合会话上下文决定直接回答或调用工具，并流式生成最终回答 |
| Team Toolkit | 注册 Cube、Ontology、Hybrid Evidence 和 Action Proposal 工具 |
| Cube Semantic Layer | 定义指标、维度、口径、权限和查询约束，生成受治理的 Cube Query |
| Local Ontology | 保存对象、关系、事件、Binding、认证指标引用和已确认的业务动作 |
| Hybrid Evidence | 校验时间、Binding、Cube 行和 Ontology 证据之间的引用关系 |
| ActionService | 保存建议状态；只有独立 HTTP 命令可以确认、取消或对账 |
| AnswerCard | 组织结论、图表或表格、可点击来源和默认折叠的执行轨迹 |

Local Ontology 只访问 `ontology` schema。专用 `ontology_app` 角色不是 owner、superuser 或 `BYPASSRLS`，并被禁止读取 `analytics`。Cube 仍是销售额、库存等分析数字的唯一权威。

## 对话路径

```text
普通问题
  -> ReActAgent 直接流式回答

数据问题
  -> query_cube_data
  -> Semantic Model -> Skill Recipe -> Validator -> Cube -> EvidencePack
  -> 依据证据回答

业务对象问题
  -> ontology_search / ontology_context / ontology_events
  -> PostgreSQL RLS 过滤后的对象、关系和事件

联合分析
  -> Cube Evidence + Ontology Evidence + Dimension Binding
  -> finalize_hybrid_analysis
  -> Fact / Association / Hypothesis / Recommendation

业务动作
  -> Agent 只生成 campaign_review 建议
  -> 用户通过签名 JWT 调用确认接口
  -> Local Ontology 幂等写入 campaign_review
```

联合分析可以证明数字事实、时间重叠和业务关联，但不会把相关性写成已证实因果。Fact 和 Association 不接受模型自由文本，而是由 `fact_kind`、`relationship_kind` 和证据引用确定性生成；Hypothesis 与 Recommendation 始终分别显示为“待确认假设”和“建议”。EvidencePack 支持 Query、Result 和确定性计算回放；Hybrid Evidence 支持 Claim 到 Cube 行、对象和事件的引用，但不等同于自然语言逐句 Provenance，也不会公开模型私有思维链。

## 业务语义治理

```text
对话来源 -> 业务语义详情 -> 修订草稿 -> 审核发布
        -> 重新提问 -> 新 Hybrid Evidence -> 新结构化结论
```

草稿和待审核修订不会进入 AgentScope 检索或 Hybrid Evidence。编辑者通过签名 JWT 创建并提交修订，独立审核者批准后原子发布新版本；用户重新提问才会基于新证据生成新结论。来源 ID 保留在 AnswerCard 中，可直接打开业务语义详情。

如果 Agent 同时读取 Cube 与 Ontology、但没有完成 `finalize_hybrid_analysis`，系统不会发布模型生成的关联或因果判断，而是降级为仅展示已验证的 Cube 结果。

业务语义工作区把对象、关系、事件和 Cube Binding 放在同一张三层拓扑图中。全局概览适合看整体关系；语义视图、搜索和节点聚焦用于拆开较大的图。单次最多展示 30 个节点，超过后要求继续搜索或切换视图，避免节点和连线堆叠。点击节点或关系会在右侧打开版本、有效期、证据和治理操作。

## 网页输出

![真实联合分析对话：结论、Claim、图表、来源与折叠执行轨迹](docs/assets/readme-hybrid-conversation.png)

![业务语义拓扑：对象、事件、关系和 Cube 语义](docs/assets/readme-ontology-topology.png)

数据回答在同一个 AI 消息块中展示结论和一个可切换的数据区域。只有数据形状支持时才显示柱状图、折线图或饼图；原始表格始终可核查。指标、维度和数据集标题使用业务名称，数字、表格行和 Claim 可以打开对应 Query、口径、筛选条件和对象或事件来源。执行轨迹默认折叠。普通回答只显示流式文字。

## SSE 与会话

`POST /threads/{thread_id}/messages` 返回 `text/event-stream`：

| 事件 | 内容 |
|---|---|
| `status` | 当前阶段的人类可读状态 |
| `trace` | Agent、工具和数据工作流步骤，不含私有思维链 |
| `text_delta` | 模型 Token 或文本块增量 |
| `evidence` | 可回放来源 |
| `visualization` | 前端可用的图表定义 |
| `completed` | 最终答案、结构化上下文、AnswerCard 和可选 Action Proposal |
| `failed` | 脱敏错误码与提示，并终止本轮 |

相同 `thread_id` 和相同身份会保存用户问题、Agent 最终回答及已确认的结构化语义上下文。不会保存私有思维、工具协议消息和原始图表载荷。默认每轮向模型恢复最近的完整问答，字符预算为 `8000`；单次用户问题最多 `2000` 个字符。不同 tenant、subject、role 或 region 不共享历史。

网页在当前标签页的 `sessionStorage` 中保存 `thread_id`。同一标签页刷新后可以继续此前上下文，但不会把旧 AnswerCard 重新绘制到页面；关闭标签页后会创建新的网页会话。一个包含明确时间和指标或维度的完整新问题会从干净的分析上下文开始，不继承上一轮筛选；“继续查看”或只补充时间仍会沿用已确认上下文。

## 身份、权限与 Action

- 开发环境允许用 `x-role`、`x-region`、`x-subject` 和 `x-tenant` 模拟普通对话身份。
- Action 读取和命令始终要求签名 Bearer JWT；Token 必须包含稳定 `sub`、`tenant`、角色和相应 scope。
- `GET /actions/{id}` 需要 `action:read`。
- `POST /actions/{id}/confirm` 需要 `action:confirm` 和当前 `expected_version`。
- `POST /actions/{id}/cancel` 需要 `action:cancel`。
- `POST /actions/{id}/reconcile` 需要 `action:reconcile`。
- Tenant、创建者身份、乐观版本和 PostgreSQL 幂等键共同约束 Action；Agent 没有确认工具。
- Ontology 读取需要 `ontology:read`，修订草稿与提交需要 `ontology:edit`，批准或拒绝需要 `ontology:approve`；作者不能审核自己的修订，治理命令不会注册为 Agent 工具。

这里的 HS256 JWT 是 POC 身份边界，不包含企业 OIDC 登录、密钥轮换或 IdP 集成。网页 Token 只保存在当前页面内存，刷新后丢失。

## 本地运行

```bash
conda activate xxt
python -m pip install -e '.[dev]'
cp .env.example .env
# 在本地 .env 填写 DEEPSEEK_API_KEY，不要提交密钥
docker compose up -d
APP_ENV=development uvicorn app.api:app --host 127.0.0.1 --port 8000
```

首次创建 PostgreSQL volume 时，Compose 会自动执行两个初始化脚本。已有 volume 不会重新执行新增脚本，需要显式应用幂等迁移；应用会要求 Local Ontology schema v3，缺少完整约束的旧 volume 不会通过 readiness：

```bash
docker compose exec -T postgres psql -U analytics -d analytics < data/local_ontology.sql
```

服务地址：Web/API `localhost:8000`、Cube API `localhost:4000`、PostgreSQL `localhost:5432`。`GET /healthz` 只表示进程存活；`GET /readyz` 会真实探测 Cube 和 Local Ontology，任何一项失败都返回 HTTP 503。

`APP_ENV=development` 时，业务语义页面显示“编辑者 / 审核者”本地演示身份切换；生产模式不会暴露该入口，仍必须由登录集成注入签名 Bearer Token。

`.env.example` 和 Compose 中的数据库密码只用于本机演示，PostgreSQL 与 Cube 端口只绑定 `127.0.0.1`。业务事件日期按 `Asia/Shanghai` 解释。实际部署必须使用 secret manager 和正式 migration。ActionStore、AuditStore 和 SessionStore 当前仍是 SQLite，不适合作为多进程或多副本生产存储。

## 验收

离线测试、静态检查和锁文件检查：

```bash
conda run -n xxt pytest -q
conda run -n xxt ruff check .
conda run -n xxt python -m compileall -q app tests
node --check app/static/app.js
node tests/static_app_action_test.mjs
node tests/static_ontology_governance_test.mjs
uv lock --check
docker compose config --quiet
```

真实 PostgreSQL、Cube、ASGI/SSE 和受控 Action 垂直切片：

```bash
RUN_LOCAL_ONTOLOGY_EVALS=1 conda run -n xxt pytest -q \
  tests/test_postgres_ontology_gateway.py \
  tests/test_ontology_runtime.py \
  tests/test_api.py \
  tests/test_ontology_governance_api.py \
  tests/test_local_ontology_verification.py \
  tests/evals/test_local_ontology_vertical.py \
  tests/evals/test_l5_vertical_slice.py \
  tests/evals/test_l5_http_flow.py \
  tests/contracts/test_cube_frozen_contract.py
```

真实 DeepSeek 自主联合分析单独评估，不和确定性验收混在一起：

```bash
RUN_LIVE_LLM_EVALS=1 RUN_LOCAL_ONTOLOGY_EVALS=1 \
  conda run -n xxt pytest -q -rx tests/evals/test_local_ontology_live_llm.py
```

GitHub Actions 只执行 locked install、默认离线 pytest 和 Ruff；它不启动真实容器，也不调用外部模型。

## 代码阅读顺序

1. [app/api.py](app/api.py)：应用生命周期、SSE、readiness 和 Action API。
2. [app/agent/agentscope_runtime.py](app/agent/agentscope_runtime.py)：ReActAgent、Toolkit 和流式终态。
3. [app/agent/toolkit_factory.py](app/agent/toolkit_factory.py)：团队工具注册。
4. [app/cube/workflow.py](app/cube/workflow.py)：Cube 语义查询和确定性分析。
5. [app/infrastructure/postgres_ontology_gateway.py](app/infrastructure/postgres_ontology_gateway.py)：唯一 Local Ontology 数据库适配器。
6. [app/ontology/runtime.py](app/ontology/runtime.py)：Local Ontology、Capability 和 ActionService 装配。
7. [app/evidence/composer.py](app/evidence/composer.py)：Hybrid Evidence 和 Claim 校验。
8. [app/actions/service.py](app/actions/service.py)：显式确认、幂等和状态机。

## 能力边界

- 销售域支持指标查询、趋势、拆分、期间对比和根因分析；库存域当前支持期末快照查询与拆分，不开放需要独立口径的库存趋势。
- Cube Data Model 的 SQL、filters 和 Validator 才是硬口径；`ai_context` 帮助模型选择指标和理解限制，不能替代确定性规则。
- Local Ontology 当前覆盖 Region、ProductCategory、Campaign、关系、事件、Binding、Metric Reference 和 `campaign_review`，不是通用企业本体平台。
- Cube Workflow 中的业务 Skill 是受控分析 Recipe，不是顶层对话 Router；其他团队能力应注册为 AgentScope Tool。
- 公共 SSE 是 POC 协议；正式对外版本化、分布式持久化、完整认证、监控和高可用不在当前实现内。

当前设计说明：[Local Ontology Design](docs/superpowers/specs/2026-08-30-local-ontology-design.md) 与 [Ontology Governance Workbench Design](docs/superpowers/specs/2026-08-30-ontology-governance-workbench-design.md)。
