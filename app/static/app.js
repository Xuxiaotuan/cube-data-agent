const conversation = document.querySelector("#conversation");
const composer = document.querySelector("#composer");
const question = document.querySelector("#question");
const drawer = document.querySelector("#source-drawer");
const backdrop = document.querySelector("#drawer-backdrop");
const sourceContent = document.querySelector("#source-content");
const semanticSourceContent = document.querySelector("#semantic-source-content");
const conversationView = document.querySelector("#conversation-view");
const semanticWorkspace = document.querySelector("#semantic-workspace");
const conversationNav = document.querySelector("#conversation-nav");
const semanticNav = document.querySelector("#semantic-nav");
const ontologyWorkspaceModeCapability = document.querySelector("#ontology-workspace-mode-capability");
const ontologyWorkspaceModeBusiness = document.querySelector("#ontology-workspace-mode-business");
const capabilityWorkbench = document.querySelector("#capability-workbench");
const businessTopologyPanel = document.querySelector("#business-topology-panel");
const manifestIdentity = document.querySelector("#manifest-identity");
const capabilitySearch = document.querySelector("#capability-search");
const capabilityList = document.querySelector("#capability-list");
const capabilityListStatus = document.querySelector("#capability-list-status");
const capabilitySemantics = document.querySelector("#capability-semantics");
const capabilityExecutionGraph = document.querySelector("#capability-execution-graph");
const capabilityOutcomeGraph = document.querySelector("#capability-outcome-graph");
const manifestReviewChangeId = document.querySelector("#manifest-review-change-id");
const loadManifestChangeButton = document.querySelector("#load-manifest-change");
const manifestChangeReview = document.querySelector("#manifest-change-review");
const ontologyTopology = document.querySelector("#ontology-topology");
const ontologyTopologyStats = document.querySelector("#ontology-topology-stats");
const refreshOntologyTopologyButton = document.querySelector("#refresh-ontology-topology");
const ontologyViewSelect = document.querySelector("#ontology-view-select");
const ontologySearch = document.querySelector("#ontology-search");
const ontologyClearFocus = document.querySelector("#ontology-clear-focus");
const semanticDetail = document.querySelector("#semantic-detail");
const ontologyRequestStatus = document.querySelector("#ontology-request-status");
const ontologyReviewChangeId = document.querySelector("#ontology-review-change-id");
const loadOntologyChangeButton = document.querySelector("#load-ontology-change");
const developmentIdentityField = document.querySelector("#development-identity-field");
const developmentIdentity = document.querySelector("#development-identity");
const questionCounter = document.querySelector("#question-counter");
const closeDrawerButton = document.querySelector("#close-drawer");
let maxQuestionLength = 2000;
let drawerReturnFocus = null;
const showDrawer = () => {
  drawerReturnFocus = document.activeElement;
  drawer.classList.add("open"); drawer.setAttribute("aria-hidden", "false"); backdrop.hidden = false;
  closeDrawerButton.focus();
};
const closeDrawer = () => {
  drawer.classList.remove("open"); drawer.setAttribute("aria-hidden", "true"); backdrop.hidden = true;
  drawerReturnFocus?.focus?.(); drawerReturnFocus = null;
};
closeDrawerButton.addEventListener("click", closeDrawer);
backdrop.addEventListener("click", closeDrawer);

const threadSessionKey = "cube-data-agent.thread-id";
function resolveThreadId(storage = sessionStorage) {
  const existing = storage.getItem(threadSessionKey);
  if (existing) return existing;
  const created = `web-${crypto.randomUUID()}`;
  storage.setItem(threadSessionKey, created);
  return created;
}

let threadId = resolveThreadId();
let sourceIndex = {};
let pendingCard = { text: "", metrics: [], visualizations: [], evidence: [], claims: [] };
let liveResult = null;
let bearerToken = "";
let developmentIdentityEnabled = false;
let ontologyTopologyLoaded = false;
let ontologyTopologyData = null;
let ontologyViews = [];
let ontologyViewId = "all";
let ontologyFocusKey = null;
let ontologyWorkspaceMode = "capability";
let ontologyManifestLoaded = false;
let ontologyManifest = null;
let ontologyRuntimeSupport = null;
let ontologyCapabilityId = null;
const changeOriginQuestions = new Map();
const ontologyKinds = ["object", "link", "event", "binding", "metric_reference"];
const maxVisibleOntologyNodes = 30;
const maxVisibleCapabilities = 30;
const manifestIdPattern = /^[a-z][a-z0-9_-]*$/;

const semanticLabels = {
  object_id: "业务对象 ID / Object ID",
  object_type: "对象类型 / Object type",
  name: "名称 / Name",
  link_type: "关系类型 / Relation type",
  source_object_id: "来源对象 / Source",
  target_object_id: "目标对象 / Target",
  occurred_at: "发生时间 / Occurred at",
  planned_end_on: "计划结束 / Planned end",
  actual_end_on: "实际结束 / Actual end",
  cube_member_id: "Cube 成员 / Cube member",
  cube_filter_value: "Cube 筛选值 / Filter value",
  valid_from: "生效日期 / Valid from",
  valid_to: "失效日期 / Valid to",
  event_id: "事件 ID / Event ID",
  event_type: "事件类型 / Event type",
  campaign_id: "活动 ID / Campaign ID",
  link_id: "关系 ID / Relation ID",
  binding_id: "绑定 ID / Binding ID",
  metric_id: "指标 ID / Metric ID",
  display_name: "显示名称 / Display name",
  owner: "负责人 / Owner",
  certification_status: "认证状态 / Certification",
};

const objectTypeCopy = {
  campaign: { zh: "营销活动", en: "Campaign" },
  product_category: { zh: "商品品类", en: "Product category" },
  region: { zh: "销售区域", en: "Sales region" },
};

const eventTypeCopy = {
  campaign_ended_early: { zh: "活动提前结束", en: "Campaign ended early" },
};

const cubeMemberCopy = {
  "sales.net_revenue": { zh: "销售额", en: "Net revenue" },
  "sales.product_category": { zh: "商品品类维度", en: "Product category" },
  "sales.region": { zh: "销售区域维度", en: "Sales region" },
};

const businessMemberLabels = {
  "sales.net_revenue": "销售额（元）",
  "sales.order_count": "订单量",
  "sales.average_order_value": "平均订单金额（元）",
  "sales.region": "销售区域",
  "sales.product_category": "商品品类",
  "sales.order_date": "订单日期",
  "sales.order_date.month": "月份",
  "inventory.stock_available": "可用库存",
  "inventory.snapshot_date": "库存日期",
};

function semanticMemberLabel(memberId) {
  return businessMemberLabels[memberId] || cubeMemberCopy[memberId]?.zh || semanticLabels[memberId]?.split(" / ")[0] || memberId || "数据";
}

function datasetTitle(spec) {
  const inferredDimension = spec.dimension || Object.keys(spec.data?.[0] || {}).find((key) => ["sales.region", "sales.product_category"].includes(key));
  if (spec.title === "breakdown" && inferredDimension) return `按${semanticMemberLabel(inferredDimension)}拆分`;
  if (spec.title === "baseline") return "期间指标概览";
  if (spec.title === "metric_lookup") return "指标查询结果";
  if (spec.title === "业务对象" && spec.data?.length === 1 && spec.data[0].name) return `业务对象 · ${spec.data[0].name}`;
  return spec.title || "分析结果";
}

