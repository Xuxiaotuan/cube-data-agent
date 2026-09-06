# Cube Data Agent POC

这是一个 **AgentScope + Cube + PostgreSQL Palantir-style Local Ontology POC**。

用户从对话或业务语义工作区进入。AgentScope ReActAgent 可以直接回答普通问题，也可以自主调用受控团队工具，其中 Ontology 工具只读。Cube 是分析指标和数字的唯一入口；Local Ontology 管理已发布的业务对象、关系、事件、Cube Binding 和受控 Action。模型不生成 SQL，普通问答也不会被强制路由到 Cube。

## 架构

```mermaid
flowchart LR
    U["User"] --> API["FastAPI SSE"]
    API --> AG["AgentScope ReActAgent"]
    AG --> CHAT["Direct answer"]
    MAN["Published Semantic Manifest"] --> CTX["Pinned OntologyContext"]
    CTX --> AG
    AG --> SEL["Capability selection"]
    SEL --> TK["Guarded Team Toolkit"]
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
    MAN --> UI["Capability Workbench"]
    UI --> DRAFT["Draft / Review / Publish"]
    DRAFT --> MAN
```

| 组件 | 唯一职责 |
|---|---|
| AgentScope ReActAgent | 结合会话上下文决定直接回答或调用工具；普通回答按 Token 流式输出，联合结论通过校验后分块输出 |
| Semantic Manifest | 版本化发布能力、对象、关系、事件、动作、Cube 语义、Binding 和 Claim 规则 |
| Capability Guard | 要求业务问题先选择能力；执行 Cube 前检查整组查询，返回后检查成员，限制 Ontology、Action 与 Claim 类型 |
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
  -> select_semantic_capability
  -> query_cube_data
  -> Semantic Model -> Skill Recipe -> Validator -> Cube -> EvidencePack
  -> 依据证据回答

业务对象问题
  -> select_semantic_capability
  -> ontology_search / ontology_context / ontology_events
  -> PostgreSQL RLS 过滤后的对象、关系和事件

联合分析
  -> Cube Evidence + Ontology Evidence + Dimension Binding
  -> finalize_hybrid_analysis
  -> Fact / Association / Hypothesis / Recommendation

业务动作
  -> select_semantic_capability
  -> Agent 只生成 campaign_review 建议
  -> 用户通过签名 JWT 调用确认接口
  -> Local Ontology 幂等写入 campaign_review