function formatDataValue(memberId, value) {
  if (value === null || value === undefined || value === "") return "—";
  const valueLabels = {
    object_type: { region: "销售区域", product_category: "商品品类", campaign: "营销活动" },
    link_type: { campaign_active_in_region: "覆盖区域", campaign_targets_product_category: "目标品类" },
    event_type: { campaign_ended_early: "活动提前结束" },
  };
  if (valueLabels[memberId]?.[value]) return valueLabels[memberId][value];
  if (memberId?.endsWith(".month") && /^\d{4}-\d{2}/.test(String(value))) return String(value).slice(0, 7);
  if (memberId?.endsWith("_date") && /^\d{4}-\d{2}-\d{2}/.test(String(value))) return String(value).slice(0, 10);
  const numeric = Number(value);
  if (!Number.isFinite(numeric) || !businessMemberLabels[memberId]) return String(value);
  const digits = memberId === "sales.order_count" ? 0 : 2;
  return numeric.toLocaleString("zh-CN", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

function metricDisplay(metric) {
  return {
    label: semanticMemberLabel(metric.label),
    value: formatDataValue(metric.label, metric.value),
  };
}

const sourceCategoryCopy = {
  number: "数字依据",
  metric: "指标口径",
  object: "业务对象",
  relation: "业务关系",
  event: "业务事件",
  binding: "Cube 绑定",
  other: "其他证据",
};

function sourceCategory(source) {
  const kind = String(source?.kind || source?.target_kind || "").replace(/^ontology_/, "");
  if (kind.startsWith("cube_")) return { key: "number", label: sourceCategoryCopy.number };
  if (kind === "metric_reference") return { key: "metric", label: sourceCategoryCopy.metric };
  if (kind === "object") return { key: "object", label: sourceCategoryCopy.object };
  if (kind === "link") return { key: "relation", label: sourceCategoryCopy.relation };
  if (kind === "event") return { key: "event", label: sourceCategoryCopy.event };
  if (kind === "binding" || kind === "dimension_binding") return { key: "binding", label: sourceCategoryCopy.binding };
  return { key: "other", label: sourceCategoryCopy.other };
}

function sourceFilterSubject(source) {
  const filters = source?.query?.filters || [];
  const filter = filters.find((item) => item?.values?.length);
  return filter ? String(filter.values[0]) : "";
}

function sourceRowSubject(source) {
  const row = source?.rows?.[0] || {};
  const dimension = (source?.query?.dimensions || []).find((member) => row[member] !== undefined)
    || Object.keys(row).find((member) => ["sales.region", "sales.product_category"].includes(member));
  return dimension ? String(row[dimension]) : "";
}

function sourceLabel(source) {
  const category = sourceCategory(source);
  const kind = String(source?.kind || source?.target_kind || "").replace(/^ontology_/, "");
  const payload = semanticPayload(source);
  if (category.key === "number") {
    const canonicalId = String(source?.canonical_id || source?.id || "");
    const subject = sourceRowSubject(source) || sourceFilterSubject(source);
    let prefix = source?.purpose || "Cube 结果";
    if (canonicalId.includes(":previous")) prefix = "上期对比";
    else if (canonicalId.includes(":current")) prefix = "当前期汇总";
    else if (kind === "cube_key") prefix = "关键指标";
    else if (kind === "cube_calculation") prefix = "计算结果";
    else {
      prefix = prefix.replace(/\s*·\s*第\s*\d+\s*行$/, "") || "Cube 结果";
      const dimension = source?.query?.dimensions?.[0];
      if (prefix === "breakdown" && dimension) prefix = `按${semanticMemberLabel(dimension)}拆分`;
      else if (prefix === "baseline") prefix = "期间指标概览";
      else if (prefix === "metric_lookup") prefix = "指标查询结果";
    }
    return subject ? `${prefix} · ${subject}` : prefix;
  }
  if (category.key === "object") return `业务对象 · ${payload.name || payload.object_id || source?.target_id || "未命名对象"}`;
  if (category.key === "event") return `业务事件 · ${eventTypeCopy[payload.event_type]?.zh || payload.event_type || source?.target_id || "未命名事件"}`;
  if (category.key === "relation") return `业务关系 · ${linkTypeCopy[payload.link_type]?.split(" / ")[0] || payload.link_type || source?.target_id || "未命名关系"}`;
  if (category.key === "binding") return `Cube 绑定 · ${payload.cube_filter_value || payload.object_id || source?.target_id || "语义映射"}`;
  if (category.key === "metric") return `指标口径 · ${payload.display_name || semanticMemberLabel(payload.cube_member_id || payload.metric_id)}`;
  return source?.purpose || source?.id || "来源详情";
}

function sourceBusinessSummary(source) {
  const category = sourceCategory(source);
  const payload = semanticPayload(source);
  if (category.key !== "number") return sourceLabel(source);
  const row = source?.rows?.[0] || {};
  const measure = (source?.query?.measures || []).find((member) => row[member] !== undefined)
    || Object.keys(row).find((member) => businessMemberLabels[member] && Number.isFinite(Number(row[member])));
  if (!measure) return `${sourceLabel(source)}，共 ${source?.row_count ?? source?.rows?.length ?? 0} 行结果。`;
  const subject = sourceRowSubject(source) || sourceFilterSubject(source);
  const label = semanticMemberLabel(measure).replace(/（元）$/, "");
  const unit = semanticMemberLabel(measure).endsWith("（元）") ? " 元" : "";
  return `${subject ? `${subject}` : "该结果"}${label}为 ${formatDataValue(measure, row[measure])}${unit}。`;
}

function sourceTimeRange(source) {
  const dateRange = source?.query?.timeDimensions?.[0]?.dateRange;
  return Array.isArray(dateRange) && dateRange.length === 2 ? `${dateRange[0]} 至 ${dateRange[1]}` : "";
}

function sourceFilterSummary(source) {
  return (source?.query?.filters || []).map((filter) => {
    const operator = filter.operator === "equals" ? "=" : filter.operator;
    return `${semanticMemberLabel(filter.member)} ${operator} ${(filter.values || []).join("、")}`;
  }).join("；");
}

function appendEvidenceFact(list, labelText, value) {
  if (value === undefined || value === null || value === "") return;
  const row = document.createElement("div"); row.className = "source-fact";
  const label = document.createElement("dt"); label.textContent = labelText;
  const detail = document.createElement("dd"); detail.textContent = String(value);
  row.appendChild(label); row.appendChild(detail); list.appendChild(row);
}

function renderEvidenceSource(source) {
  const root = document.createElement("section"); root.className = "evidence-source";
  const category = document.createElement("p"); category.className = "source-category"; category.textContent = sourceCategory(source).label; root.appendChild(category);
  const title = document.createElement("h3"); title.textContent = sourceLabel(source); root.appendChild(title);
  const summary = document.createElement("p"); summary.className = "source-proof"; summary.textContent = sourceBusinessSummary(source); root.appendChild(summary);
  const facts = document.createElement("dl"); facts.className = "source-facts";
  const measure = source?.query?.measures?.[0];
  appendEvidenceFact(facts, "指标", measure && semanticMemberLabel(measure));
  appendEvidenceFact(facts, "时间范围", sourceTimeRange(source));
  appendEvidenceFact(facts, "筛选条件", sourceFilterSummary(source));
  appendEvidenceFact(facts, "指标口径", source?.semantic_context?.definition || source?.semantic_context?.description);
  const caveats = source?.semantic_context?.caveats;
  appendEvidenceFact(facts, "注意事项", Array.isArray(caveats) ? caveats.join("；") : caveats);
  if (facts.childElementCount) root.appendChild(facts);
  const technical = document.createElement("details"); technical.className = "source-technical"; technical.open = false;
  const technicalSummary = document.createElement("summary"); technicalSummary.textContent = "查看原始 Query 和 Response";
  const raw = document.createElement("pre"); raw.textContent = JSON.stringify(source, null, 2);
  technical.appendChild(technicalSummary); technical.appendChild(raw); root.appendChild(technical);
  return root;
}

function dataSummary(card) {
  const metricTables = (card.tables || []).filter((table) => (
    (table.data || []).some((row) => Object.keys(row || {}).some((key) => businessMemberLabels[key] && Number.isFinite(Number(row[key]))))
  ));
  const singleRowTable = metricTables.find((table) => table.data?.length === 1);
  const row = singleRowTable?.data[0];
  if (!row && metricTables.length) return "";
  const metric = card.metrics?.[0];
  const measure = row && Object.keys(row).find((key) => businessMemberLabels[key] && Number.isFinite(Number(row[key]))) || metric?.label;
  const rawValue = row?.[measure] ?? metric?.value;
  if (!measure || rawValue === undefined) return "";
  const dimension = row && ["sales.region", "sales.product_category"].find((key) => row[key]);
  const subject = dimension ? String(row[dimension]) : "";
  const label = semanticMemberLabel(measure).replace(/（元）$/, "");
  const unit = semanticMemberLabel(measure).endsWith("（元）") ? " 元" : "";
  return `${subject}${label}为 ${formatDataValue(measure, rawValue)}${unit}。`;
}

function semanticBindingSummary(card) {
  const binding = (card.tables || []).flatMap((table) => table.data || []).find((row) => row?.object_id && row?.cube_member_id && row?.cube_filter_value);
  if (!binding) return "";
  return `业务语义：${binding.cube_filter_value}对象（${binding.object_id}）映射到 Cube 维度“${semanticMemberLabel(binding.cube_member_id)}”，筛选值为“${binding.cube_filter_value}”。`;
}

function answerContextText(semanticContext) {
  if (!semanticContext || typeof semanticContext !== "object") return "";
  const dateRange = semanticContext.date_range;
  const time = Array.isArray(dateRange) && dateRange.length === 2 ? `时间范围：${dateRange[0]} 至 ${dateRange[1]}` : "";
  const metric = semanticContext.metric_concept ? `指标：${semanticMemberLabel(semanticContext.metric_concept)}` : "";
  return [time, metric].filter(Boolean).join(" · ");
}

function breakdownEquation(questionText, spec) {
  if (!/为什么|怎么.*(?:来|算)|构成/.test(questionText || "") || spec?.title !== "breakdown") return "";
  const rows = spec.data || [];
  if (!spec.dimension || !spec.measure || rows.length < 2 || rows.length > 6) return "";
  const terms = rows.map((row) => ({ label: row[spec.dimension], value: Number(row[spec.measure]) }));
  if (terms.some((term) => !term.label || !Number.isFinite(term.value))) return "";
  const total = terms.reduce((sum, term) => sum + term.value, 0);
  return `构成：${terms.map((term) => `${term.label} ${formatDataValue(spec.measure, term.value)}`).join(" + ")} = ${formatDataValue(spec.measure, total)}。`;
}

const linkTypeCopy = {
  campaign_active_in_region: "覆盖区域 / Active in",
  campaign_targets_product_category: "目标品类 / Targets",
};

const semanticFields = {
  object: ["object_id", "object_type", "name", "valid_from", "valid_to"],
  link: ["link_id", "link_type", "source_object_id", "target_object_id", "valid_from", "valid_to"],
  event: ["event_id", "event_type", "campaign_id", "occurred_at", "planned_end_on", "actual_end_on", "valid_from", "valid_to"],
  binding: ["binding_id", "object_id", "object_type", "cube_member_id", "cube_filter_value", "valid_from", "valid_to"],
  metric_reference: ["metric_id", "cube_member_id", "display_name", "owner", "certification_status", "valid_from", "valid_to"],
};

const immutableSemanticFields = {
  object: ["object_id", "object_type"],
  link: ["link_id"],
  event: ["event_id", "event_type"],
  binding: ["binding_id"],
  metric_reference: ["metric_id"],
};

const requiredTemporalFields = new Set([
  "valid_from", "occurred_at", "planned_end_on", "actual_end_on",
]);

function setCubeDataAgentBearerToken(token) {
  bearerToken = typeof token === "string" ? token.trim() : "";
}

globalThis.setCubeDataAgentBearerToken = setCubeDataAgentBearerToken;

function jsonRequestHeaders() {
  const headers = { "Content-Type": "application/json" };
  if (bearerToken) {
    headers.Authorization = `Bearer ${bearerToken}`;
  } else if (developmentIdentityEnabled) {
    const reviewer = developmentIdentity.value === "reviewer";
    headers["X-Role"] = "admin";
    headers["X-Subject"] = reviewer ? "local-ontology-reviewer" : "local-ontology-editor";
    headers["X-Tenant"] = "tenant-a";
    headers["X-Scopes"] = reviewer
      ? "ontology:read,ontology:approve"
      : "ontology:read,ontology:edit";
  }
  return headers;
}

function updateQuestionCounter() {
  const length = question.value.length;
  questionCounter.textContent = `${length} / ${maxQuestionLength}`;
  questionCounter.classList.toggle("near-limit", length >= maxQuestionLength * 0.9);
  questionCounter.classList.toggle("over-limit", length > maxQuestionLength);
}

question.addEventListener("input", updateQuestionCounter);
updateQuestionCounter();
fetch("/config").then((response) => response.json()).then((config) => {
  if (Number.isInteger(config.max_question_length) && config.max_question_length > 0) {
    maxQuestionLength = config.max_question_length;
    question.maxLength = maxQuestionLength;
    updateQuestionCounter();
  }
  developmentIdentityEnabled = config.development_identity_enabled === true;
  developmentIdentityField.hidden = !developmentIdentityEnabled;
}).catch(() => {}).finally(() => {
  loadOntologyChangeButton.disabled = false;
});

developmentIdentity.addEventListener("change", async () => {
  ontologyTopology?.replaceChildren();
  ontologyTopologyLoaded = false;
  const prompt = document.createElement("p");
  prompt.textContent = "身份已切换，正在刷新业务语义。";
  semanticDetail.replaceChildren(prompt);
  showRequestStatus(developmentIdentity.value === "reviewer" ? "已切换为本地审核者。" : "已切换为本地编辑者。");
  await loadOntologyTopology();
});

function addMessage(text, kind = "assistant") {
  const article = document.createElement("article");
  article.className = `message ${kind}`;
  article.innerHTML = `<div class="avatar">${kind === "user" ? "YOU" : "AI"}</div><div class="bubble"></div>`;
  article.querySelector(".bubble").textContent = text;
  conversation.appendChild(article);
  article.scrollIntoView({ behavior: "smooth", block: "end" });
  return article.querySelector(".bubble");
}

function addStatus(text) {
  const status = document.createElement("div");
  status.className = "status";
  status.textContent = text;
  conversation.appendChild(status);
  return status;
}

async function openSource(id) {
  const source = sourceIndex[id] || { id };
  if (sourceTargetKind(source)) {
    return openSemanticSource(source);
  }
  sourceContent.hidden = true;
  semanticSourceContent.replaceChildren(renderEvidenceSource(source));
  showDrawer();
}

function sourceTargetKind(source) {
  const rawKind = String(source?.target_kind || source?.kind || "").replace(/^ontology_/, "");
  const kind = rawKind === "dimension_binding" ? "binding" : rawKind;
  return Object.hasOwn(semanticFields, kind) ? kind : null;
}

function semanticPayload(source) {
  return source?.payload || source?.rows?.[0] || source || {};
}

function semanticTargetId(source, kind = sourceTargetKind(source)) {
  if (source?.target_id) return source.target_id;
  const payload = semanticPayload(source);
  const identity = {
    object: "object_id", link: "link_id", event: "event_id", binding: "binding_id", metric_reference: "metric_id",
  }[kind];
  if (identity && payload[identity]) return payload[identity];
  if (source?.canonical_id) {
    const parts = String(source.canonical_id).split(":");
    return decodeURIComponent(parts.slice(2).join(":"));
  }
  return "";
}

function semanticVersion(source) {
  const version = source?.version ?? semanticPayload(source).version;
  return Number.isInteger(version) && version > 0 ? version : null;
}

function canUseGovernanceControls() {
  // These are display signals only. The API remains the authorization authority.
  return Boolean(bearerToken) || developmentIdentityEnabled;
}

function semanticFieldView(field, value) {
  const row = document.createElement("div"); row.className = "semantic-field";
  const label = document.createElement("dt"); label.textContent = semanticLabels[field] || field;
  const detail = document.createElement("dd"); detail.dataset.field = field; detail.textContent = value ?? "—";
  row.appendChild(label); row.appendChild(detail);
  return row;
}

function semanticContextItem(kind, item) {
  const payload = semanticPayload(item);
  if (kind === "objects") return `${payload.name || payload.object_id} · ${objectTypeCopy[payload.object_type]?.en || payload.object_type}`;
  if (kind === "links") return `${linkTypeCopy[payload.link_type] || payload.link_type} · ${payload.link_id}`;
  if (kind === "events") return `${eventTypeCopy[payload.event_type]?.zh || payload.event_type} / ${eventTypeCopy[payload.event_type]?.en || payload.event_type}`;
  const memberCopy = cubeMemberCopy[payload.cube_member_id];
  return `${memberCopy?.zh || payload.cube_member_id} / ${memberCopy?.en || "Cube member"} · ${payload.cube_member_id} ↔ ${payload.cube_filter_value}`;
}

function renderSemanticContext(source) {
  const panel = document.createElement("section"); panel.className = "semantic-context"; panel.hidden = true;
  const heading = document.createElement("h4"); heading.textContent = "关联上下文 / Related context"; panel.appendChild(heading);
  const groups = [
    ["objects", "业务对象 / Objects"],
    ["links", "业务关系 / Relations"],
    ["events", "业务事件 / Events"],
    ["bindings", "Cube 绑定 / Bindings"],
  ];
  let count = 0;
  groups.forEach(([kind, label]) => {
    const items = source?.context?.[kind] || [];
    if (!items.length) return;
    count += items.length;
    const group = document.createElement("div"); group.className = "semantic-context-group";
    const title = document.createElement("strong"); title.textContent = label; group.appendChild(title);
    const list = document.createElement("ul");
    items.forEach((item) => { const row = document.createElement("li"); row.textContent = semanticContextItem(kind, item); list.appendChild(row); });
    group.appendChild(list); panel.appendChild(group);
  });
  if (!count) { const empty = document.createElement("p"); empty.textContent = "暂无关联上下文 / No related context"; panel.appendChild(empty); }
  return panel;
}

function renderSemanticSource(source) {
  const kind = sourceTargetKind(source);
  const payload = semanticPayload(source);
  const root = document.createElement("section"); root.className = "semantic-source";
  const title = document.createElement("h3"); title.textContent = kind ? `${{ object: "业务对象", link: "业务关系", event: "业务事件", binding: "Cube 绑定", metric_reference: "指标引用" }[kind]}详情` : "语义详情";
  root.appendChild(title);
  const fields = document.createElement("dl"); fields.className = "semantic-fields";
  (semanticFields[kind] || []).forEach((field) => {
    if (Object.hasOwn(payload, field)) fields.appendChild(semanticFieldView(field, payload[field]));
  });
  root.appendChild(fields);
  const publishedVersion = semanticVersion(source);
  const version = document.createElement("p"); version.className = "semantic-version"; version.textContent = publishedVersion === null ? "当前发布版本尚未加载" : `已发布版本 ${publishedVersion}`; root.appendChild(version);
  const evidenceId = source?.source_evidence_id || source?.id;
  if (evidenceId) {
    const evidence = document.createElement("p"); evidence.className = "semantic-version"; evidence.textContent = `证据标识 ${evidenceId}`; root.appendChild(evidence);
  }
  if (source?.context) {
    const context = document.createElement("p"); context.className = "semantic-version semantic-context-summary";
    context.textContent = `相关对象 ${(source.context.objects || []).length} · 关系 ${(source.context.links || []).length} · 事件 ${(source.context.events || []).length} · 相关 Cube 绑定 ${(source.context.bindings || []).length}`;
    root.appendChild(context);
  }
  if (kind) {
    const contextPanel = renderSemanticContext(source); root.appendChild(contextPanel);
    const controls = document.createElement("div"); controls.className = "semantic-controls";
    const detail = document.createElement("button"); detail.type = "button"; detail.dataset.action = "semantic-detail"; detail.textContent = "关联上下文 / Context";
    detail.addEventListener("click", () => { contextPanel.hidden = !contextPanel.hidden; detail.textContent = contextPanel.hidden ? "关联上下文 / Context" : "收起上下文 / Collapse"; }); controls.appendChild(detail);
    if (canUseGovernanceControls() && publishedVersion !== null) {
      const correct = document.createElement("button"); correct.type = "button"; correct.dataset.action = "correct"; correct.textContent = "提出修正 / Propose";
      correct.addEventListener("click", async () => {
        try {
          const current = await hydrateSemanticSource(source);
          openCorrectionForm(current); showWorkspace("semantic"); closeDrawer();
        } catch (error) { showRequestStatus(error.message); }
      }); controls.appendChild(correct);
    }
    root.appendChild(controls);
  }
  return root;
}

function showRequestStatus(message) {
  ontologyRequestStatus.textContent = message;
}

async function hydrateSemanticSource(source) {
  const kind = sourceTargetKind(source);
  const targetId = semanticTargetId(source, kind);
  if (!kind || !targetId) throw new Error("语义来源缺少可加载的类型或标识。");
  const response = await fetch(`/ontology/sources/${encodeURIComponent(kind)}/${encodeURIComponent(targetId)}`, { headers: jsonRequestHeaders(), credentials: "same-origin" });
  if (!response.ok) throw new Error(`加载当前发布语义失败（${response.status}）`);
  const current = await response.json();
  return {
    ...current,
    id: source?.id || current.id,
    canonical_id: source?.canonical_id || current.canonical_id,
    source_run_id: source?.source_run_id || source?.run_id || current.source_run_id,
    source_evidence_id: source?.source_evidence_id || source?.id || current.source_evidence_id,
    source_question: source?.source_question || source?.question || current.source_question,
  };
}

async function openSemanticSource(source) {
  sourceContent.hidden = true;
  showDrawer();
  try {
    const current = await hydrateSemanticSource(source);
    semanticSourceContent.replaceChildren(renderSemanticSource(current));
    return current;
  } catch (error) {
    semanticSourceContent.replaceChildren(renderSemanticSource(source));
    showRequestStatus(error.message);
    return source;
  }
}

function appendFormField(form, field, value, readOnly) {
  const group = document.createElement("div"); group.className = "semantic-form-field";
  const label = document.createElement("label"); label.textContent = semanticLabels[field] || field;
  const input = document.createElement("input"); input.type = "text"; input.value = value ?? ""; input.readOnly = readOnly; input.required = requiredTemporalFields.has(field); input.dataset.field = field;
  label.appendChild(input); group.appendChild(label); form.appendChild(group);
}

function openCorrectionForm(source) {
  const kind = sourceTargetKind(source);
  const publishedVersion = semanticVersion(source);
  if (!kind || publishedVersion === null || !canUseGovernanceControls()) return;
  const payload = semanticPayload(source);
  const form = document.createElement("form"); form.className = "semantic-form";
  form.dataset.kind = kind; form.dataset.targetId = semanticTargetId(source, kind); form.dataset.baseVersion = String(publishedVersion);
  form.source = source;
  const heading = document.createElement("h3"); heading.textContent = "提出语义修正"; form.appendChild(heading);
  const versions = document.createElement("p"); versions.className = "semantic-version"; versions.textContent = `已发布版本 ${publishedVersion} · 草稿将从此版本创建`; form.appendChild(versions);
  (semanticFields[kind] || []).forEach((field) => {
    if (Object.hasOwn(payload, field)) appendFormField(form, field, payload[field], (immutableSemanticFields[kind] || []).includes(field));
  });
  const reasonGroup = document.createElement("div"); reasonGroup.className = "semantic-form-field";
  const reasonLabel = document.createElement("label"); reasonLabel.textContent = "修正原因";
  const reason = document.createElement("textarea"); reason.required = true; reason.dataset.field = "reason"; reasonLabel.appendChild(reason); reasonGroup.appendChild(reasonLabel); form.appendChild(reasonGroup);
  const controls = document.createElement("div"); controls.className = "semantic-controls";
  const save = document.createElement("button"); save.type = "submit"; save.textContent = "保存草稿"; controls.appendChild(save); form.appendChild(controls);
  const status = document.createElement("p"); status.className = "semantic-form-status"; status.setAttribute("role", "status"); status.setAttribute("aria-live", "polite"); form.appendChild(status);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const change = await submitChangeDraft(form);
    if (change) renderChangeRequestControls(form, change, source);
  });
  semanticDetail.replaceChildren(form);
  return form;
}

function formStatus(form, message) {
  const status = form.querySelector("[role='status']");
  if (status) status.textContent = message;
}

function setRequestPending(root, pending) {
  root.querySelectorAll("button").forEach((button) => { button.disabled = pending; });
}

function formPayload(form) {
  const kind = form.dataset.kind;
  const fields = {};
  (semanticFields[kind] || []).forEach((field) => {
    const input = form.querySelector(`[data-field='${field}']`);
    if (!input) return;
    const value = input.value.trim();
    if (field === "valid_to") fields[field] = value || null;
    else {
      if (requiredTemporalFields.has(field) && !value) {
        throw new Error(`请填写${semanticLabels[field] || field}。`);
      }
      fields[field] = input.value;
    }
  });
  return fields;
}

async function submitChangeDraft(form) {
  if (!canUseGovernanceControls()) { formStatus(form, "请先登录后再保存语义修正。"); return null; }
  const reason = form.querySelector("[data-field='reason']")?.value.trim();
  if (!reason) { formStatus(form, "请填写修正原因。"); return null; }
  let proposedPayload;
  try { proposedPayload = formPayload(form); }
  catch (error) { formStatus(form, error.message); return null; }
  setRequestPending(form, true); formStatus(form, "正在保存草稿…");
  const body = {
    target_kind: form.dataset.kind,
    target_id: form.dataset.targetId,
    base_version: Number(form.dataset.baseVersion),
    proposed_payload: proposedPayload,
    reason,
  };
  const source = form.source;
  if (source?.source_run_id || source?.run_id) body.source_run_id = source.source_run_id || source.run_id;
  if (source?.source_evidence_id || source?.id) body.source_evidence_id = source.source_evidence_id || source.id;
  try {
    const response = await fetch("/ontology/change-requests", { method: "POST", credentials: "same-origin", headers: jsonRequestHeaders(), body: JSON.stringify(body) });
    if (!response.ok) throw Object.assign(new Error(`保存失败（${response.status}）`), { status: response.status });
    const change = await response.json();
    const originatingQuestion = source?.source_question || source?.question;
    if (originatingQuestion) changeOriginQuestions.set(change.change_id, originatingQuestion);
    formStatus(form, `草稿 ${change.change_id} 已保存 · 请求版本 ${change.version}`); showRequestStatus(`草稿 ${change.change_id} 已保存，等待提交审核。`); return change;
  } catch (error) {
    formStatus(form, error.status === 409 ? "发布版本已变化，请重新基于最新版本编辑后提交。" : error.message);
    return null;
  } finally { setRequestPending(form, false); }
}

async function requestChangeCommand(changeId, command, payload) {
  if (!canUseGovernanceControls()) throw new Error("请先登录后再执行审核操作。");
  const response = await fetch(`/ontology/change-requests/${encodeURIComponent(changeId)}/${command}`, { method: "POST", credentials: "same-origin", headers: jsonRequestHeaders(), body: JSON.stringify(payload) });
  if (!response.ok) throw Object.assign(new Error(`操作失败（${response.status}）`), { status: response.status });
  return response.json();
}

async function refreshSemanticSource(source) {
  return hydrateSemanticSource(source);
}

function appendRerunControl(root, source) {
  const originatingQuestion = source?.source_question || source?.question;
  if (!originatingQuestion) return null;
  const rerun = document.createElement("button"); rerun.type = "button"; rerun.textContent = "重新执行原问题";
  rerun.addEventListener("click", () => {
    question.value = originatingQuestion; updateQuestionCounter(); showWorkspace("conversation"); question.focus();
  });
  root.appendChild(rerun);
  return rerun;
}

function appendImpactPreview(root, preview) {
  if (!preview) return;
  const impact = document.createElement("p"); impact.className = "semantic-version semantic-impact-preview";
  const changed = (preview.changed_fields || []).map((field) => semanticLabels[field] || field).join("、") || "无";
  const references = (preview.referenced_object_ids || []).join("、") || "无";
  impact.textContent = `影响字段 ${changed} · 引用对象 ${references} · 生效 ${preview.valid_from} 至 ${preview.valid_to || "持续有效"}`;
  root.appendChild(impact);
}

function renderChangeRequestControls(form, change, source) {
  form.querySelector(".lifecycle-controls")?.remove();
  const controls = document.createElement("div"); controls.className = "semantic-controls lifecycle-controls";
  const requestVersion = Number(change.version);
  const requestStatus = change.status || "draft";
  const status = document.createElement("p"); status.className = "semantic-version"; status.textContent = `请求 ${change.change_id} · 状态 ${requestStatus} · 请求版本 ${requestVersion}`;
  controls.appendChild(status);
  appendImpactPreview(controls, change.impact_preview);
  const addCommand = (command, label, payload) => {
    const button = document.createElement("button"); button.type = "button"; button.textContent = label;
    button.addEventListener("click", async () => {
      if (command === "reject" && !payload().review_reason) { formStatus(form, "请填写拒绝原因。"); return; }
      setRequestPending(controls, true); formStatus(form, "正在处理…");
      try {
        const updated = await requestChangeCommand(change.change_id, command, payload());
        formStatus(form, `请求已${command === "submit" ? "提交审核" : command === "approve" ? "批准" : "拒绝"} · 版本 ${updated.version ?? requestVersion}`);
        showRequestStatus(form.querySelector("[role='status']").textContent);
        if (command === "approve" || command === "reject") {
          const refreshed = await refreshSemanticSource(source);
          semanticDetail.replaceChildren(renderSemanticSource(refreshed));
          if (command === "approve") appendRerunControl(semanticDetail, refreshed);
        } else renderChangeRequestControls(form, updated, source);
      } catch (error) {
        formStatus(form, error.status === 409 ? "请求或发布版本已变化，请重新加载后再处理。" : error.message);
      } finally { setRequestPending(controls, false); }
    });
    controls.appendChild(button);
  };
  if (requestStatus === "draft") addCommand("submit", "提交审核", () => ({ expected_version: requestVersion }));
  if (requestStatus === "pending_review") {
    const reviewReason = document.createElement("input"); reviewReason.type = "text"; reviewReason.placeholder = "审核说明（拒绝时必填）"; reviewReason.dataset.field = "review_reason"; controls.appendChild(reviewReason);
    addCommand("approve", "批准", () => ({ expected_request_version: requestVersion, expected_target_version: Number(change.base_version ?? semanticVersion(source)) }));
    addCommand("reject", "拒绝", () => ({ expected_version: requestVersion, review_reason: reviewReason.value.trim() }));
  }
  form.appendChild(controls);
}

function renderLoadedChangeRequest(change, source) {
  const form = document.createElement("form"); form.className = "semantic-form";
  form.dataset.kind = change.target_kind;
  form.dataset.targetId = change.target_id;
  form.dataset.baseVersion = String(change.base_version);
  form.source = source;
  const heading = document.createElement("h3"); heading.textContent = `审核语义修正 ${change.change_id}`; form.appendChild(heading);
  (semanticFields[change.target_kind] || []).forEach((field) => {
    if (Object.hasOwn(change.proposed_payload, field)) appendFormField(form, field, change.proposed_payload[field], true);
  });
  const reason = document.createElement("p"); reason.className = "semantic-version"; reason.textContent = `修正原因 ${change.reason}`; form.appendChild(reason);
  const formMessage = document.createElement("p"); formMessage.className = "semantic-form-status"; formMessage.setAttribute("role", "status"); formMessage.setAttribute("aria-live", "polite"); form.appendChild(formMessage);
  renderChangeRequestControls(form, change, source);
  semanticDetail.replaceChildren(form);
  return form;
}

async function loadOntologyChange(changeId = ontologyReviewChangeId.value.trim()) {
  const normalizedId = String(changeId || "").trim();
  if (!normalizedId) { showRequestStatus("请输入修订请求 ID。"); return null; }
  if (!canUseGovernanceControls()) { showRequestStatus("请先使用审核者身份登录。"); return null; }
  loadOntologyChangeButton.disabled = true; showRequestStatus(`正在加载修订请求 ${normalizedId}…`);
  try {
    const response = await fetch(`/ontology/change-requests/${encodeURIComponent(normalizedId)}`, { headers: jsonRequestHeaders(), credentials: "same-origin" });
    if (!response.ok) throw new Error(`加载修订请求失败（${response.status}）`);
    const change = await response.json();
    const indexedSource = change.source_evidence_id ? sourceIndex[change.source_evidence_id] : null;
    const source = await hydrateSemanticSource({
      kind: change.target_kind,
      target_id: change.target_id,
      source_evidence_id: change.source_evidence_id,
      source_question: changeOriginQuestions.get(change.change_id) || indexedSource?.source_question,
    });
    showRequestStatus(`已加载修订请求 ${change.change_id}。`);
    return renderLoadedChangeRequest(change, source);
  } catch (error) {
    showRequestStatus(error.message); return null;
  } finally { loadOntologyChangeButton.disabled = false; }
}

function manifestCapabilityId(capability, index = 0) {
  return String(capability?.capability_id || capability?.id || capability?.name || `capability-${index + 1}`);
}

function manifestCapabilityName(capability, index = 0) {
  return String(capability?.name || capability?.label || manifestCapabilityId(capability, index));
}

function capabilityValues(value) {
  if (Array.isArray(value)) return value.flatMap(capabilityValues);
  if (value === null || value === undefined || value === "") return [];
  return [value];
}

function capabilityText(value) {
  if (typeof value === "string" || typeof value === "number") return String(value);
  if (value && typeof value === "object") return String(value.name || value.label || value.title || value.id || value.capability_id || value.object_type_id || value.member_id || "");
  return "";
}

function manifestCapabilities(manifest = ontologyManifest) {
  return Array.isArray(manifest?.capabilities) ? manifest.capabilities.filter((capability) => capability && typeof capability === "object") : [];
}

function manifestDefinition(entries, idField, id) {
  return (Array.isArray(entries) ? entries : []).find((entry) => entry?.[idField] === id) || null;
}

function manifestCubeSemantic(id) {
  const catalog = ontologyManifest?.cube_semantics || {};
  return [catalog.measures, catalog.dimensions, catalog.constraints].flatMap(capabilityValues)
    .find((entry) => entry?.semantic_id === id) || null;
}

function capabilityDependencies(capability) {
  const dependencies = [];
  const add = (values, { entries, idField, kind, resolve } = {}) => {
    capabilityValues(values).forEach((value) => {
      const id = capabilityText(value);
      if (!id) return;
      const definition = resolve ? resolve(id) : manifestDefinition(entries, idField, id);
      dependencies.push({
        id,
        kind: kind || "dependency",
        label: definition?.name || id,
        topologyQuery: definition?.cube_member_id || id,
      });
    });
  };
  add([capability?.dependencies, capability?.dependency_ids, capability?.requires, capability?.inputs]);
  add(capability?.depends_on_capability_ids, { entries: manifestCapabilities(), idField: "capability_id", kind: "capability" });
  add(capability?.object_type_ids, { entries: ontologyManifest?.object_types, idField: "object_type_id", kind: "object" });
  add(capability?.relation_type_ids, { entries: ontologyManifest?.relation_types, idField: "relation_type_id", kind: "relation" });
  add(capability?.event_type_ids, { entries: ontologyManifest?.event_types, idField: "event_type_id", kind: "event" });
  add(capability?.action_type_ids, { entries: ontologyManifest?.action_types, idField: "action_type_id", kind: "action" });
  add(capability?.cube_semantic_ids, { kind: "cube", resolve: manifestCubeSemantic });
  add(capability?.rule_ids, { entries: ontologyManifest?.rules, idField: "rule_id", kind: "rule" });
  return dependencies.filter((dependency, index) => dependencies.findIndex((item) => `${item.kind}:${item.id}` === `${dependency.kind}:${dependency.id}`) === index);
}

function capabilityOutcomes(capability) {
  return [capability?.outcome, capability?.outcomes, capability?.expected_outcome]
    .flatMap(capabilityValues)
    .map(capabilityText)
    .filter(Boolean);
}

function capabilityDescription(capability) {
  return String(capability?.what_it_does || capability?.description || capability?.summary || "该能力尚未提供可展示的业务说明。");
}

function capabilitySearchText(capability, index) {
  return [
    manifestCapabilityId(capability, index), manifestCapabilityName(capability, index), capabilityDescription(capability),
    ...capabilityDependencies(capability).map((dependency) => dependency.id), ...capabilityOutcomes(capability),
  ].join(" ").toLocaleLowerCase();
}

function projectManifestCapabilities(manifest, options = {}) {
  const query = String(options.query || "").trim().toLocaleLowerCase();
  const maxItems = Number.isInteger(options.maxItems) ? options.maxItems : maxVisibleCapabilities;
  const matches = manifestCapabilities(manifest).map((capability, index) => ({ capability, index, id: manifestCapabilityId(capability, index) }))
    .filter((item) => !query || capabilitySearchText(item.capability, item.index).includes(query));
  const items = matches.slice(0, Math.max(maxItems, 1));
  return { items, total: matches.length, truncated: matches.length > items.length };
}

function capabilityById(id) {
  return manifestCapabilities().map((capability, index) => ({ capability, index, id: manifestCapabilityId(capability, index) })).find((item) => item.id === id) || null;
}

function capabilityDependencyLabel(dependency) {
  const capability = capabilityById(dependency.id);
  return capability ? manifestCapabilityName(capability.capability, capability.index) : dependency.label;
}

const dependencyKindLabels = {
  capability: "能力依赖 / Capabilities",
  object: "对象类型 / Object types",
  relation: "关系类型 / Relations",
  event: "事件类型 / Events",
  action: "动作类型 / Actions",
  cube: "Cube 语义 / Cube semantics",
  rule: "治理规则 / Rules",
  dependency: "其他声明 / Other declarations",
};

function selectCapabilityGraphNode(dependency) {
  if (dependency.kind === "capability") {
    ontologyCapabilityId = dependency.id;
    if (capabilitySearch) capabilitySearch.value = "";
    renderCapabilityWorkspace();
    capabilityList?.querySelector(`[data-capability-id='${dependency.id}']`)?.focus();
    return;
  }
  openCapabilityDependency(dependency);
}

function capabilityGraphNode({ id, label, kind, root = false, muted = false }) {
  const node = document.createElement("button"); node.type = "button";
  node.className = "capability-graph-node";
  if (muted) node.classList.add("is-muted");
  node.setAttribute(root ? "data-capability-root" : "data-node-id", id);
  node.setAttribute("aria-label", root ? `当前能力：${label}` : `${dependencyKindLabels[kind] || "依赖"}：${label}`);
  node.textContent = label;
  if (root) node.setAttribute("aria-current", "true");
  return node;
}

function renderCapabilityGraph(capability, type) {
  const root = document.createElement("section"); root.className = `capability-graph capability-${type}-graph`;
  const isDependencyGraph = type === "execution";
  const title = document.createElement("h3"); title.textContent = isDependencyGraph ? "声明依赖 / Declared dependencies" : "预期结果 / Outcomes"; root.appendChild(title);
  const selectedId = manifestCapabilityId(capability);
  const selected = manifestCapabilityName(capability);
  const flow = document.createElement("div"); flow.className = "capability-graph-flow";
  const selectedNode = capabilityGraphNode({ id: selectedId, label: selected, kind: "capability", root: true });
  selectedNode.addEventListener("click", () => capabilityList?.querySelector(`[data-capability-id='${selectedId}']`)?.focus());
  flow.appendChild(selectedNode);
  const connector = document.createElement("span"); connector.className = "capability-graph-connector";
  connector.textContent = isDependencyGraph ? "依赖 / depends on" : "产生 / produces"; flow.appendChild(connector);
  const groups = document.createElement("div"); groups.className = "capability-graph-groups";
  if (isDependencyGraph) {
    const dependencies = capabilityDependencies(capability);
    const byKind = new Map();
    dependencies.forEach((dependency) => {
      if (!byKind.has(dependency.kind)) byKind.set(dependency.kind, []);
      byKind.get(dependency.kind).push(dependency);
    });
    if (!dependencies.length) {
      groups.appendChild(capabilityGraphNode({ id: "none", label: "无声明依赖 / No declared dependency", kind: "dependency", muted: true }));
    } else {
      byKind.forEach((items, kind) => {
        const group = document.createElement("section"); group.className = "capability-dependency-group"; group.setAttribute("data-dependency-kind", kind);
        const heading = document.createElement("h4"); heading.textContent = dependencyKindLabels[kind] || dependencyKindLabels.dependency; group.appendChild(heading);
        const nodes = document.createElement("div"); nodes.className = "capability-dependency-nodes";
        items.forEach((dependency) => {
          const node = capabilityGraphNode({ id: dependency.id, label: capabilityDependencyLabel(dependency), kind });
          node.addEventListener("click", () => selectCapabilityGraphNode(dependency)); nodes.appendChild(node);
        });
        group.appendChild(nodes); groups.appendChild(group);
      });
    }
  } else {
    const outcomes = capabilityOutcomes(capability);
    (outcomes.length ? outcomes : ["无声明结果 / No declared outcome"]).forEach((label, index) => {
      const node = capabilityGraphNode({ id: `outcome-${index + 1}`, label, kind: "outcome", muted: !outcomes.length });
      node.setAttribute("aria-label", `预期结果：${label}`); groups.appendChild(node);
    });
  }
  flow.appendChild(groups); root.appendChild(flow);
  return root;
}

async function openCapabilityDependency(dependency) {
  showOntologyWorkspaceMode("business");
  if (!ontologyTopologyLoaded) await loadOntologyTopology();
  if (ontologySearch) ontologySearch.value = dependency.topologyQuery || dependency.id;
  ontologyFocusKey = null;
  renderOntologyWorkspace();
  ontologySearch?.focus();
}

const runtimeSupportFields = {
  object: "object_type_ids",
  relation: "relation_type_ids",
  event: "event_type_ids",
  action: "action_type_ids",
};

function definitionRuntimeStatus(kind, id) {
  const field = runtimeSupportFields[kind];
  if (!field) return "definition";
  if (!ontologyRuntimeSupport || !Array.isArray(ontologyRuntimeSupport[field])) return "unknown";
  return ontologyRuntimeSupport[field].includes(id) ? "supported" : "definition_only";
}

function capabilityRuntimeNotice(capability) {
  const unsupported = capabilityDependencies(capability)
    .filter((dependency) => definitionRuntimeStatus(dependency.kind, dependency.id) === "definition_only")
    .map((dependency) => dependency.id);
  if (unsupported.length) return `仅定义 / Definition only：${unsupported.join("、")} 尚未声明运行支持；保存定义不会创建实例或安装执行能力。`;
  const runtimeKinds = capabilityDependencies(capability).filter((dependency) => runtimeSupportFields[dependency.kind]);
  if (runtimeKinds.some((dependency) => definitionRuntimeStatus(dependency.kind, dependency.id) === "unknown")) {
    return "运行支持状态未知；此处展示的是定义，不能据此推断运行时已支持。";
  }
  return "运行支持边界已由当前 context 声明；定义变更仍不会创建实例或安装执行能力。";
}

function renderCapabilitySemantics(capability, index) {
  const root = document.createElement("article"); root.className = "capability-semantic-card";
  const heading = document.createElement("h3"); heading.textContent = manifestCapabilityName(capability, index); root.appendChild(heading);
  const identity = document.createElement("p"); identity.className = "capability-id"; identity.textContent = `能力 ID / Capability ID · ${manifestCapabilityId(capability, index)}`; root.appendChild(identity);
  const runtimeNotice = document.createElement("p"); runtimeNotice.className = "definition-runtime-notice"; runtimeNotice.textContent = capabilityRuntimeNotice(capability); root.appendChild(runtimeNotice);
  const what = document.createElement("section"); const whatTitle = document.createElement("h4"); whatTitle.textContent = "它做什么 / What it does";
  const whatCopy = document.createElement("p"); whatCopy.textContent = capabilityDescription(capability); what.appendChild(whatTitle); what.appendChild(whatCopy); root.appendChild(what);
  const outcomes = capabilityOutcomes(capability);
  const outcome = document.createElement("section"); const outcomeTitle = document.createElement("h4"); outcomeTitle.textContent = "结果 / Outcome";
  const outcomeCopy = document.createElement("p"); outcomeCopy.textContent = outcomes.join("；") || "尚未声明预期结果。"; outcome.appendChild(outcomeTitle); outcome.appendChild(outcomeCopy); root.appendChild(outcome);
  const dependencies = capabilityDependencies(capability);
  const dependencySection = document.createElement("section"); const dependencyTitle = document.createElement("h4"); dependencyTitle.textContent = "业务依赖 / Business dependencies"; dependencySection.appendChild(dependencyTitle);
  if (!dependencies.length) {
    const empty = document.createElement("p"); empty.textContent = "未声明可跳转的业务依赖。"; dependencySection.appendChild(empty);
  } else {
    const links = document.createElement("div"); links.className = "capability-dependencies";
    dependencies.forEach((dependency) => {
      const link = document.createElement("button"); link.type = "button"; link.textContent = `${capabilityDependencyLabel(dependency)} ↗`;
      link.setAttribute("data-topology-query", dependency.id); link.addEventListener("click", () => openCapabilityDependency(dependency)); links.appendChild(link);
    });
    dependencySection.appendChild(links);
  }
  root.appendChild(dependencySection);
  const controls = document.createElement("div"); controls.className = "capability-edit-controls";
  const edit = document.createElement("button"); edit.type = "button"; edit.setAttribute("data-action", "edit-capability"); edit.textContent = "提出修改 / Propose change";
  edit.addEventListener("click", () => capabilitySemantics.replaceChildren(renderCapabilityEditForm(capability, index)));
  const editDefinitions = document.createElement("button"); editDefinitions.type = "button"; editDefinitions.setAttribute("data-action", "edit-manifest-definitions"); editDefinitions.textContent = "编辑完整定义 / Edit definitions";
  editDefinitions.addEventListener("click", () => capabilitySemantics.replaceChildren(renderManifestDefinitionEditor()));
  controls.appendChild(edit); controls.appendChild(editDefinitions); root.appendChild(controls);
  return root;
}