```

联合分析可以证明数字事实、时间重叠和业务关联，但不会把相关性写成已证实因果。Fact 和 Association 不接受模型自由文本，而是由 `fact_kind`、`relationship_kind` 和证据引用确定性生成；Hypothesis 与 Recommendation 始终分别显示为“待确认假设”和“建议”。EvidencePack 支持 Query、Result 和确定性计算回放；Hybrid Evidence 支持 Claim 到 Cube 行、对象和事件的引用，但不等同于自然语言逐句 Provenance，也不会公开模型私有思维链。

## 结果展示契约

| 数据含义 | 页面行为 |
|---|---|
| 单指标、单个变化的分类维度 | 柱状图，可切换原始表格；保留查询返回顺序 |
| 单指标、时间序列 | 默认折线图，横轴使用时间桶并按日期排序；点击仍定位原始结果行 |
| 明确可加、非负的分类数据 | 指标 `ai_context.additive: true` 时开放饼图；占比仅针对本次返回数据，不代表未返回的全量 |
| 多指标、多变化维度、缺失值或含义不明确 | 只展示表格，不猜测指标或强行画图 |
| Cube 成功但联合语义未验证 | 显示“部分完成”，不把统计结果当作联合分析成功 |

文字默认只给简短结论，明细放在同一结果块的图表/表格中。前端不自行推算合计、最高或最低；非加性指标不会被拼成求和公式。单位来自对应指标的 `ai_context.unit`，不会从另一个查询指标继承。原始 Query、筛选、时间范围与行级来源仍可展开查看。

### 定义与运行的区别

| 阶段 | 实际含义 |
|---|---|
| 已定义 | Manifest 能描述业务概念；不代表已经接入数据 |
| 已声明读取支持 | 当前适配器支持对应对象/关系/事件；实际查询仍须通过权限与有效期检查 |
| 已声明动作支持 | 当前适配器有对应动作实现；仍需独立确认与授权，不是模型直接执行 |

业务拓扑支持按视图、搜索和对象邻域缩小范围；大图最多展示 30 个节点并提示继续筛选。画布提供缩放、适应画布和原始大小；这不等同于任意规模图谱的自动布局引擎。

## 业务语义治理流程

```text
已发布 Manifest vN -> Agent 当前轮次固定 vN
编辑者修改结构化定义 -> 草稿 vN+1 -> 提交审核
审核时对照当前 Cube 元数据校验成员、类型与关键约束
独立审核者批准 -> 原子发布 vN+1 -> 后续新轮次固定 vN+1
拒绝或发布失败 -> Agent 继续使用 vN
```

草稿和待审核修订不会进入 AgentScope 检索或 Hybrid Evidence。编辑者通过签名 JWT 创建并提交修订，独立审核者批准后原子发布新版本；用户重新提问才会基于新证据生成新结论。来源 ID 保留在 AnswerCard 中，可直接打开业务语义详情。

`app/ontology/default_semantic_manifest.json` 是已发布的 v1 语义定义：它把能力、对象类型、关系、事件、动作、Cube 成员、Binding、Claim 规则和示例作为完整模型上下文提供给 Agent。它不携带区域、活动、关系、事件、Binding 或 Cube 结果的实例；这些实例仍须按当前身份、租户和有效期通过 Cube 或 Local Ontology 按需读取。v1 只为现有销售 Cube 与 `campaign_review` POC 定义边界：渠道和客户分群是已发布的定义，不表示当前运行时已经持久化对应实例或 Binding。

如果 Agent 已读取 Cube 与 Ontology、但没有完成 `finalize_hybrid_analysis`，系统不会发布模型生成的关联、因果判断或动作建议，而是只展示已验证的 Cube 结果。这是联合证据收敛失败时的回答级降级，不能绕过 Manifest 的启动校验。

启动时必须能读取已发布 Manifest、通过严格契约与交叉引用校验，并编译出不超过 20,000 Unicode 字符的上下文；任一环节失败都会 fail-closed，运行时不会就绪，也不会改为 Cube-only 放行。这是 POC 有意保留的安全边界，避免没有受治理能力、规则和动作策略的 Agent 继续回答业务问题。

业务语义工作区有两个视图：能力视图展示一个能力及其分组依赖和结果边界，**依赖图不是执行顺序图**；业务拓扑展示真实对象、关系、事件和 Cube Binding。两种视图均支持搜索和有界展示。结构化编辑器支持能力、对象属性、关系端点、事件、动作、Binding 和规则，预览差异后走草稿、审核、发布流程。Cube 指标定义仍由 Cube 管理，不能在页面修改统计口径。

页面会区分“已接入运行时”与“仅有定义”。新增对象类型或动作定义，不会自动创建数据库实例或可执行工具；`runtime_support` 才是当前已接入范围。未指定类型的对象检索只查询该能力允许、且运行时实际支持的类型。

## 网页输出

![真实销售查询：结论、坐标图表与折叠执行轨迹](docs/assets/readme-sales-query.png)

![能力语义工作台：能力说明、执行依赖、结果边界与治理入口](docs/assets/readme-ontology-capabilities.png)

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

业务对象追问另保存最多 8 个精简引用，并绑定 Manifest 版本；这些引用只用于理解“它/该活动”，不作为证据。版本变化时不注入旧引用，使用对象前仍须按当前身份、日期重新读取。明确的分析计划可以直接传给 Cube 工具；业务对象筛选只能引用本轮读取且覆盖整个查询期间的 Binding，冲突条件不会静默覆盖。

工具完成或失败会即时推送轨迹，不等整轮结束。联合分析要等证据校验完成，再逐条输出事实、关联、假设和建议；这属于**经校验的文本块流**，不是把未验证的模型 Token 提前展示。

工具同时返回本轮已读取证据的简短状态，Agent 也会收到剩余工具决策次数。每轮最多 10 次工具决策；如果最后一次已成功提交完成信号，仍可进行一次禁止工具调用的最终回答。未提交完成信号就耗尽预算时返回 `AGENT_ITERATION_LIMIT`，不会生成兜底成功答案，也不会把失败轮次写入问答历史。

Cube 查询中的显式指标优先于 Skill 默认指标；`period_comparison` 一次返回本期与前一期的独立结果集，各自保留查询日期，不需要分别查询两个期间。

同轮多次 Cube 查询分别保存证据快照和唯一查询 ID，最终结果保留各次查询的指标、日期、筛选及来源，不把不同范围合成一个时间段或总数。联合分析通过 `cube_evidence_id` 选择一份完整证据包，只使用与其实际查询范围匹配的对象绑定；空结果中的计算来源也保留原始查询上下文。

同轮相同参数的成功对象读取复用已验证快照，不跨会话或身份缓存；提交动作建议后仍禁止修改证据。工具错误只暴露安全提示，例如 `CUBE_DIMENSION_LIMIT` 会指出超限字段、当前维度数和允许上限，不回传数据库或凭据信息。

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
docker compose up -d --wait
python -m app.initialize_semantic_manifest
APP_ENV=development uvicorn app.api:app --host 127.0.0.1 --port 8000
```