function canonicalManifestValue(value) {
  if (Array.isArray(value)) return value.map(canonicalManifestValue);
  if (!value || typeof value !== "object") return value;
  return Object.fromEntries(Object.keys(value).sort().map((key) => [key, canonicalManifestValue(value[key])]));
}

function nextManifestVersion(version) {
  const current = Number(version);
  if (!Number.isInteger(current) || current < 1) throw new Error("当前 manifest 版本无效，无法创建草稿。");
  return current + 1;
}

async function sha256ManifestDocument(document) {
  if (!crypto?.subtle?.digest) throw new Error("当前浏览器不支持 Web Crypto，无法创建草稿哈希。");
  const source = { ...document }; delete source.content_hash;
  const bytes = new TextEncoder().encode(JSON.stringify(canonicalManifestValue(source)));
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(digest), (value) => value.toString(16).padStart(2, "0")).join("");
}

async function buildCapabilityManifestDraft({ capabilityId, description, outcome }) {
  if (!ontologyManifest) throw new Error("请先加载当前已发布 manifest。");
  const document = JSON.parse(JSON.stringify(ontologyManifest));
  const capability = document.capabilities?.find((item) => item.capability_id === capabilityId);
  if (!capability) throw new Error("当前 manifest 中找不到该能力。");
  capability.description = description;
  capability.outcome = outcome;
  document.version = nextManifestVersion(ontologyManifest.version);
  document.status = "draft";
  document.content_hash = await sha256ManifestDocument(document);
  return document;
}

function appendCapabilityEditField(form, { field, label, value, readOnly = false, multiline = false }) {
  const wrapper = document.createElement("label"); wrapper.className = "capability-edit-field"; wrapper.textContent = label;
  const control = document.createElement(multiline ? "textarea" : "input");
  control.setAttribute("data-field", field); control.value = String(value ?? ""); control.readOnly = readOnly;
  if (multiline) control.rows = 3;
  wrapper.appendChild(control); form.appendChild(wrapper);
  return control;
}

const manifestDefinitionSections = [
  ["capabilities", "能力 / Capabilities", "capability_id"],
  ["object_types", "对象类型与属性 / Object types & properties", "object_type_id"],
  ["relation_types", "关系与端点 / Relations & endpoints", "relation_type_id"],
  ["event_types", "事件 / Events", "event_type_id"],
  ["action_types", "动作定义 / Actions", "action_type_id"],
  ["bindings", "Cube 绑定 / Bindings", "binding_id"],
  ["rules", "治理规则 / Rules", "rule_id"],
];

const propertyDataTypes = ["string", "integer", "number", "boolean", "date", "datetime"];

function appendStructuredField(container, item, { field, label, choices, multiline = false, boolean = false, refreshOnCommit = false, focusKey = "", commit }, onChange) {
  const wrapper = document.createElement("label"); wrapper.className = "definition-field"; wrapper.textContent = label;
  let control;
  if (choices || boolean) {
    control = document.createElement("select");
    const values = boolean ? [["true", "是 / Yes"], ["false", "否 / No"]] : choices;
    values.forEach(([value, text]) => {
      const option = document.createElement("option"); option.value = String(value); option.textContent = text; option.selected = String(item[field]) === String(value); control.appendChild(option);
    });
    control.value = String(item[field] ?? values[0]?.[0] ?? "");
  } else {
    control = document.createElement(multiline ? "textarea" : "input");
    control.value = String(item[field] ?? "");
    if (multiline) control.rows = 2;
  }
  control.setAttribute("data-field", field);
  if (focusKey) control.setAttribute("data-focus-key", focusKey);
  const update = () => { item[field] = boolean ? control.value === "true" : control.value.trim(); };
  control.addEventListener("input", () => { update(); onChange(); });
  control.addEventListener("change", () => { update(); commit?.(item); onChange(refreshOnCommit, focusKey); });
  wrapper.appendChild(control); container.appendChild(wrapper);
  return control;
}

function appendStructuredChoices(container, item, { field, label, choices }, onChange) {
  const fieldset = document.createElement("fieldset"); fieldset.className = "definition-choice-field"; fieldset.setAttribute("data-choice-field", field);
  const legend = document.createElement("legend"); legend.textContent = label; fieldset.appendChild(legend);
  const selected = new Set(Array.isArray(item[field]) ? item[field] : []);
  if (!choices.length) {
    const empty = document.createElement("p"); empty.textContent = "当前没有可选定义。"; fieldset.appendChild(empty);
  }
  choices.forEach(([value, text]) => {
    const labelElement = document.createElement("label");
    const checkbox = document.createElement("input"); checkbox.type = "checkbox"; checkbox.value = value; checkbox.checked = selected.has(value); checkbox.setAttribute("data-choice", value);
    checkbox.addEventListener("change", () => {
      if (checkbox.checked) selected.add(value); else selected.delete(value);
      item[field] = choices.map(([choice]) => choice).filter((choice) => selected.has(choice)); onChange();
    });
    const copy = document.createElement("span"); copy.textContent = text;
    labelElement.appendChild(checkbox); labelElement.appendChild(copy); fieldset.appendChild(labelElement);
  });
  container.appendChild(fieldset);
}

function definitionChoices(draft, section) {
  const entries = Array.isArray(draft[section]) ? draft[section] : [];
  const metadata = manifestDefinitionSections.find(([key]) => key === section);
  return entries.map((item) => [item[metadata[2]], item.name ? `${item.name} · ${item[metadata[2]]}` : item[metadata[2]]]);
}

function cubeSemanticChoices(draft) {
  return [draft.cube_semantics?.measures || [], draft.cube_semantics?.dimensions || []]
    .flat().map((item) => [item.semantic_id, `${item.name} · ${item.cube_member_id}`]);
}

function appendPropertyDefinitions(container, owner, onChange, { section: ownerSection, definitionIndex }) {
  const section = document.createElement("section"); section.className = "definition-properties";
  const heading = document.createElement("h4"); heading.textContent = "属性 / Properties"; section.appendChild(heading);
  if (!Array.isArray(owner.properties)) owner.properties = [];
  owner.properties.forEach((property, index) => {
    const card = document.createElement("div"); card.className = "definition-property-card"; card.setAttribute("data-property-index", index);
    appendStructuredField(card, property, { field: "property_id", label: "属性 ID / Property ID", refreshOnCommit: true, focusKey: `${ownerSection}:${definitionIndex}:property:${index}:property_id` }, onChange);
    appendStructuredField(card, property, { field: "name", label: "名称 / Name" }, onChange);
    appendStructuredField(card, property, { field: "description", label: "说明 / Description", multiline: true }, onChange);
    appendStructuredField(card, property, { field: "data_type", label: "数据类型 / Data type", choices: propertyDataTypes.map((value) => [value, value]) }, onChange);
    appendStructuredField(card, property, { field: "required", label: "必填 / Required", boolean: true }, onChange);
    const remove = document.createElement("button"); remove.type = "button"; remove.className = "definition-remove"; remove.textContent = "移除此属性 / Remove property";
    remove.addEventListener("click", () => { owner.properties.splice(index, 1); onChange(true); }); card.appendChild(remove); section.appendChild(card);
  });
  const add = document.createElement("button"); add.type = "button"; add.className = "definition-add"; add.textContent = "添加属性 / Add property";
  add.addEventListener("click", () => {
    const propertyId = firstUnusedDefinitionId(owner.properties, "property_id", "property");
    owner.properties.push({ property_id: propertyId, name: `属性 ${propertyId.split("_").at(-1)}`, description: "请补充属性定义。", data_type: "string", required: false }); onChange(true);
  });
  section.appendChild(add); container.appendChild(section);
}

function definitionRuntimeBadge(section, item) {
  const mapping = {
    object_types: ["object", "object_type_id"], relation_types: ["relation", "relation_type_id"],
    event_types: ["event", "event_type_id"], action_types: ["action", "action_type_id"],
  };
  const target = mapping[section];
  if (!target) return null;
  const status = definitionRuntimeStatus(target[0], item[target[1]]);
  const badge = document.createElement("span"); badge.className = `definition-runtime-badge is-${status}`;
  badge.textContent = status === "supported" ? "运行支持 / Runtime supported" : status === "definition_only" ? "仅定义 / Definition only" : "运行支持未知 / Runtime unknown";
  return badge;
}

function renderDefinitionCard(section, item, index, draft, onChange, onRemove) {
  const card = document.createElement("article"); card.className = "manifest-definition-card"; card.setAttribute("data-definition-index", index);
  const header = document.createElement("header");
  const heading = document.createElement("h4"); heading.textContent = item.name || `定义 ${index + 1}`; header.appendChild(heading);
  const badge = definitionRuntimeBadge(section, item); if (badge) header.appendChild(badge); card.appendChild(header);
  const objectChoices = definitionChoices(draft, "object_types");
  const ruleChoices = definitionChoices(draft, "rules");
  const capabilityChoices = definitionChoices(draft, "capabilities");
  const relationChoices = definitionChoices(draft, "relation_types");
  const eventChoices = definitionChoices(draft, "event_types");
  const actionChoices = definitionChoices(draft, "action_types");
  const cubeChoices = cubeSemanticChoices(draft);
  const keyed = (definition, refreshOnCommit = false) => ({ ...definition, refreshOnCommit, focusKey: `${section}:${index}:${definition.field}` });
  if (section === "capabilities") {
    appendStructuredField(card, item, keyed({ field: "capability_id", label: "能力 ID / Capability ID" }, true), onChange);
    appendStructuredField(card, item, { field: "name", label: "名称 / Name" }, onChange);
    appendStructuredField(card, item, { field: "description", label: "职责 / Description", multiline: true }, onChange);
    appendStructuredField(card, item, { field: "outcome", label: "结果 / Outcome", multiline: true }, onChange);
    appendStructuredChoices(card, item, { field: "object_type_ids", label: "对象类型", choices: objectChoices }, onChange);
    appendStructuredChoices(card, item, { field: "relation_type_ids", label: "关系类型", choices: relationChoices }, onChange);
    appendStructuredChoices(card, item, { field: "event_type_ids", label: "事件类型", choices: eventChoices }, onChange);
    appendStructuredChoices(card, item, { field: "action_type_ids", label: "动作类型", choices: actionChoices }, onChange);
    appendStructuredChoices(card, item, { field: "cube_semantic_ids", label: "Cube 语义", choices: cubeChoices }, onChange);
    appendStructuredChoices(card, item, { field: "rule_ids", label: "治理规则", choices: ruleChoices }, onChange);
    appendStructuredChoices(card, item, { field: "depends_on_capability_ids", label: "依赖能力（不是执行顺序）", choices: capabilityChoices.filter(([id]) => id !== item.capability_id) }, onChange);
  } else if (section === "object_types") {
    appendStructuredField(card, item, keyed({ field: "object_type_id", label: "对象类型 ID / Object type ID" }, true), onChange);
    appendStructuredField(card, item, { field: "name", label: "名称 / Name" }, onChange);
    appendStructuredField(card, item, { field: "description", label: "说明 / Description", multiline: true }, onChange);
    appendStructuredField(card, item, { field: "key_property", label: "主键属性 / Key property", choices: (item.properties || []).map((property) => [property.property_id, property.name]) }, onChange);
    appendPropertyDefinitions(card, item, onChange, { section, definitionIndex: index });
  } else if (section === "relation_types") {
    appendStructuredField(card, item, keyed({ field: "relation_type_id", label: "关系类型 ID / Relation ID" }, true), onChange);
    appendStructuredField(card, item, { field: "name", label: "名称 / Name" }, onChange);
    appendStructuredField(card, item, { field: "description", label: "说明 / Description", multiline: true }, onChange);
    appendStructuredField(card, item, { field: "source_object_type_id", label: "来源端点 / Source endpoint", choices: objectChoices }, onChange);
    appendStructuredField(card, item, { field: "target_object_type_id", label: "目标端点 / Target endpoint", choices: objectChoices }, onChange);
    appendStructuredField(card, item, { field: "cardinality", label: "基数 / Cardinality", choices: ["one_to_one", "one_to_many", "many_to_one", "many_to_many"].map((value) => [value, value]) }, onChange);
    appendPropertyDefinitions(card, item, onChange, { section, definitionIndex: index });
  } else if (section === "event_types") {
    appendStructuredField(card, item, keyed({ field: "event_type_id", label: "事件类型 ID / Event ID" }, true), onChange);
    appendStructuredField(card, item, { field: "name", label: "名称 / Name" }, onChange);
    appendStructuredField(card, item, { field: "description", label: "说明 / Description", multiline: true }, onChange);
    appendStructuredField(card, item, { field: "subject_object_type_id", label: "主体对象 / Subject object", choices: objectChoices }, onChange);
    appendPropertyDefinitions(card, item, onChange, { section, definitionIndex: index });
  } else if (section === "action_types") {
    appendStructuredField(card, item, keyed({ field: "action_type_id", label: "动作类型 ID / Action ID" }, true), onChange);
    appendStructuredField(card, item, { field: "name", label: "名称 / Name" }, onChange);
    appendStructuredField(card, item, { field: "description", label: "说明 / Description", multiline: true }, onChange);
    appendStructuredField(card, item, { field: "target_object_type_id", label: "目标对象 / Target object", choices: objectChoices }, onChange);
    appendStructuredField(card, item, { field: "required_scope", label: "所需权限 / Required scope" }, onChange);
    appendStructuredField(card, item, { field: "confirmation_required", label: "需要确认 / Confirmation required", boolean: true }, onChange);
    appendStructuredChoices(card, item, { field: "rule_ids", label: "治理规则", choices: ruleChoices }, onChange);
  } else if (section === "bindings") {
    appendStructuredField(card, item, { field: "binding_id", label: "绑定 ID / Binding ID" }, onChange);
    appendStructuredField(card, item, keyed({
      field: "object_type_id", label: "对象类型 / Object type", choices: objectChoices,
      commit: (binding) => {
        const available = draft.object_types?.find((objectType) => objectType.object_type_id === binding.object_type_id)?.properties || [];
        if (!available.some((property) => property.property_id === binding.property_id)) binding.property_id = available[0]?.property_id || "";
      },
    }, true), onChange);
    const properties = draft.object_types?.find((objectType) => objectType.object_type_id === item.object_type_id)?.properties || [];
    appendStructuredField(card, item, { field: "property_id", label: "对象属性 / Object property", choices: properties.map((property) => [property.property_id, property.name]) }, onChange);
    appendStructuredField(card, item, { field: "cube_semantic_id", label: "Cube 语义 / Cube semantic", choices: cubeChoices }, onChange);
  } else if (section === "rules") {
    appendStructuredField(card, item, keyed({ field: "rule_id", label: "规则 ID / Rule ID" }, true), onChange);
    appendStructuredField(card, item, { field: "name", label: "名称 / Name" }, onChange);
    appendStructuredField(card, item, { field: "description", label: "说明 / Description", multiline: true }, onChange);
    appendStructuredField(card, item, { field: "claim_type", label: "声明类型 / Claim type", choices: ["fact", "association", "hypothesis", "recommendation", "action"].map((value) => [value, value]) }, onChange);
  }
  const remove = document.createElement("button"); remove.type = "button"; remove.className = "definition-remove"; remove.textContent = "移除此定义 / Remove definition"; remove.addEventListener("click", onRemove); card.appendChild(remove);
  return card;
}

function firstUnusedDefinitionId(entries, idField, prefix) {
  const existing = new Set((entries || []).map((item) => item?.[idField]));
  let suffix = 1;
  while (existing.has(`${prefix}_${suffix}`)) suffix += 1;
  return `${prefix}_${suffix}`;
}

function defaultManifestDefinition(section, draft) {
  const objectId = draft.object_types?.[0]?.object_type_id || "object_type";
  const propertyId = draft.object_types?.[0]?.properties?.[0]?.property_id || "property_id";
  const ruleId = draft.rules?.[0]?.rule_id;
  const cubeId = cubeSemanticChoices(draft)[0]?.[0] || "cube_semantic";
  const metadata = manifestDefinitionSections.find(([key]) => key === section);
  const prefix = { capabilities: "capability", object_types: "object_type", relation_types: "relation_type", event_types: "event_type", action_types: "action_type", bindings: "binding", rules: "rule" }[section];
  const generatedId = firstUnusedDefinitionId(draft[section], metadata[2], prefix);
  const suffix = generatedId.split("_").at(-1);
  if (section === "capabilities") return { capability_id: generatedId, name: `新能力 ${suffix}`, description: "请补充能力职责。", outcome: "请补充可验收结果。", object_type_ids: [], relation_type_ids: [], event_type_ids: [], action_type_ids: [], cube_semantic_ids: [], rule_ids: ruleId ? [ruleId] : [], depends_on_capability_ids: [] };
  if (section === "object_types") return { object_type_id: generatedId, name: `新对象类型 ${suffix}`, description: "请补充对象定义。", key_property: "object_id", properties: [{ property_id: "object_id", name: "对象标识", description: "稳定对象标识。", data_type: "string", required: true }] };
  if (section === "relation_types") return { relation_type_id: generatedId, name: `新关系 ${suffix}`, description: "请补充关系定义。", source_object_type_id: objectId, target_object_type_id: objectId, cardinality: "many_to_many", properties: [] };
  if (section === "event_types") return { event_type_id: generatedId, name: `新事件 ${suffix}`, description: "请补充事件定义。", subject_object_type_id: objectId, properties: [{ property_id: "occurred_at", name: "发生时间", description: "带时区的事件发生时间。", data_type: "datetime", required: true }] };
  if (section === "action_types") return { action_type_id: generatedId, name: `新动作 ${suffix}`, description: "请补充动作定义；定义不会安装执行器。", target_object_type_id: objectId, required_scope: "action:confirm", confirmation_required: true, rule_ids: ruleId ? [ruleId] : [] };
  if (section === "bindings") return { binding_id: generatedId, object_type_id: objectId, property_id: propertyId, cube_semantic_id: cubeId };
  return { rule_id: generatedId, name: `新规则 ${suffix}`, description: "请补充治理边界。", claim_type: "fact" };
}

function uniqueDefinitionErrors(entries, idField, label) {
  const errors = [];
  const seen = new Set();
  entries.forEach((entry) => {
    const id = String(entry?.[idField] || "").trim();
    if (!manifestIdPattern.test(id)) errors.push(`${label} ID ${id || "（空）"} 格式无效。`);
    else if (seen.has(id)) errors.push(`${label} ID ${id} 重复。`);
    seen.add(id);
  });
  return errors;
}

function validateStructuredManifest(document) {
  const errors = [];
  const requireText = (value, message) => { if (!String(value || "").trim()) errors.push(message); };
  manifestDefinitionSections.forEach(([section, label, idField]) => errors.push(...uniqueDefinitionErrors(document[section] || [], idField, label.split(" /")[0])));
  const objectIds = new Set((document.object_types || []).map((item) => item.object_type_id));
  const relationIds = new Set((document.relation_types || []).map((item) => item.relation_type_id));
  const eventIds = new Set((document.event_types || []).map((item) => item.event_type_id));
  const actionIds = new Set((document.action_types || []).map((item) => item.action_type_id));
  const ruleIds = new Set((document.rules || []).map((item) => item.rule_id));
  const capabilityIds = new Set((document.capabilities || []).map((item) => item.capability_id));
  const cubeIds = new Set(cubeSemanticChoices(document).map(([id]) => id));
  const propertiesByObject = new Map();
  (document.object_types || []).forEach((objectType) => {
    requireText(objectType.name, `对象 ${objectType.object_type_id} 的名称不能为空。`);
    requireText(objectType.description, `对象 ${objectType.object_type_id} 的说明不能为空。`);
    const properties = objectType.properties || [];
    errors.push(...uniqueDefinitionErrors(properties, "property_id", `对象 ${objectType.object_type_id} 的属性`));
    const ids = new Set(properties.map((property) => property.property_id)); propertiesByObject.set(objectType.object_type_id, ids);
    properties.forEach((property) => {
      requireText(property.name, `对象 ${objectType.object_type_id} 的属性 ${property.property_id} 名称不能为空。`);
      requireText(property.description, `对象 ${objectType.object_type_id} 的属性 ${property.property_id} 说明不能为空。`);
    });
    if (!ids.has(objectType.key_property)) errors.push(`对象 ${objectType.object_type_id} 的主键属性 ${objectType.key_property} 不存在。`);
  });
  (document.relation_types || []).forEach((relation) => {
    requireText(relation.name, `关系 ${relation.relation_type_id} 的名称不能为空。`);
    requireText(relation.description, `关系 ${relation.relation_type_id} 的说明不能为空。`);
    errors.push(...uniqueDefinitionErrors(relation.properties || [], "property_id", `关系 ${relation.relation_type_id} 的属性`));
    if (!objectIds.has(relation.source_object_type_id)) errors.push(`关系 ${relation.relation_type_id} 的来源对象类型 ${relation.source_object_type_id} 不存在。`);
    if (!objectIds.has(relation.target_object_type_id)) errors.push(`关系 ${relation.relation_type_id} 的目标对象类型 ${relation.target_object_type_id} 不存在。`);
  });
  (document.event_types || []).forEach((event) => {
    requireText(event.name, `事件 ${event.event_type_id} 的名称不能为空。`);
    requireText(event.description, `事件 ${event.event_type_id} 的说明不能为空。`);
    errors.push(...uniqueDefinitionErrors(event.properties || [], "property_id", `事件 ${event.event_type_id} 的属性`));
    if (!objectIds.has(event.subject_object_type_id)) errors.push(`事件 ${event.event_type_id} 的主体对象类型 ${event.subject_object_type_id} 不存在。`);
  });
  (document.action_types || []).forEach((action) => {
    requireText(action.name, `动作 ${action.action_type_id} 的名称不能为空。`);
    requireText(action.description, `动作 ${action.action_type_id} 的说明不能为空。`);
    requireText(action.required_scope, `动作 ${action.action_type_id} 的所需权限不能为空。`);
    if (!objectIds.has(action.target_object_type_id)) errors.push(`动作 ${action.action_type_id} 的目标对象类型 ${action.target_object_type_id} 不存在。`);
    (action.rule_ids || []).forEach((id) => { if (!ruleIds.has(id)) errors.push(`动作 ${action.action_type_id} 引用了不存在的规则 ${id}。`); });
  });
  (document.bindings || []).forEach((binding) => {
    if (!objectIds.has(binding.object_type_id)) errors.push(`绑定 ${binding.binding_id} 的对象类型 ${binding.object_type_id} 不存在。`);
    else if (!propertiesByObject.get(binding.object_type_id)?.has(binding.property_id)) errors.push(`绑定 ${binding.binding_id} 的对象属性 ${binding.property_id} 不存在。`);
    if (!cubeIds.has(binding.cube_semantic_id)) errors.push(`绑定 ${binding.binding_id} 的 Cube 语义 ${binding.cube_semantic_id} 不存在。`);
  });
  (document.capabilities || []).forEach((capability) => {
    requireText(capability.name, `能力 ${capability.capability_id} 的名称不能为空。`);
    requireText(capability.description || capability.what_it_does, `能力 ${capability.capability_id} 的说明不能为空。`);
    requireText(capability.outcome || capability.outcomes?.[0], `能力 ${capability.capability_id} 的结果不能为空。`);
    const references = [["对象类型", capability.object_type_ids, objectIds], ["关系类型", capability.relation_type_ids, relationIds], ["事件类型", capability.event_type_ids, eventIds], ["动作类型", capability.action_type_ids, actionIds], ["Cube 语义", capability.cube_semantic_ids, cubeIds], ["规则", capability.rule_ids, ruleIds], ["能力", capability.depends_on_capability_ids, capabilityIds]];
    references.forEach(([label, ids, known]) => (ids || []).forEach((id) => { if (!known.has(id)) errors.push(`能力 ${capability.capability_id} 引用了不存在的${label} ${id}。`); }));
    if ((capability.depends_on_capability_ids || []).includes(capability.capability_id)) errors.push(`能力 ${capability.capability_id} 不能依赖自身。`);
  });
  (document.rules || []).forEach((rule) => {
    requireText(rule.name, `规则 ${rule.rule_id} 的名称不能为空。`);
    requireText(rule.description, `规则 ${rule.rule_id} 的说明不能为空。`);
  });
  return errors;
}

function changedDefinitionCount(before, after, idField) {
  const beforeById = new Map((before || []).map((item) => [item[idField], canonicalManifestValue(item)]));
  const afterById = new Map((after || []).map((item) => [item[idField], canonicalManifestValue(item)]));
  const ids = new Set([...beforeById.keys(), ...afterById.keys()]);
  return [...ids].filter((id) => JSON.stringify(beforeById.get(id)) !== JSON.stringify(afterById.get(id))).length;
}

function manifestDefinitionDiff(before, after) {
  return manifestDefinitionSections.map(([section, label, idField]) => ({ section, label: label.split(" /")[0], count: changedDefinitionCount(before[section], after[section], idField) })).filter((item) => item.count);
}

function renderManifestDiff(before, after) {
  const root = document.createElement("section"); root.className = "manifest-definition-diff"; root.setAttribute("data-manifest-diff", "");
  const heading = document.createElement("h3"); heading.textContent = "变更预览 / Diff"; root.appendChild(heading);
  const changes = manifestDefinitionDiff(before, after);
  if (!changes.length) { const empty = document.createElement("p"); empty.textContent = "尚未修改定义。"; root.appendChild(empty); return root; }
  const list = document.createElement("ul"); changes.forEach((change) => { const item = document.createElement("li"); item.textContent = `${change.label}：${change.count} 项变更`; list.appendChild(item); }); root.appendChild(list);
  return root;
}

function renderManifestPreview(manifestDocument) {
  const details = document.createElement("details"); details.className = "manifest-document-preview"; details.setAttribute("data-manifest-preview", "");
  const summary = document.createElement("summary"); summary.textContent = "查看完整文档预览 / Full document preview"; details.appendChild(summary);
  const raw = document.createElement("pre"); raw.textContent = JSON.stringify(manifestDocument, null, 2); details.appendChild(raw); return details;
}

async function buildStructuredManifestDraft(document) {
  if (!ontologyManifest) throw new Error("请先加载当前已发布 manifest。");
  const errors = validateStructuredManifest(document);
  if (errors.length) throw new Error(errors.join("\n"));
  const draft = JSON.parse(JSON.stringify(document));
  draft.version = nextManifestVersion(ontologyManifest.version); draft.status = "draft";
  draft.content_hash = await sha256ManifestDocument(draft);
  return draft;
}

function renderManifestDefinitionEditor() {
  const form = document.createElement("form"); form.className = "manifest-definition-editor"; form.setAttribute("data-manifest-definition-editor", "");
  const state = { draft: JSON.parse(JSON.stringify(ontologyManifest)), reason: "", openSections: new Set(["capabilities", "object_types"]) };
  const heading = document.createElement("h3"); heading.textContent = "结构化 Semantic Manifest 编辑器"; form.appendChild(heading);
  const boundary = document.createElement("p"); boundary.className = "definition-boundary"; boundary.textContent = "只修改定义：不会创建实例或安装可执行动作，也不会制造事件数据。发布后是否可运行，以 context.runtime_support 为准。"; form.appendChild(boundary);
  const identity = document.createElement("div"); identity.className = "definition-identity";
  appendCapabilityEditField(identity, { field: "base_version", label: "基础版本 / Base version", value: ontologyManifest.version, readOnly: true });
  appendCapabilityEditField(identity, { field: "base_hash", label: "基础哈希 / Base hash", value: ontologyManifest.content_hash, readOnly: true });
  form.appendChild(identity);
  const sectionsHost = document.createElement("div"); sectionsHost.className = "manifest-definition-sections"; form.appendChild(sectionsHost);
  const previewHost = document.createElement("div"); previewHost.className = "manifest-preview-host"; form.appendChild(previewHost);
  const refreshPreview = () => previewHost.replaceChildren(renderManifestDiff(ontologyManifest, state.draft), renderManifestPreview(state.draft));
  const renderSections = (focusKey = "") => {
    sectionsHost.querySelectorAll("[data-section]").forEach((section) => {
      if (section.open) state.openSections.add(section.dataset.section); else state.openSections.delete(section.dataset.section);
    });
    sectionsHost.replaceChildren();
    manifestDefinitionSections.forEach(([section, label]) => {
      const group = document.createElement("details"); group.className = "manifest-definition-section"; group.setAttribute("data-section", section); group.open = state.openSections.has(section);
      group.addEventListener("toggle", () => { if (group.open) state.openSections.add(section); else state.openSections.delete(section); });
      const summary = document.createElement("summary"); summary.textContent = `${label} · ${(state.draft[section] || []).length}`; group.appendChild(summary);
      const entries = document.createElement("div"); entries.className = "manifest-definition-entries";
      (state.draft[section] || []).forEach((item, index) => {
        const onChange = (rerender = false, nextFocusKey = "") => { refreshPreview(); if (rerender) renderSections(nextFocusKey); };
        entries.appendChild(renderDefinitionCard(section, item, index, state.draft, onChange, () => { state.draft[section].splice(index, 1); renderSections(); refreshPreview(); }));
      });
      const add = document.createElement("button"); add.type = "button"; add.className = "definition-add"; add.setAttribute("data-add-definition", section); add.textContent = "添加定义 / Add definition";
      add.addEventListener("click", () => { state.draft[section].push(defaultManifestDefinition(section, state.draft)); renderSections(); refreshPreview(); }); entries.appendChild(add);
      group.appendChild(entries); sectionsHost.appendChild(group);
    });
    if (focusKey) sectionsHost.querySelector(`[data-focus-key='${focusKey}']`)?.focus();
  };
  renderSections(); refreshPreview();
  const reason = appendCapabilityEditField(form, { field: "reason", label: "修改原因 / Reason", value: "", multiline: true });
  reason.addEventListener("input", () => { state.reason = reason.value.trim(); });
  const validation = document.createElement("div"); validation.className = "manifest-validation"; validation.setAttribute("data-manifest-validation", ""); form.appendChild(validation);
  const status = document.createElement("p"); status.setAttribute("role", "status"); status.setAttribute("aria-live", "polite"); form.appendChild(status);
  const save = document.createElement("button"); save.type = "submit"; save.textContent = "保存完整草稿 / Save full draft"; form.appendChild(save);
  form.addEventListener("submit", async (event) => {
    event.preventDefault(); state.reason = reason.value.trim();
    const errors = validateStructuredManifest(state.draft);
    validation.replaceChildren();
    if (!state.reason) errors.push("请填写修改原因。");
    if (errors.length) {
      const list = document.createElement("ul"); errors.forEach((message) => { const item = document.createElement("li"); item.textContent = message; list.appendChild(item); }); validation.appendChild(list);
      capabilityFormStatus(form, "草稿未保存：请修正结构化校验错误。"); return;
    }
    save.disabled = true; capabilityFormStatus(form, "正在生成带哈希的完整草稿…");
    try {
      const document = await buildStructuredManifestDraft(state.draft);
      const change = await requestManifestChange("", { method: "POST", body: { base_version: ontologyManifest.version, reason: state.reason, document } });
      capabilityFormStatus(form, `草稿 ${change.change_id} 已保存。`); renderManifestDraftControls(form, change);
    } catch (error) { capabilityFormStatus(form, error.message); save.disabled = false; }
  });
  return form;
}

function capabilityFormStatus(form, message) {
  const status = form.querySelector("[role='status']");
  if (status) status.textContent = message;
}

async function requestManifestChange(path, { method = "GET", body } = {}) {
  const options = {
    credentials: "same-origin",
    headers: jsonRequestHeaders(),
    ...(method !== "GET" ? { method } : {}),
    ...(body ? { body: JSON.stringify(body) } : {}),
  };
  const response = await fetch(`/ontology/manifest/change-requests${path}`, {
    ...options,
  });
  if (!response.ok) throw Object.assign(new Error(`Manifest 变更请求失败（${response.status}）`), { status: response.status });
  return response.json();
}

function renderManifestDraftControls(form, change) {
  form.querySelector(".manifest-change-controls")?.remove();
  const controls = document.createElement("div"); controls.className = "capability-edit-controls manifest-change-controls";
  const detail = document.createElement("p"); detail.textContent = `变更 ${change.change_id} · 状态 ${change.status} · 请求版本 ${change.version}`; controls.appendChild(detail);
  if (change.status === "draft") {
    const submit = document.createElement("button"); submit.type = "button"; submit.textContent = "提交审核";
    submit.addEventListener("click", async () => {
      submit.disabled = true;
      try {
        const updated = await requestManifestChange(`/${encodeURIComponent(change.change_id)}/submit`, { method: "POST", body: { expected_version: change.version } });
        capabilityFormStatus(form, `变更 ${updated.change_id} 已提交审核。`);
        renderManifestDraftControls(form, { ...change, ...updated });
      } catch (error) {
        capabilityFormStatus(form, error.message); submit.disabled = false;
      }
    });
    controls.appendChild(submit);
  }
  form.appendChild(controls);
}

function renderCapabilityEditForm(capability, index) {
  const form = document.createElement("form"); form.className = "capability-edit-form";
  form.setAttribute("data-capability-form", "");
  form.dataset.capabilityId = manifestCapabilityId(capability, index);
  form.dataset.baseVersion = String(ontologyManifest?.version ?? "");
  const heading = document.createElement("h3"); heading.textContent = `修改能力 ${manifestCapabilityName(capability, index)}`; form.appendChild(heading);
  appendCapabilityEditField(form, { field: "base_version", label: "基础版本 / Base version", value: form.dataset.baseVersion, readOnly: true });
  appendCapabilityEditField(form, { field: "description", label: "它做什么 / What it does", value: capability.description || capability.what_it_does || "", multiline: true });
  appendCapabilityEditField(form, { field: "outcome", label: "结果 / Outcome", value: capability.outcome || "", multiline: true });
  appendCapabilityEditField(form, { field: "reason", label: "修改原因 / Reason", value: "", multiline: true });
  const status = document.createElement("p"); status.setAttribute("role", "status"); status.setAttribute("aria-live", "polite"); form.appendChild(status);
  const save = document.createElement("button"); save.type = "submit"; save.textContent = "保存草稿 / Save draft"; form.appendChild(save);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const description = form.querySelector("[data-field='description']").value.trim();
    const outcome = form.querySelector("[data-field='outcome']").value.trim();
    const reason = form.querySelector("[data-field='reason']").value.trim();
    if (!description || !outcome || !reason) { capabilityFormStatus(form, "请填写能力说明、结果和修改原因。"); return; }
    save.disabled = true; capabilityFormStatus(form, "正在生成带哈希的完整草稿…");
    try {
      const proposedDocument = await buildCapabilityManifestDraft({ capabilityId: form.dataset.capabilityId, description, outcome });
      const change = await requestManifestChange("", {
        method: "POST",
        body: { base_version: Number(form.dataset.baseVersion), reason, document: proposedDocument },
      });
      capabilityFormStatus(form, `草稿 ${change.change_id} 已保存。`);
      renderManifestDraftControls(form, change);
    } catch (error) {
      capabilityFormStatus(form, error.message); save.disabled = false;
    }
  });
  return form;
}