首次创建 PostgreSQL volume 时，Compose 会自动执行三个初始化脚本。已有 volume 不会重新执行新增脚本，需要显式应用幂等迁移；应用会要求 Local Ontology schema v3，缺少完整约束的旧 volume 不会通过 readiness：

```bash
docker compose exec -T postgres psql -U analytics -d analytics < data/local_ontology.sql
docker compose exec -T postgres psql -U analytics -d analytics < app/infrastructure/semantic_manifest.sql
python -m app.initialize_semantic_manifest
```

初始化命令须连接已就绪的 Cube，校验随代码提供的初始定义后才写入；重复执行不会覆盖已有版本。日常启动不会自动建表、填充空表或退回内置定义，已有定义更新应通过审核发布。

服务地址：Web/API `localhost:8000`、Cube API `localhost:4000`、PostgreSQL `localhost:5432`。`GET /healthz` 只表示进程存活；`GET /readyz` 会真实探测 Cube 和 Local Ontology，任何一项失败都返回 HTTP 503。Manifest 的读取、严格校验或 20,000 字符上下文编译发生在运行时装配阶段：失败时服务不就绪，而非以 Cube-only 模式启动。

`APP_ENV=development` 时，业务语义页面显示“编辑者 / 审核者”本地演示身份切换；生产模式不会暴露该入口，仍必须由登录集成注入签名 Bearer Token。

`.env.example` 和 Compose 中的数据库密码只用于本机演示，PostgreSQL 与 Cube 端口只绑定 `127.0.0.1`。业务事件日期按 `Asia/Shanghai` 解释。实际部署必须使用 secret manager 和正式 migration。ActionStore、AuditStore 和 SessionStore 当前仍是 SQLite，不适合作为多进程或多副本生产存储。

## 验收

离线测试、静态检查和锁文件检查：

```bash
conda run -n xxt pytest -q -m "not live_llm"
conda run -n xxt ruff check .
conda run -n xxt python -m compileall -q app tests
node --check app/static/app.js
node --check app/static/charts.js
node tests/static_app_action_test.mjs
node tests/static_ontology_governance_test.mjs
uv lock --check
docker compose config --quiet
```

CI 执行离线 Python、Ruff、JavaScript 语法检查及两套前端回归。真实浏览器检查独立运行：

```bash
PYTHONPATH=. conda run --no-capture-output -n xxt python tests/browser_fixture_server.py
```

打开命令输出的 `/matrix` 地址，会在 320、375、414、768、1280px 的真实页面中检查横轴、SVG 比例、行级来源、表格切换、轨迹折叠、部分完成提示和拓扑适应画布。数据为固定测试夹具，不调用模型、Cube 或 PostgreSQL；这套浏览器检查尚未接入 CI。测试后用 Ctrl+C 关闭临时服务。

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