function renderManifestChangeReview(change) {
  if (!manifestChangeReview) return null;
  const root = document.createElement("section"); root.className = "manifest-change-card";
  const heading = document.createElement("h3"); heading.textContent = `Manifest 变更 ${change.change_id}`; root.appendChild(heading);
  const detail = document.createElement("p"); detail.textContent = `状态 ${change.status} · 请求版本 ${change.version} · 基础 manifest 版本 ${change.base_version}`; root.appendChild(detail);
  if (change.reason) { const reason = document.createElement("p"); reason.textContent = `修改原因 ${change.reason}`; root.appendChild(reason); }
  if (change.document && ontologyManifest) {
    root.appendChild(renderManifestDiff(ontologyManifest, change.document));
    root.appendChild(renderManifestPreview(change.document));
  }
  const status = document.createElement("p"); status.setAttribute("role", "status"); status.setAttribute("aria-live", "polite"); root.appendChild(status);
  const controls = document.createElement("div"); controls.className = "capability-edit-controls";
  const run = (command, body) => async () => {
    try {
      const updated = await requestManifestChange(`/${encodeURIComponent(change.change_id)}/${command}`, { method: "POST", body: body() });
      manifestChangeReview.replaceChildren(renderManifestChangeReview({ ...change, ...updated }));
    } catch (error) { status.textContent = error.message; }
  };
  if (change.status === "draft") {
    const submit = document.createElement("button"); submit.type = "button"; submit.textContent = "提交审核";
    submit.addEventListener("click", run("submit", () => ({ expected_version: change.version }))); controls.appendChild(submit);
  }
  if (change.status === "pending_review") {
    const reviewReason = document.createElement("input"); reviewReason.type = "text"; reviewReason.placeholder = "拒绝原因（拒绝时必填）"; reviewReason.setAttribute("data-field", "review_reason"); controls.appendChild(reviewReason);
    const approve = document.createElement("button"); approve.type = "button"; approve.textContent = "批准";
    approve.addEventListener("click", run("approve", () => ({ expected_request_version: change.version, expected_manifest_version: change.base_version }))); controls.appendChild(approve);
    const reject = document.createElement("button"); reject.type = "button"; reject.textContent = "拒绝";
    reject.addEventListener("click", run("reject", () => ({ expected_version: change.version, reason: reviewReason.value.trim() }))); controls.appendChild(reject);
  }
  if (controls.childElementCount) root.appendChild(controls);
  manifestChangeReview.replaceChildren(root);
  return root;
}

async function loadManifestChange(changeId = manifestReviewChangeId?.value.trim()) {
  const id = String(changeId || "").trim();
  if (!id) { manifestChangeReview.textContent = "请输入 manifest 变更 ID。"; return null; }
  loadManifestChangeButton.disabled = true;
  try {
    const change = await requestManifestChange(`/${encodeURIComponent(id)}`);
    return renderManifestChangeReview(change);
  } catch (error) {
    manifestChangeReview.textContent = error.message; return null;
  } finally { loadManifestChangeButton.disabled = false; }
}

function renderCapabilityWorkspace() {
  if (!ontologyManifest || !capabilityList) return null;
  const projection = projectManifestCapabilities(ontologyManifest, { query: capabilitySearch?.value });
  const selected = capabilityById(ontologyCapabilityId) || projection.items[0] || null;
  ontologyCapabilityId = selected?.id || null;
  manifestIdentity.textContent = `已发布 / Published · ${ontologyManifest.name || ontologyManifest.manifest_id || "Semantic Manifest"} · v${ontologyManifest.version ?? "—"} · ${ontologyManifest.content_hash || "hash unavailable"}`;
  capabilityList.replaceChildren();
  projection.items.forEach((item) => {
    const option = document.createElement("button"); option.type = "button"; option.className = "capability-option"; option.setAttribute("role", "option"); option.setAttribute("data-capability-id", item.id);
    option.setAttribute("aria-selected", String(item.id === ontologyCapabilityId));
    const label = document.createElement("strong"); label.textContent = manifestCapabilityName(item.capability, item.index);
    const description = document.createElement("span"); description.textContent = capabilityDescription(item.capability);
    option.appendChild(label); option.appendChild(description);
    option.addEventListener("click", () => { ontologyCapabilityId = item.id; renderCapabilityWorkspace(); });
    capabilityList.appendChild(option);
  });
  capabilityListStatus.textContent = projection.total === projection.items.length ? `${projection.total} 项已发布能力` : `显示 ${projection.items.length} / ${projection.total} 项能力；请继续搜索`;
  capabilitySemantics.replaceChildren(); capabilityExecutionGraph.replaceChildren(); capabilityOutcomeGraph.replaceChildren();
  if (selected) {
    capabilitySemantics.appendChild(renderCapabilitySemantics(selected.capability, selected.index));
    capabilityExecutionGraph.appendChild(renderCapabilityGraph(selected.capability, "execution"));
    capabilityOutcomeGraph.appendChild(renderCapabilityGraph(selected.capability, "outcome"));
  } else {
    const empty = document.createElement("p"); empty.textContent = "没有符合条件的已发布能力。"; capabilitySemantics.appendChild(empty);
  }
  return projection;
}

async function loadOntologyManifest() {
  if (!capabilityWorkbench) return null;
  try {
    const requestOptions = { headers: jsonRequestHeaders(), credentials: "same-origin" };
    const manifestRequest = fetch("/ontology/manifest", requestOptions);
    const contextRequest = fetch("/ontology/context", requestOptions).catch(() => null);
    const response = await manifestRequest;
    if (!response.ok) throw new Error(`加载 Semantic Manifest 失败（${response.status}）`);
    const manifest = await response.json();
    if (!Array.isArray(manifest?.capabilities)) throw new Error("已发布 Semantic Manifest 缺少 capabilities。");
    ontologyManifest = manifest;
    try {
      const contextResponse = await contextRequest;
      const context = contextResponse?.ok ? await contextResponse.json() : null;
      ontologyRuntimeSupport = context?.runtime_support || null;
    } catch (_error) { ontologyRuntimeSupport = null; }
    ontologyManifestLoaded = true;
    const projection = renderCapabilityWorkspace();
    showRequestStatus(`能力已同步：${projection.total} 项已发布能力 · v${manifest.version ?? "—"}。`);
    return manifest;
  } catch (error) {
    manifestIdentity.textContent = error.message;
    capabilityListStatus.textContent = "无法加载已发布能力。";
    return null;
  }
}

function showOntologyWorkspaceMode(mode) {
  const capability = mode !== "business";
  ontologyWorkspaceMode = capability ? "capability" : "business";
  capabilityWorkbench.hidden = !capability; businessTopologyPanel.hidden = capability;
  ontologyWorkspaceModeCapability.classList.toggle("active", capability); ontologyWorkspaceModeCapability.setAttribute("aria-selected", String(capability));
  ontologyWorkspaceModeBusiness.classList.toggle("active", !capability); ontologyWorkspaceModeBusiness.setAttribute("aria-selected", String(!capability));
  if (capability && !ontologyManifestLoaded) loadOntologyManifest();
  if (!capability && !ontologyTopologyLoaded) loadOntologyTopology();
}

function buildOntologyTopology(catalog) {
  const sources = Object.fromEntries(ontologyKinds.map((kind) => [kind, catalog[kind] || []]));
  const nodes = [];
  const edges = [];
  const metricNodeByMember = new Map();

  sources.object.forEach((source) => {
    const payload = semanticPayload(source);
    const id = semanticTargetId(source, "object");
    const typeCopy = objectTypeCopy[payload.object_type] || { zh: payload.object_type || "业务对象", en: "Business object" };
    nodes.push({
      key: id,
      id,
      kind: "object",
      label: payload.name || id,
      english: typeCopy.en,
      technical: payload.object_type || typeCopy.zh,
      source,
    });
  });

  sources.event.forEach((source) => {
    const payload = semanticPayload(source);
    const id = semanticTargetId(source, "event");
    const key = `event:${id}`;
    const typeCopy = eventTypeCopy[payload.event_type] || { zh: payload.event_type || "业务事件", en: "Business event" };
    nodes.push({ key, id, kind: "event", label: typeCopy.zh, english: typeCopy.en, technical: payload.occurred_at || payload.event_type, source });
    if (payload.campaign_id) {
      edges.push({ kind: "event", source: payload.campaign_id, target: key, label: "产生事件 / Produces", sourceRecord: source });
    }
  });

  sources.metric_reference.forEach((source) => {
    const payload = semanticPayload(source);
    const id = semanticTargetId(source, "metric_reference");
    const key = `metric:${id}`;
    const memberCopy = cubeMemberCopy[payload.cube_member_id] || { zh: payload.display_name || payload.metric_id || id, en: "Cube metric" };
    nodes.push({ key, id, kind: "metric_reference", label: payload.display_name || memberCopy.zh, english: memberCopy.en, technical: payload.cube_member_id || id, source });
    if (payload.cube_member_id) metricNodeByMember.set(payload.cube_member_id, key);
  });

  const cubeMembers = new Set();
  sources.binding.forEach((source) => {
    const payload = semanticPayload(source);
    if (!payload.object_id || !payload.cube_member_id) return;
    const target = metricNodeByMember.get(payload.cube_member_id) || `cube:${payload.cube_member_id}`;
    if (!metricNodeByMember.has(payload.cube_member_id)) cubeMembers.add(payload.cube_member_id);
    edges.push({ kind: "binding", source: payload.object_id, target, label: `映射 / Maps · ${payload.cube_filter_value || "未配置"}`, sourceRecord: source });
  });

  [...cubeMembers].sort().forEach((member) => {
    const memberCopy = cubeMemberCopy[member] || { zh: "Cube 语义成员", en: "Cube semantic member" };
    nodes.push({ key: `cube:${member}`, id: member, kind: "cube_member", label: memberCopy.zh, english: memberCopy.en, technical: member, source: null });
  });

  sources.link.forEach((source) => {
    const payload = semanticPayload(source);
    if (!payload.source_object_id || !payload.target_object_id) return;
    edges.push({ kind: "link", source: payload.source_object_id, target: payload.target_object_id, label: linkTypeCopy[payload.link_type] || `关系 / Relation · ${payload.link_type || "未命名"}`, sourceRecord: source });
  });

  return { nodes, edges, sourceCount: ontologyKinds.reduce((count, kind) => count + sources[kind].length, 0) };
}

function topologyAdjacency(topology) {
  const adjacency = new Map(topology.nodes.map((node) => [node.key, new Set()]));
  topology.edges.forEach((edge) => {
    if (!adjacency.has(edge.source) || !adjacency.has(edge.target)) return;
    adjacency.get(edge.source).add(edge.target);
    adjacency.get(edge.target).add(edge.source);
  });
  return adjacency;
}

function buildOntologyViews(topology) {
  const allKeys = topology.nodes.map((node) => node.key);
  const views = [{ id: "all", label: "全局概览 / Overview", nodeKeys: allKeys }];
  const adjacency = topologyAdjacency(topology);
  const remaining = new Set(allKeys);
  const components = [];
  while (remaining.size) {
    const queue = [remaining.values().next().value];
    const component = [];
    remaining.delete(queue[0]);
    while (queue.length) {
      const key = queue.shift(); component.push(key);
      (adjacency.get(key) || []).forEach((next) => {
        if (!remaining.has(next)) return;
        remaining.delete(next); queue.push(next);
      });
    }
    components.push(component);
  }
  if (components.length <= 1) return views;
  const nodeByKey = new Map(topology.nodes.map((node) => [node.key, node]));
  components.sort((left, right) => right.length - left.length || left[0].localeCompare(right[0]));
  components.forEach((nodeKeys, index) => {
    const primary = nodeKeys.map((key) => nodeByKey.get(key)).find((node) => node?.kind === "object") || nodeByKey.get(nodeKeys[0]);
    views.push({
      id: `component:${encodeURIComponent(nodeKeys[0])}`,
      label: `${primary?.label || `语义链路 ${index + 1}`} / ${primary?.english || `Graph ${index + 1}`}`,
      nodeKeys,
    });
  });
  return views;
}

function projectOntologyTopology(topology, options = {}) {
  const views = options.views || buildOntologyViews(topology);
  const selectedView = views.find((view) => view.id === (options.viewId || "all")) || views[0];
  let visibleKeys = new Set(selectedView?.nodeKeys || topology.nodes.map((node) => node.key));
  const adjacency = topologyAdjacency(topology);
  const focusKey = options.focusKey;
  if (focusKey && visibleKeys.has(focusKey)) {
    const focused = new Set([focusKey]);
    let frontier = [focusKey];
    const depth = Number.isInteger(options.depth) ? options.depth : 2;
    for (let level = 0; level < depth; level += 1) {
      const next = [];
      frontier.forEach((key) => (adjacency.get(key) || []).forEach((neighbour) => {
        if (!visibleKeys.has(neighbour) || focused.has(neighbour)) return;
        focused.add(neighbour); next.push(neighbour);
      }));
      frontier = next;
    }
    visibleKeys = focused;
  }
  const query = String(options.query || "").trim().toLocaleLowerCase();
  if (query) {
    visibleKeys = new Set(topology.nodes.filter((node) => (
      visibleKeys.has(node.key)
      && [node.label, node.english, node.technical, node.id].some((value) => String(value || "").toLocaleLowerCase().includes(query))
    )).map((node) => node.key));
  }
  const orderedNodes = topology.nodes.filter((node) => visibleKeys.has(node.key));
  const totalNodes = orderedNodes.length;
  const maxNodes = Number.isInteger(options.maxNodes) ? options.maxNodes : maxVisibleOntologyNodes;
  const nodes = orderedNodes.slice(0, Math.max(maxNodes, 1));
  const renderedKeys = new Set(nodes.map((node) => node.key));
  const edges = topology.edges.filter((edge) => renderedKeys.has(edge.source) && renderedKeys.has(edge.target));
  return { ...topology, nodes, edges, totalNodes, truncated: totalNodes > nodes.length };
}

function topologyNodeLayout(nodes) {
  const columns = {
    object: nodes.filter((node) => node.kind === "object"),
    event: nodes.filter((node) => node.kind === "event"),
    semantic: nodes.filter((node) => ["cube_member", "metric_reference"].includes(node.kind)),
  };
  const maximumColumnSize = Math.max(1, ...Object.values(columns).map((items) => items.length));
  const rowGap = 112;
  const height = Math.max(660, 150 + maximumColumnSize * rowGap);
  const positions = new Map();
  const place = (items, x) => {
    const contentHeight = Math.max(0, (items.length - 1) * rowGap);
    const startY = 110 + Math.max(0, (height - 180 - contentHeight) / 2);
    items.forEach((node, index) => positions.set(node.key, { x, y: startY + index * rowGap }));
  };
  place(columns.object, 150);
  place(columns.event, 500);
  place(columns.semantic, 850);
  return { positions, width: 1000, height };
}

async function selectOntologySource(source) {
  if (!source) return;
  try {
    const current = await hydrateSemanticSource(source);
    semanticDetail.replaceChildren(renderSemanticSource(current));
    showRequestStatus(`已选择 ${semanticTargetId(current, sourceTargetKind(current))}。`);
  } catch (error) {
    showRequestStatus(error.message);
  }
}

function renderOntologyTopology(topology, options = {}) {
  const root = document.createElement("div");
  root.className = "ontology-map";
  [
    ["01", "业务对象", "Business Objects", "object"],
    ["02", "事件与关系", "Events & Relations", "event"],
    ["03", "Cube 语义", "Cube Semantics", "cube"],
  ].forEach(([index, label, english, kind]) => {
    const layer = document.createElement("section"); layer.className = `ontology-layer ontology-layer-${kind}`;
    const number = document.createElement("span"); number.textContent = index;
    const title = document.createElement("strong"); title.textContent = label;
    const translation = document.createElement("small"); translation.textContent = english;
    layer.appendChild(number); layer.appendChild(title); layer.appendChild(translation); root.appendChild(layer);
  });
  const layout = topologyNodeLayout(topology.nodes, topology.edges);
  const positions = layout.positions;
  root.setAttribute("style", `--topology-width:${layout.width}px;--topology-height:${layout.height}px`);
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.classList.add("ontology-edges");
  svg.setAttribute("viewBox", `0 0 ${layout.width} ${layout.height}`);
  svg.setAttribute("aria-hidden", "true");

  let sameColumnRoute = 0;
  topology.edges.forEach((edge, index) => {
    const start = positions.get(edge.source);
    const end = positions.get(edge.target);
    if (!start || !end) return;
    const group = document.createElementNS("http://www.w3.org/2000/svg", "g");
    group.classList.add("ontology-edge");
    if (options.focusKey && [edge.source, edge.target].includes(options.focusKey)) group.classList.add("is-related");
    else if (options.focusKey) group.classList.add("is-muted");
    group.setAttribute("data-kind", edge.kind);
    const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
    const forward = end.x >= start.x;
    const startX = start.x + (forward ? 96 : -96);
    const endX = end.x + (forward ? -96 : 96);
    const laneOffset = ((index % 5) - 2) * 12;
    const laneX = start.x === end.x
      ? start.x + 120 + sameColumnRoute++ * 18
      : (startX + endX) / 2 + laneOffset;
    path.setAttribute("d", `M ${startX} ${start.y} H ${laneX} V ${end.y} H ${endX}`);
    path.classList.add("ontology-edge-line");
    const hit = document.createElementNS("http://www.w3.org/2000/svg", "path");
    hit.setAttribute("d", path.getAttribute("d"));
    hit.classList.add("ontology-edge-hit");
    hit.setAttribute("data-kind", edge.kind);
    if (edge.sourceRecord) hit.addEventListener("click", () => selectOntologySource(edge.sourceRecord));
    const label = document.createElementNS("http://www.w3.org/2000/svg", "text");
    label.setAttribute("x", laneX);
    label.setAttribute("y", (start.y + end.y) / 2 - 8);
    label.setAttribute("text-anchor", "middle");
    label.textContent = edge.label;
    group.appendChild(path);
    group.appendChild(hit);
    group.appendChild(label);
    svg.appendChild(group);
  });
  root.appendChild(svg);

  topology.nodes.forEach((node) => {
    const position = positions.get(node.key);
    const button = document.createElement("button");
    button.type = "button";
    button.className = `ontology-node ontology-node-${node.kind}`;
    button.dataset.kind = node.kind;
    button.dataset.targetId = node.id;
    button.setAttribute("style", `--node-x:${position.x};--node-y:${position.y}`);
    if (options.focusKey === node.key) button.classList.add("is-focused");
    else if (options.focusKey) button.classList.add("is-context");
    const label = document.createElement("strong");
    label.textContent = node.label;
    const translation = document.createElement("span");
    translation.textContent = node.english;
    const technical = document.createElement("code");
    technical.textContent = node.technical;
    button.appendChild(label);
    button.appendChild(translation);
    button.appendChild(technical);
    if (node.source || options.onNodeSelect) button.addEventListener("click", () => {
      options.onNodeSelect?.(node);
      if (node.source) selectOntologySource(node.source);
    });
    else button.disabled = true;
    root.appendChild(button);
  });
  return root;
}

function populateOntologyViewSelect() {
  if (!ontologyViewSelect) return;
  ontologyViewSelect.replaceChildren();
  ontologyViews.forEach((view) => {
    const option = document.createElement("option"); option.value = view.id; option.textContent = view.label;
    ontologyViewSelect.appendChild(option);
  });
  if (!ontologyViews.some((view) => view.id === ontologyViewId)) ontologyViewId = "all";
  ontologyViewSelect.value = ontologyViewId;
}

function renderOntologyWorkspace() {
  if (!ontologyTopologyData) return null;
  const projection = projectOntologyTopology(ontologyTopologyData, {
    views: ontologyViews,
    viewId: ontologyViewId,
    focusKey: ontologyFocusKey,
    query: ontologySearch?.value,
    maxNodes: maxVisibleOntologyNodes,
  });
  ontologyTopology.replaceChildren(renderOntologyTopology(projection, {
    focusKey: ontologyFocusKey,
    onNodeSelect: (node) => {
      ontologyFocusKey = ontologyFocusKey === node.key ? null : node.key;
      renderOntologyWorkspace();
    },
  }));
  const visible = projection.nodes.length;
  const scope = projection.totalNodes === visible ? `${visible} 个节点` : `显示 ${visible} / ${projection.totalNodes} 个节点`;
  const limit = projection.truncated ? " · 结果较多，请搜索或选择语义视图" : "";
  ontologyTopologyStats.textContent = `${scope} · ${projection.edges.length} 条关系 · ${ontologyTopologyData.sourceCount} 条已发布语义${limit}`;
  ontologyClearFocus.hidden = !ontologyFocusKey && !String(ontologySearch?.value || "").trim();
  return projection;
}

async function loadOntologyTopology() {
  if (!ontologyTopology) return null;
  refreshOntologyTopologyButton && (refreshOntologyTopologyButton.disabled = true);
  showRequestStatus("正在加载完整业务语义拓扑…");
  try {
    const entries = await Promise.all(ontologyKinds.map(async (kind) => {
      const response = await fetch(`/ontology/catalog?kind=${encodeURIComponent(kind)}`, { headers: jsonRequestHeaders(), credentials: "same-origin" });
      if (!response.ok) throw new Error(`加载 ${kind} 失败（${response.status}）`);
      const payload = await response.json();
      return [kind, Array.isArray(payload) ? payload : (payload.items || payload.sources || payload.results || [])];
    }));
    const topology = buildOntologyTopology(Object.fromEntries(entries));
    ontologyTopologyData = topology;
    ontologyViews = buildOntologyViews(topology);
    ontologyFocusKey = null;
    if (ontologySearch) ontologySearch.value = "";
    populateOntologyViewSelect();
    renderOntologyWorkspace();
    showRequestStatus(`拓扑已同步：${topology.sourceCount} 条已发布语义。`);
    ontologyTopologyLoaded = true;
    return topology;
  } catch (error) {
    showRequestStatus(error.message);
    return null;
  } finally {
    if (refreshOntologyTopologyButton) refreshOntologyTopologyButton.disabled = false;
  }
}

function showWorkspace(name) {
  const semantic = name === "semantic";
  conversationView.hidden = semantic; semanticWorkspace.hidden = !semantic;
  conversationNav.classList.toggle("active", !semantic); conversationNav.setAttribute("aria-selected", String(!semantic));
  semanticNav.classList.toggle("active", semantic); semanticNav.setAttribute("aria-selected", String(semantic));
  if (semantic) {
    showOntologyWorkspaceMode(ontologyWorkspaceMode);
    if (ontologyWorkspaceMode === "capability" && !ontologyTopologyLoaded) loadOntologyTopology();
    if (ontologyWorkspaceMode === "business" && !ontologyManifestLoaded) loadOntologyManifest();
  }
}

conversationNav.addEventListener("click", () => showWorkspace("conversation"));
semanticNav.addEventListener("click", () => showWorkspace("semantic"));
loadOntologyChangeButton.addEventListener("click", () => loadOntologyChange());
refreshOntologyTopologyButton?.addEventListener("click", async () => {
  await Promise.all([loadOntologyManifest(), loadOntologyTopology()]);
});
ontologyWorkspaceModeCapability?.addEventListener("click", () => showOntologyWorkspaceMode("capability"));
ontologyWorkspaceModeBusiness?.addEventListener("click", () => showOntologyWorkspaceMode("business"));
capabilitySearch?.addEventListener("input", () => { ontologyCapabilityId = null; renderCapabilityWorkspace(); });
loadManifestChangeButton?.addEventListener("click", () => loadManifestChange());
ontologyViewSelect?.addEventListener("change", () => { ontologyViewId = ontologyViewSelect.value; ontologyFocusKey = null; renderOntologyWorkspace(); });
ontologySearch?.addEventListener("input", () => { ontologyFocusKey = null; renderOntologyWorkspace(); });
ontologyClearFocus?.addEventListener("click", () => { ontologyFocusKey = null; ontologySearch.value = ""; renderOntologyWorkspace(); ontologySearch.focus(); });
document.addEventListener?.("keydown", (event) => { if (event.key === "Escape" && drawer.classList.contains("open")) closeDrawer(); });

function ontologyEvidenceSources(ontologyEvidence) {
  if (!ontologyEvidence) return [];
  if (Array.isArray(ontologyEvidence)) return ontologyEvidence;
  return Object.entries(ontologyEvidence).flatMap(([kind, items]) => (items || []).map((item) => ({
    ...item,
    kind: item.kind || `ontology_${kind.replace(/s$/, "")}`,
    rows: item.rows || [item],
    canonical_id: item.canonical_id || item.id,
  })));
}

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, (char) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[char]));
}

function inlineMarkdown(value) {
  return escapeHtml(value)
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/__([^_]+)__/g, "<strong>$1</strong>");
}