固定业务题集分为 17 个 Agent 问题和 3 个独立 HTTP 命令边界。离线模式执行真实 Toolkit、Cube Workflow 和 OntologyCapability，但数据 I/O 与工具计划由测试提供，**不代表模型自主理解准确率**。真实模型模式对 17 个 Agent 问题实际取数；3 个命令场景仅核对边界，不自动确认业务动作。

```bash
conda run -n xxt pytest -q tests/evals/test_semantic_manifest_business_evals.py
RUN_LIVE_LLM_EVALS=1 RUN_LOCAL_ONTOLOGY_EVALS=1 \
  SEMANTIC_MANIFEST_EVAL_REPORT=/tmp/semantic-manifest-eval-report.json \
  conda run -n xxt pytest -q tests/evals/test_semantic_manifest_business_evals.py -k live
```

报告包含逐题状态、耗时和脱敏能力轨迹。除完成状态外，还检查证据是否包含题目要求的指标、联合证据和动作边界。契约失败会使验收失败，不使用 `xfail` 隐藏。一次通过仅支持该次测试契约，不是企业业务准确率保证。

GitHub Actions 只执行 locked install、默认离线 pytest 和 Ruff；它不启动真实容器，也不调用外部模型。

## 代码阅读顺序

1. [app/api.py](app/api.py)：应用生命周期、SSE、readiness 和 Action API。
2. [app/agent/agentscope_runtime.py](app/agent/agentscope_runtime.py)：ReActAgent、Toolkit 和流式终态。
3. [app/agent/toolkit_factory.py](app/agent/toolkit_factory.py)：团队工具注册。
4. [app/ontology/manifest.py](app/ontology/manifest.py)：Manifest 严格契约、交叉引用与 20,000 字符上下文编译。
5. [app/ontology/default_semantic_manifest.json](app/ontology/default_semantic_manifest.json)：当前发布的销售域完整定义上下文。
6. [app/cube/workflow.py](app/cube/workflow.py)：Cube 语义查询和确定性分析。
7. [app/infrastructure/postgres_ontology_gateway.py](app/infrastructure/postgres_ontology_gateway.py)：唯一 Local Ontology 数据库适配器。
8. [app/evidence/composer.py](app/evidence/composer.py)：Hybrid Evidence 和 Claim 校验。
9. [app/actions/service.py](app/actions/service.py)：显式确认、幂等和状态机。

## 能力边界

- 当前发布的 Manifest 只开放销售域能力：指标查询、趋势、拆分、期间对比和驱动分析。底层 Cube Workflow 保留库存快照逻辑，但未在此 Manifest 中发布库存能力，不能据此声称当前对话已开放库存查询。
- Cube Data Model 的 SQL、filters 和 Validator 才是硬口径；`ai_context` 帮助模型选择指标和理解限制，不能替代确定性规则。
- Manifest 已定义 Region、ProductCategory、Campaign、SalesChannel、CustomerSegment；当前实例运行时只完整支持前三类及现有关系、事件、Binding 和 `campaign_review`。定义存在不代表实例数据已经接入。
- 页面修改定义不会自动迁移实例表或更改已有 Python 实例契约；新增属性约束、关系类型或执行动作仍需对应运行时实现与验收。
- POC 把完整定义上下文直接交给 Agent，上限为 20,000 Unicode 字符（不是 Token 上限）；对象实例、事件实例和 Cube 结果仍按需读取。领域继续扩大后应按能力裁剪上下文，而不是无限增加全量提示词。
- Cube Workflow 中的业务 Skill 是受控分析 Recipe，不是顶层对话 Router；其他团队能力应注册为 AgentScope Tool。
- 公共 SSE 是 POC 协议；正式对外版本化、分布式持久化、完整认证、监控和高可用不在当前实现内。
- 固定业务题集已完成一次真实模型 17/17 通过，另有 3 项独立命令边界检查；这不等于任意业务问题都能正确回答。联合校验失败时仍可能展示标明限制的 Cube-only 结果，不能视为联合分析成功；重复或无效工具调用仍可能耗尽预算。网页截图不能替代当前模型验收。

当前设计说明：[Local Ontology Design](docs/superpowers/specs/2026-08-30-local-ontology-design.md) 与 [Ontology Governance Workbench Design](docs/superpowers/specs/2026-08-30-ontology-governance-workbench-design.md)。