function renderMarkdown(value) {
  const root = document.createElement("div"); root.className = "markdown";
  const lines = String(value || "").split(/\r?\n/); let list = null; let code = null;
  const closeList = () => { if (list) { root.appendChild(list); list = null; } };
  const appendListItem = (tagName, value) => {
    if (list?.tagName !== tagName.toUpperCase()) { closeList(); list = document.createElement(tagName); }
    const item = document.createElement("li"); item.innerHTML = inlineMarkdown(value); list.appendChild(item);
  };
  const isTableLine = (line) => /^\s*\|.*\|\s*$/.test(line);
  const isTableDivider = (line) => /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$/.test(line);
  const renderTableLines = (tableLines) => {
    const table = document.createElement("table"); table.className = "markdown-table";
    const cells = (line) => line.trim().replace(/^\||\|$/g, "").split("|").map((cell) => cell.trim());
    const head = cells(tableLines[0]);
    table.innerHTML = `<thead><tr>${head.map((cell) => `<th>${inlineMarkdown(cell)}</th>`).join("")}</tr></thead>`;
    const body = document.createElement("tbody");
    tableLines.slice(2).forEach((line) => { const row = document.createElement("tr"); cells(line).forEach((cell) => { const td = document.createElement("td"); td.innerHTML = inlineMarkdown(cell); row.appendChild(td); }); body.appendChild(row); });
    table.appendChild(body); root.appendChild(table);
  };
  for (let index = 0; index < lines.length; index += 1) {
    const line = lines[index];
    if (line.trim().startsWith("```")) {
      closeList();
      if (code) { root.appendChild(code); code = null; } else { code = document.createElement("pre"); code.className = "markdown-code"; }
      continue;
    }
    if (code) { code.textContent += `${line}\n`; continue; }
    const trimmed = line.trim();
    if (!trimmed) { closeList(); continue; }
    if (isTableLine(line) && isTableDivider(lines[index + 1] || "")) {
      closeList(); const tableLines = [line, lines[index + 1]]; index += 2;
      while (index < lines.length && isTableLine(lines[index])) { tableLines.push(lines[index]); index += 1; }
      index -= 1; renderTableLines(tableLines); continue;
    }
    const heading = trimmed.match(/^(#{1,3})\s+(.+)$/);
    if (heading) { closeList(); const h = document.createElement(`h${heading[1].length + 2}`); h.innerHTML = inlineMarkdown(heading[2]); root.appendChild(h); continue; }
    const ordered = trimmed.match(/^\d+[.)]\s+(.+)$/);
    if (ordered) { appendListItem("ol", ordered[1]); continue; }
    const bullet = trimmed.match(/^[-*]\s+(.+)$/);
    if (bullet) { appendListItem("ul", bullet[1]); continue; }
    closeList(); const p = document.createElement("p"); p.innerHTML = inlineMarkdown(trimmed); root.appendChild(p);
  }
  closeList(); if (code) root.appendChild(code); return root;
}

function renderConclusionMarkdown(value, claims = []) {
  const lines = String(value || "").split(/\r?\n/);
  const claimTexts = new Set((claims || []).map((claim) => String(claim.display_text || "").trim()).filter(Boolean));
  const filtered = lines.filter((line) => {
    const trimmed = line.trim();
    if (claimTexts.has(trimmed)) return false;
    if (/^\|.*\|$/.test(trimmed) || /^\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?$/.test(trimmed)) return false;
    if (/^[-*]\s+/.test(trimmed)) return false;
    return true;
  });
  return renderMarkdown(filtered.join("\n"));
}

function appendDataConclusion(root, card) {
  if (!card.visualizations?.length) return;
  const spec = card.visualizations[0]; const rows = spec.data || [];
  const equation = breakdownEquation(card.originating_question, spec);
  if (equation) { const detail = document.createElement("p"); detail.className = "generated-breakdown"; detail.textContent = equation; root.appendChild(detail); }
  if (/最高|最低|合计|总计/.test(card.text || "")) return;
  const values = rows.map((row) => ({ label: row[spec.dimension], value: Number(row[spec.measure]) })).filter((item) => Number.isFinite(item.value));
  if (!values.length) return;
  const total = values.reduce((sum, item) => sum + item.value, 0); const highest = values.reduce((a, b) => (a.value >= b.value ? a : b)); const lowest = values.reduce((a, b) => (a.value <= b.value ? a : b));
  const measure = spec.measure?.includes("net_revenue") ? "销售额" : (spec.measure?.split(".").pop() || "指标");
  const paragraph = document.createElement("p"); paragraph.className = "generated-conclusion"; paragraph.textContent = `${measure}合计 ${total.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}；${highest.label}最高（${highest.value.toLocaleString()}），${lowest.label}最低（${lowest.value.toLocaleString()}）。`; root.appendChild(paragraph);
}

function stringify(value) {
  if (typeof value === "string") return value;
  return JSON.stringify(value ?? {}, null, 2);
}

function renderTrace(steps) {
  if (!steps?.length) return null;
  const details = document.createElement("details"); details.className = "trace-card"; details.open = false;
  const summary = document.createElement("summary");
  const summaryTitle = document.createElement("span"); summaryTitle.textContent = "执行轨迹";
  const summaryDetail = document.createElement("small"); summaryDetail.textContent = `${steps.length} 个步骤 · 输入 / 输出可回放`;
  summary.appendChild(summaryTitle); summary.appendChild(summaryDetail); details.appendChild(summary);
  const list = document.createElement("div"); list.className = "trace-list";
  steps.forEach((step, index) => {
    const item = document.createElement("article"); item.className = "trace-step";
    const stepIndex = document.createElement("div"); stepIndex.className = "trace-index"; stepIndex.textContent = index + 1;
    const body = document.createElement("div"); body.className = "trace-body";
    const title = document.createElement("h4"); title.textContent = step.title;
    const description = document.createElement("p"); description.className = "trace-summary"; description.textContent = step.summary || "该步骤已完成";
    const technical = document.createElement("details");
    const technicalSummary = document.createElement("summary"); technicalSummary.textContent = "查看技术详情";
    const grid = document.createElement("div"); grid.className = "trace-grid";
    [["输入", step.input], ["输出", step.output]].forEach(([name, value]) => {
      const column = document.createElement("div");
      const label = document.createElement("span"); label.textContent = name;
      const content = document.createElement("pre"); content.textContent = stringify(value);
      column.appendChild(label); column.appendChild(content); grid.appendChild(column);
    });
    technical.appendChild(technicalSummary); technical.appendChild(grid);
    body.appendChild(title); body.appendChild(description); body.appendChild(technical);
    item.appendChild(stepIndex); item.appendChild(body);
    list.appendChild(item);
  });
  details.appendChild(list); return details;
}

function renderClaims(claims) {
  if (!claims?.length) return null;
  const labels = { fact: "事实", association: "关联", hypothesis: "假设", recommendation: "建议" };
  const section = document.createElement("section"); section.className = "claim-list";
  claims.forEach((claim) => {
    const item = document.createElement("article"); item.className = `claim claim-${claim.type}`;
    const header = document.createElement("div"); header.className = "claim-header";
    const badge = document.createElement("span"); badge.className = "claim-badge"; badge.textContent = labels[claim.type] || claim.type;
    header.appendChild(badge);
    if (claim.requires_confirmation) { const pending = document.createElement("small"); pending.textContent = "需业务确认"; header.appendChild(pending); }
    item.appendChild(header);
    const text = document.createElement("p"); text.textContent = claim.display_text; item.appendChild(text);
    if (claim.source_refs?.length) {
      const sources = document.createElement("div"); sources.className = "claim-sources";
      const uniqueRefs = [...new Set(claim.source_refs)];
      const grouped = new Map();
      uniqueRefs.forEach((sourceRef) => {
        const source = sourceIndex[sourceRef] || { id: sourceRef };
        const category = sourceCategory(source);
        if (!grouped.has(category.key)) grouped.set(category.key, { category, items: [] });
        grouped.get(category.key).items.push({ sourceRef, source });
      });
      grouped.forEach(({ category, items }) => {
        const group = document.createElement("section"); group.className = "source-category-group";
        const label = document.createElement("span"); label.className = "source-group-label"; label.textContent = category.label; group.appendChild(label);
        const links = document.createElement("div"); links.className = "source-group-links";
        items.forEach(({ sourceRef, source }) => {
          const button = document.createElement("button"); button.className = "source-link";
          button.textContent = sourceLabel(source); button.addEventListener("click", () => openSource(sourceRef)); links.appendChild(button);
        });
        group.appendChild(links); sources.appendChild(group);
      });
      if (uniqueRefs.length > 4) {
        const group = document.createElement("details"); group.className = "claim-source-group";
        const counts = [...grouped.values()].map(({ category, items }) => `${category.label} ${items.length}`).join(" · ");
        const summary = document.createElement("summary"); summary.textContent = `查看证据（${counts}）`;
        group.appendChild(summary); group.appendChild(sources); item.appendChild(group);
      } else item.appendChild(sources);
    }
    section.appendChild(item);
  });
  return section;
}

const actionStatusLabels = {
  awaiting_confirmation: "等待确认",
  approved: "已确认",
  executing: "执行中",
  succeeded: "已完成",
  failed: "执行失败",
  cancelled: "已取消",
};

async function requestActionCommand(proposal, command) {
  if (!bearerToken) throw new Error("请先登录后再确认或取消此动作。");
  const response = await fetch(`/actions/${encodeURIComponent(proposal.action_id)}/${command}`, {
    method: "POST",
    credentials: "same-origin",
    headers: jsonRequestHeaders(),
    body: JSON.stringify({ expected_version: proposal.version }),
  });
  if (!response.ok) throw new Error(`操作失败（${response.status}）`);
  const payload = await response.json();
  return payload.action || payload;
}

function renderActionProposal(proposal) {
  if (!proposal) return null;
  const section = document.createElement("section"); section.className = "claim-list";
  const item = document.createElement("article"); item.className = "claim claim-recommendation action-proposal"; section.appendChild(item);
  const header = document.createElement("div"); header.className = "claim-header"; item.appendChild(header);
  const badge = document.createElement("span"); badge.className = "claim-badge"; badge.textContent = "待执行动作"; header.appendChild(badge);
  const status = document.createElement("small"); status.textContent = actionStatusLabels[proposal.status] || proposal.status; header.appendChild(status);
  const reason = document.createElement("p"); reason.textContent = proposal.reason || "活动复核"; item.appendChild(reason);
  const details = document.createElement("small"); details.textContent = `活动 ${proposal.campaign_id} · 动作 ${proposal.action_id} · 版本 ${proposal.version}`; item.appendChild(details);
  if (proposal.status !== "awaiting_confirmation") return section;

  const controls = document.createElement("div"); controls.className = "claim-sources"; item.appendChild(controls);
  [
    ["confirm", "确认执行"],
    ["cancel", "取消"],
  ].forEach(([command, label]) => {
    const button = document.createElement("button"); button.type = "button"; button.className = "source-link"; button.textContent = label;
    button.addEventListener("click", async () => {
      [...controls.children].forEach((control) => { control.disabled = true; });
      status.textContent = "处理中";
      try {
        const action = await requestActionCommand(proposal, command);
        section.replaceWith(renderActionProposal({ ...proposal, ...action }));
      } catch (error) {
        status.textContent = error.message;
        [...controls.children].forEach((control) => { control.disabled = false; });
      }
    });
    controls.appendChild(button);
  });
  return section;
}

function buildCard(card) {
  const ontologySources = ontologyEvidenceSources(card.ontology_evidence);
  const evidence = [...(card.evidence || []), ...ontologySources];
  const originatingQuestion = card.originating_question || card.question || "";
  const indexedEvidence = evidence.map((item) => ({
    ...item,
    source_evidence_id: item.source_evidence_id || item.id,
    source_question: item.source_question || originatingQuestion,
  }));
  Object.assign(sourceIndex, Object.fromEntries(indexedEvidence.flatMap((item) => [item.id, item.canonical_id].filter(Boolean).map((id) => [id, item]))));
  const response = document.createElement("article"); response.className = "assistant-response";
  const avatar = document.createElement("div"); avatar.className = "avatar"; avatar.textContent = "AI"; response.appendChild(avatar);
  const result = document.createElement("section"); result.className = "result"; response.appendChild(result);
  const analysis = document.createElement("section"); analysis.className = "analysis-card";
  const metrics = document.createElement("div"); metrics.className = "metrics";
  (card.metrics || []).forEach((metric) => {
    const display = metricDisplay(metric);
    const button = document.createElement("button"); button.className = "metric";
    button.innerHTML = `<span class="metric-label"></span><span class="metric-value"></span>`;
    button.querySelector(".metric-label").textContent = display.label;
    button.querySelector(".metric-value").textContent = display.value;
    if (metric.source_ref) button.addEventListener("click", () => openSource(metric.source_ref));
    metrics.appendChild(button);
  });
  const summaryText = dataSummary(card); const bindingText = semanticBindingSummary(card);
  if (card.text || summaryText || bindingText) {
    const text = document.createElement("div"); text.className = "answer-copy";
    const hasDataView = (card.visualizations || []).length || (card.tables || []).length;
    const markdown = hasDataView ? renderConclusionMarkdown(card.text, card.claims) : renderMarkdown(card.text);
    if (!markdown.childElementCount && summaryText) { const summary = document.createElement("p"); summary.textContent = summaryText; markdown.appendChild(summary); }
    if (bindingText && !String(card.text || "").includes(bindingText)) { const binding = document.createElement("p"); binding.className = "semantic-binding-summary"; binding.textContent = bindingText; markdown.appendChild(binding); }
    if (hasDataView) appendDataConclusion(markdown, card);
    text.appendChild(markdown); analysis.appendChild(text);
  }
  const contextText = answerContextText(card.semantic_context);
  if (contextText) { const context = document.createElement("p"); context.className = "answer-context"; context.textContent = contextText; analysis.appendChild(context); }
  const claims = renderClaims(card.claims); if (claims) analysis.appendChild(claims);
  const actionProposal = renderActionProposal(card.action_proposal); if (actionProposal) analysis.appendChild(actionProposal);
  if (card.metrics?.length) analysis.appendChild(metrics);
  const tablesBySource = Object.fromEntries((card.tables || []).map((spec) => [spec.source_refs[0], spec]));
  const renderedTables = new Set();
  (card.visualizations || []).forEach((spec) => {
    const table = tablesBySource[spec.source_refs[0]];
    analysis.appendChild(renderVisualization(spec, table));
    if (table) renderedTables.add(table.source_refs[0]);
  });
  (card.tables || []).forEach((spec) => { if (!renderedTables.has(spec.source_refs[0])) analysis.appendChild(renderTable(spec)); });
  if (analysis.childElementCount) result.appendChild(analysis);
  const trace = renderTrace(card.trace); if (trace) result.appendChild(trace);
  return response;
}

function renderCard(card) {
  const result = buildCard(card);
  conversation.appendChild(result); result.scrollIntoView({ behavior: "smooth", block: "end" });
}

function renderLiveCard() {
  const result = buildCard(pendingCard);
  if (liveResult) liveResult.replaceWith(result);
  else conversation.appendChild(result);
  liveResult = result;
  result.scrollIntoView({ behavior: "smooth", block: "end" });
}

function supportedChartTypes(spec) {
  const values = spec.data.map((row) => Number(row[spec.measure])).filter((value) => Number.isFinite(value));
  const types = [{ value: "bar", label: "柱状图" }];
  if (values.length > 1) types.push({ value: "line", label: "折线图" });
  if (values.length > 1 && values.every((value) => value >= 0) && values.some((value) => value > 0)) types.push({ value: "pie", label: "饼图" });
  return types;
}

function renderVisualization(spec, tableSpec) {
  const card = document.createElement("div"); card.className = "chart-card";
  const header = document.createElement("div"); header.className = "chart-header"; header.innerHTML = `<h3 class="chart-title"></h3><div class="view-controls"><div class="view-toggle"><button class="view-button active" data-view="chart" aria-label="图表" title="图表">▥</button><button class="view-button" data-view="table" aria-label="原始表格" title="原始表格">▤</button></div><label class="chart-type-label">图表类型 <select class="chart-type-select"></select></label></div>`;
  header.querySelector("h3").textContent = datasetTitle(spec); const buttons = [...header.querySelectorAll(".view-button")]; const chartSelect = header.querySelector(".chart-type-select");
  supportedChartTypes(spec).forEach((type) => { const option = document.createElement("option"); option.value = type.value; option.textContent = type.label; chartSelect.appendChild(option); });
  card.appendChild(header); const host = document.createElement("div"); host.className = "chart-host"; card.appendChild(host);
  let view = "chart";
  const draw = () => { host.replaceChildren(); host.appendChild(view === "table" && tableSpec ? renderTableContent(tableSpec, false) : renderChart(spec, chartSelect.value)); header.querySelector(".chart-type-label").hidden = view === "table"; buttons.forEach((button) => button.classList.toggle("active", button.dataset.view === view)); };
  buttons.forEach((button) => button.addEventListener("click", () => { view = button.dataset.view; draw(); })); chartSelect.addEventListener("change", draw); draw(); return card;
}

function renderChart(spec, type = "bar") {
  if (type === "pie") return renderPieChart(spec);
  const chart = document.createElement("div"); chart.className = "chart-visual";
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg"); svg.classList.add("chart"); svg.setAttribute("viewBox", "0 0 700 300");
  const values = spec.data.map((row) => Number(row[spec.measure]) || 0); const max = Math.max(...values, 1); const width = 580 / Math.max(values.length, 1); const top = 24; const bottom = 238; const left = 68; const right = 660; const height = bottom - top;
  for (let tick = 0; tick <= 4; tick += 1) {
    const y = bottom - (height * tick / 4); const grid = document.createElementNS("http://www.w3.org/2000/svg", "line"); grid.setAttribute("x1", left); grid.setAttribute("x2", right); grid.setAttribute("y1", y); grid.setAttribute("y2", y); grid.setAttribute("stroke", "var(--color-rule)"); grid.setAttribute("stroke-dasharray", "3 4"); svg.appendChild(grid);
    const label = document.createElementNS("http://www.w3.org/2000/svg", "text"); label.setAttribute("x", left - 10); label.setAttribute("y", y + 4); label.setAttribute("text-anchor", "end"); label.setAttribute("fill", "var(--color-muted)"); label.setAttribute("font-size", "11"); label.textContent = Math.round(max * tick / 4).toLocaleString(); svg.appendChild(label);
  }
  const yAxis = document.createElementNS("http://www.w3.org/2000/svg", "line"); yAxis.setAttribute("x1", left); yAxis.setAttribute("x2", left); yAxis.setAttribute("y1", top); yAxis.setAttribute("y2", bottom); yAxis.setAttribute("stroke", "var(--color-rule-strong)"); svg.appendChild(yAxis);
  const xAxis = document.createElementNS("http://www.w3.org/2000/svg", "line"); xAxis.setAttribute("x1", left); xAxis.setAttribute("x2", right); xAxis.setAttribute("y1", bottom); xAxis.setAttribute("y2", bottom); xAxis.setAttribute("stroke", "var(--color-rule-strong)"); svg.appendChild(xAxis);
  const yTitle = document.createElementNS("http://www.w3.org/2000/svg", "text"); yTitle.setAttribute("x", 16); yTitle.setAttribute("y", 16); yTitle.setAttribute("fill", "var(--color-muted)"); yTitle.setAttribute("font-size", "11"); yTitle.textContent = semanticMemberLabel(spec.measure); svg.appendChild(yTitle);
  if (type === "line") {
    const points = spec.data.map((row, index) => `${left + index * width + width / 2},${bottom - (values[index] / max) * height}`).join(" ");
    const line = document.createElementNS("http://www.w3.org/2000/svg", "polyline"); line.setAttribute("points", points); line.setAttribute("fill", "none"); line.setAttribute("stroke", "var(--color-chart-1)"); line.setAttribute("stroke-width", "3"); svg.appendChild(line);
  }
  spec.data.forEach((row, index) => {
    const barHeight = (values[index] / max) * height; const x = left + index * width + 8; const y = bottom - barHeight;
    const mark = document.createElementNS("http://www.w3.org/2000/svg", type === "line" ? "circle" : "rect");
    if (type === "line") { mark.setAttribute("cx", x + (width - 16) / 2); mark.setAttribute("cy", y); mark.setAttribute("r", "5"); } else { mark.setAttribute("x", x); mark.setAttribute("y", y); mark.setAttribute("width", Math.max(width - 16, 8)); mark.setAttribute("height", barHeight); mark.setAttribute("rx", 6); }
    mark.setAttribute("fill", "var(--color-chart-1)"); mark.style.cursor = "pointer"; mark.addEventListener("click", () => openSource(spec.row_source_refs[index] || spec.source_refs[0])); svg.appendChild(mark);
    const value = document.createElementNS("http://www.w3.org/2000/svg", "text"); value.setAttribute("x", x + Math.max(width - 16, 8) / 2); value.setAttribute("y", Math.max(y - 7, 14)); value.setAttribute("text-anchor", "middle"); value.setAttribute("fill", "var(--color-ink)"); value.setAttribute("font-size", "11"); value.textContent = values[index].toLocaleString(); svg.appendChild(value);
    const label = document.createElementNS("http://www.w3.org/2000/svg", "text"); label.setAttribute("x", x + Math.max(width - 16, 8) / 2); label.setAttribute("y", 260); label.setAttribute("text-anchor", "middle"); label.setAttribute("fill", "var(--color-muted)"); label.setAttribute("font-size", "11"); label.textContent = String(row[spec.dimension]); svg.appendChild(label);
  });
  const xTitle = document.createElement("div"); xTitle.className = "axis-caption"; xTitle.textContent = semanticMemberLabel(spec.dimension); chart.appendChild(svg); chart.appendChild(xTitle); return chart;
}

function renderPieChart(spec) {
  const chart = document.createElement("div"); chart.className = "pie-layout";
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg"); svg.classList.add("pie-chart"); svg.setAttribute("viewBox", "0 0 220 220");
  const values = spec.data.map((row) => Number(row[spec.measure]) || 0); const total = values.reduce((sum, value) => sum + value, 0); let offset = 0; const colors = ["var(--color-chart-1)", "var(--color-chart-2)", "var(--color-chart-3)", "var(--color-chart-4)", "var(--color-chart-5)", "var(--color-chart-6)"];
  values.forEach((value, index) => { const circle = document.createElementNS("http://www.w3.org/2000/svg", "circle"); const length = (value / total) * 276; circle.setAttribute("cx", "110"); circle.setAttribute("cy", "110"); circle.setAttribute("r", "70"); circle.setAttribute("fill", "none"); circle.setAttribute("stroke", colors[index % colors.length]); circle.setAttribute("stroke-width", "42"); circle.setAttribute("stroke-dasharray", `${length} ${276 - length}`); circle.setAttribute("stroke-dashoffset", `${-offset}`); circle.setAttribute("transform", "rotate(-90 110 110)"); circle.style.cursor = "pointer"; circle.addEventListener("click", () => openSource(spec.row_source_refs[index] || spec.source_refs[0])); svg.appendChild(circle); offset += length; });
  chart.appendChild(svg); const legend = document.createElement("div"); legend.className = "pie-legend"; spec.data.forEach((row, index) => { const item = document.createElement("div"); item.innerHTML = `<i style="background:${colors[index % colors.length]}"></i><span></span><strong></strong>`; item.querySelector("span").textContent = row[spec.dimension]; item.querySelector("strong").textContent = `${values[index].toLocaleString()} (${(values[index] / total * 100).toFixed(1)}%)`; legend.appendChild(item); }); chart.appendChild(legend); return chart;
}

function renderTable(spec) {
  const card = document.createElement("div"); card.className = "table-card";
  card.appendChild(renderTableContent(spec)); return card;
}

function renderTableContent(spec, includeHeader = true) {
  const content = document.createElement("div"); content.className = "table-content";
  const header = document.createElement("div"); header.className = "table-header";
  header.innerHTML = `<div><h3></h3><small></small></div><button class="source-link">查看来源</button>`;
  header.querySelector("h3").textContent = datasetTitle(spec);
  header.querySelector("small").textContent = `${spec.data.length} 行 · Cube 原始结果`;
  header.querySelector("button").addEventListener("click", () => openSource(spec.source_refs[0]));
  if (includeHeader) content.appendChild(header);
  const table = document.createElement("table");
  const columns = [...new Set(spec.data.flatMap((row) => Object.keys(row)))];
  table.innerHTML = `<thead><tr>${columns.map((column) => `<th>${escapeHtml(semanticMemberLabel(column))}</th>`).join("")}<th>来源</th></tr></thead>`;
  const body = document.createElement("tbody");
  spec.data.forEach((row, index) => {
    const tr = document.createElement("tr");
    columns.forEach((column) => { const td = document.createElement("td"); td.textContent = formatDataValue(column, row[column]); tr.appendChild(td); });
    const source = document.createElement("td"); const button = document.createElement("button"); button.className = "row-source"; button.textContent = "查看"; button.addEventListener("click", () => openSource(spec.row_source_refs[index] || spec.source_refs[0])); source.appendChild(button); tr.appendChild(source); body.appendChild(tr);
  });
  table.appendChild(body); const scroll = document.createElement("div"); scroll.className = "table-scroll"; scroll.appendChild(table); content.appendChild(scroll); return content;
}

async function consumeSse(response, handlers) {
  const reader = response.body.getReader(); const decoder = new TextDecoder(); let buffer = "";
  while (true) { const { value, done } = await reader.read(); if (done) break; buffer += decoder.decode(value, { stream: true });
    const chunks = buffer.split("\n\n"); buffer = chunks.pop();
    chunks.forEach((chunk) => { const event = chunk.match(/^event: (.+)$/m)?.[1]; const data = chunk.match(/^data: (.+)$/m)?.[1]; if (event && data && handlers[event]) handlers[event](JSON.parse(data)); });
  }
}

composer.addEventListener("submit", async (event) => {
  event.preventDefault(); const value = question.value.trim(); if (!value) return;
  addMessage(value, "user"); question.value = ""; updateQuestionCounter(); composer.querySelector("button").disabled = true;
  const statuses = []; let card; pendingCard = { text: "", metrics: [], visualizations: [], tables: [], evidence: [], claims: [], trace: [], originating_question: value }; liveResult = null;
  try {
    const response = await fetch(`/threads/${threadId}/messages`, { method: "POST", headers: jsonRequestHeaders(), body: JSON.stringify({ question: value }) });
    if (!response.ok) throw new Error(`请求失败：${response.status}`);
    await consumeSse(response, {
      status: (payload) => { statuses.push(addStatus(payload.message)); },
      trace: (payload) => { pendingCard.trace = [...pendingCard.trace.filter((item) => item.id !== payload.step.id), payload.step]; renderLiveCard(); },
      evidence: (payload) => { pendingCard.evidence.push(payload.evidence); renderLiveCard(); },
      visualization: (payload) => { pendingCard.visualizations.push(payload.visualization); renderLiveCard(); },
      text_delta: (payload) => { pendingCard.text = `${pendingCard.text}${payload.text || ""}`; renderLiveCard(); },
      completed: (payload) => { card = { ...payload.answer_card, semantic_context: payload.semantic_context, action_proposal: payload.action_proposal, ontology_evidence: payload.ontology_evidence, originating_question: value }; },
      failed: (payload) => { pendingCard.text = payload.message || "请求失败"; renderLiveCard(); },
      clarification: (payload) => { addMessage(payload.answer || "请补充更多信息", "assistant"); },
    });
    statuses.forEach((item) => item.remove()); if (card) { if (liveResult) liveResult.replaceWith(buildCard(card)); else renderCard(card); }
  } catch (error) { statuses.forEach((item) => item.remove()); addMessage(error.message, "assistant"); }
  finally { composer.querySelector("button").disabled = false; question.focus(); }
});
