import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const networkFetch = globalThis.fetch;
let focusedElement = null;

class FakeClassList {
  constructor() { this.values = new Set(); }
  add(...values) { values.forEach((value) => this.values.add(value)); }
  remove(...values) { values.forEach((value) => this.values.delete(value)); }
  contains(value) { return this.values.has(value); }
  toggle(value, force) {
    const enabled = force ?? !this.values.has(value);
    if (enabled) this.add(value); else this.remove(value);
    return enabled;
  }
}

class FakeElement {
  constructor(tagName = "div") {
    this.tagName = tagName.toUpperCase();
    this.children = [];
    this.classList = new FakeClassList();
    this.listeners = {};
    this.dataset = {};
    this.attributes = {};
    this.value = "";
    this.disabled = false;
    this.hidden = false;
    this._text = "";
  }

  get textContent() { return `${this._text}${this.children.map((child) => child.textContent).join("")}`; }
  set textContent(value) { this._text = String(value ?? ""); this.children = []; }
  get childElementCount() { return this.children.length; }
  appendChild(child) { this.children.push(child); child.parent = this; return child; }
  replaceChildren(...children) { this.children = []; children.forEach((child) => this.appendChild(child)); }
  replaceWith(replacement) { this.replacement = replacement; }
  remove() { this.removed = true; }
  addEventListener(name, listener) { this.listeners[name] = listener; }
  setAttribute(name, value) { this.attributes[name] = String(value); if (name.startsWith("data-")) this.dataset[name.slice(5).replace(/-([a-z])/g, (_, letter) => letter.toUpperCase())] = String(value); }
  getAttribute(name) { return this.attributes[name] ?? null; }
  scrollIntoView() {}
  focus() { focusedElement = this; }

  matches(selector) {
    if (selector.startsWith("#")) return this.attributes.id === selector.slice(1);
    if (selector.startsWith(".")) return this.classList.contains(selector.slice(1)) || this.className?.split(" ").includes(selector.slice(1));
    const attribute = selector.match(/^\[([^=\]]+)(?:=['\"]?([^'\"]+)['\"]?)?\]$/);
    if (attribute) {
      const key = attribute[1];
      const actual = key.startsWith("data-") ? this.dataset[key.slice(5).replace(/-([a-z])/g, (_, letter) => letter.toUpperCase())] : (this.attributes[key] ?? this[key]);
      return actual !== undefined && (attribute[2] === undefined || String(actual) === attribute[2]);
    }
    const input = selector.match(/^(\w+)\[([^=]+)=['\"]?([^'\"]+)['\"]?\]$/);
    if (input) return this.tagName === input[1].toUpperCase() && String(this.attributes[input[2]] ?? this[input[2]]) === input[3];
    return this.tagName === selector.toUpperCase();
  }

  querySelectorAll(selector) {
    const found = [];
    const visit = (element) => {
      element.children.forEach((child) => {
        if (child.matches(selector)) found.push(child);
        visit(child);
      });
    };
    visit(this);
    return found;
  }

  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
}

const roots = new Map();
const root = (selector) => {
  if (!roots.has(selector)) roots.set(selector, new FakeElement());
  return roots.get(selector);
};
const requests = [];
let staleResponse = false;
const topologyCatalog = {
  object: [
    { kind: "object", target_id: "campaign:summer-2026", version: 2, payload: { object_id: "campaign:summer-2026", object_type: "campaign", name: "夏季活动", valid_from: "2026-06-01", valid_to: null } },
    { kind: "object", target_id: "region:cn-south", version: 4, payload: { object_id: "region:cn-south", object_type: "region", name: "华南", valid_from: "2020-01-01", valid_to: null } },
  ],
  link: [
    { kind: "link", target_id: "link:summer-south", version: 5, payload: { link_id: "link:summer-south", link_type: "campaign_active_in_region", source_object_id: "campaign:summer-2026", target_object_id: "region:cn-south", valid_from: "2026-06-01", valid_to: null } },
  ],
  event: [
    { kind: "event", target_id: "event:summer-ended", version: 6, payload: { event_id: "event:summer-ended", event_type: "campaign_ended_early", campaign_id: "campaign:summer-2026", occurred_at: "2026-07-20", planned_end_on: "2026-07-31", actual_end_on: "2026-07-20", valid_from: "2026-07-20", valid_to: null } },
  ],
  binding: [
    { kind: "binding", target_id: "binding:cn-south", version: 7, payload: { binding_id: "binding:cn-south", object_id: "region:cn-south", object_type: "region", cube_member_id: "sales.region", cube_filter_value: "华南", valid_from: "2020-01-01", valid_to: null } },
  ],
  metric_reference: [
    { kind: "metric_reference", target_id: "metric:net-revenue", version: 8, payload: { metric_id: "sales.net_revenue", cube_member_id: "sales.net_revenue", display_name: "净销售额", owner: "财务", certification_status: "certified", valid_from: "2020-01-01", valid_to: null } },
  ],
};
const forbiddenStorage = new Proxy({}, { get() { throw new Error("governance must not access browser storage"); } });
const sessionValues = new Map();
const sessionStorage = {
  getItem: (key) => sessionValues.get(key) || null,
  setItem: (key, value) => sessionValues.set(key, value),
};
const context = {
  console,
  TextDecoder,
  crypto: { randomUUID: () => "thread-id" },
  localStorage: forbiddenStorage,
  sessionStorage,
  document: {
    listeners: {},
    get activeElement() { return focusedElement; },
    addEventListener(name, listener) { this.listeners[name] = listener; },
    querySelector: root,
    createElement: (tagName) => new FakeElement(tagName),
    createElementNS: (_namespace, tagName) => new FakeElement(tagName),
  },
  fetch: async (url, options) => {
    if (url === "/config") return { json: async () => ({ development_identity_enabled: true }) };
    requests.push({ url, options });
    if (staleResponse) return { ok: false, status: 409, json: async () => ({ detail: "stale" }) };
    if (url.startsWith("/ontology/catalog?kind=")) {
      const kind = new URL(url, "http://local").searchParams.get("kind");
      return { ok: true, json: async () => topologyCatalog[kind] || [] };
    }
    if (url === "/ontology/change-requests") return { ok: true, json: async () => ({ change_id: "change-1", version: 2, status: "draft" }) };
    if (url === "/ontology/change-requests/change-1" && !options?.method) return { ok: true, json: async () => ({
      change_id: "change-1",
      target_kind: "object",
      target_id: "region:cn-south",
      base_version: 4,
      proposed_payload: {
        object_id: "region:cn-south", object_type: "region", name: "华南大区",
        valid_from: "2020-01-01", valid_to: null,
      },
      reason: "修正名称",
      source_evidence_id: "old-card-source",
      version: 3,
      status: "pending_review",
      impact_preview: { changed_fields: ["name"], referenced_object_ids: [], valid_from: "2020-01-01", valid_to: null },
    }) };
    if (url.endsWith("/submit")) return { ok: true, json: async () => ({ change_id: "change-1", version: 3, status: "pending_review" }) };
    if (url.endsWith("/approve")) return { ok: true, json: async () => ({ change_id: "change-1", version: 4, status: "approved" }) };
    if (url.endsWith("/reject")) return { ok: true, json: async () => ({ change_id: "change-1", version: 4, status: "rejected" }) };
    if (url.startsWith("/ontology/sources/")) return { ok: true, json: async () => ({
      kind: url.includes("/binding/") ? "binding" : "object",
      target_id: url.includes("/binding/") ? "binding:cn-south" : "region:cn-south",
      version: url.includes("/binding/") ? 7 : 4,
      payload: url.includes("/binding/") ? {
        binding_id: "binding:cn-south", object_id: "region:cn-south", object_type: "region",
        cube_member_id: "sales.region", cube_filter_value: "华南", valid_from: "2020-01-01", valid_to: null,
      } : source.rows[0],
      context: { objects: [], links: [], events: [], bindings: [] },
    }) };
    return { ok: false, status: 404, json: async () => ({}) };
  },
};
context.globalThis = context;
root("#development-identity-field").hidden = true;
vm.createContext(context);
vm.runInContext(fs.readFileSync(new URL("../app/static/app.js", import.meta.url), "utf8"), context);

const source = {
  id: "run-governed-correction:ontology:object:region%3Acn-south",
  kind: "ontology_object",
  canonical_id: "ontology:object:region%3Acn-south",
  target_id: "region:cn-south",
  version: 4,
  rows: [{
    object_id: "region:cn-south",
    object_type: "region",
    name: "华南",
    valid_from: "2020-01-01",
    valid_to: null,
    unsupported_field: "must not render",
  }],
};

const view = context.renderSemanticSource(source);
assert.equal(view.querySelector("[data-field='name']").textContent, "华南");
assert.equal(view.textContent.includes('{"object_id"'), false);
assert.equal(view.textContent.includes("must not render"), false, "unsupported source values stay out of typed details");
assert.equal(requests.length, 0, "rendering a source must not dispatch a write request");
assert.equal(view.querySelector("[data-action='correct']"), null, "controls stay hidden without a governance signal");

const topology = context.buildOntologyTopology(topologyCatalog);
assert.deepEqual(
  Array.from(topology.nodes, (node) => `${node.kind}:${node.id}`).sort(),
  [
    "cube_member:sales.region",
    "event:event:summer-ended",
    "metric_reference:metric:net-revenue",
    "object:campaign:summer-2026",
    "object:region:cn-south",
  ],
  "topology exposes governed objects, events and Cube semantic members without inventing business nodes",
);
assert.deepEqual(
  Array.from(topology.edges, (edge) => `${edge.kind}:${edge.source}->${edge.target}`).sort(),
  [
    "binding:region:cn-south->cube:sales.region",
    "event:campaign:summer-2026->event:event:summer-ended",
    "link:campaign:summer-2026->region:cn-south",
  ],
  "topology derives only relationships declared by governed sources",
);
assert.equal(topology.nodes.find((node) => node.id === "campaign:summer-2026").label, "夏季活动");
assert.equal(topology.nodes.find((node) => node.id === "campaign:summer-2026").english, "Campaign");
assert.equal(topology.nodes.find((node) => node.id === "event:summer-ended").label, "活动提前结束");
assert.equal(topology.nodes.find((node) => node.id === "sales.region").label, "销售区域维度");

const topologyViews = context.buildOntologyViews(topology);
assert.equal(topologyViews[0].id, "all");
assert.equal(topologyViews.length, 3, "one ontology is exposed through an overview and two connected semantic views");
assert.deepEqual(
  Array.from(topologyViews.slice(1), (item) => item.nodeKeys.length).sort((a, b) => a - b),
  [1, 4],
  "semantic views are derived from connected evidence instead of hard-coded business domains",
);
assert.deepEqual(
  Array.from(topologyViews.slice(1), (item) => item.label).sort(),
  ["净销售额 / Net revenue", "夏季活动 / Campaign"].sort(),
  "every generated semantic view has matching business and English labels",
);

const focusedTopology = context.projectOntologyTopology(topology, {
  viewId: "all", views: topologyViews, focusKey: "region:cn-south", depth: 1, maxNodes: 30,
});
assert.deepEqual(
  Array.from(focusedTopology.nodes, (node) => node.key).sort(),
  ["campaign:summer-2026", "cube:sales.region", "region:cn-south"],
  "focus mode keeps the selected object and its immediate governed neighbours",
);
assert.equal(focusedTopology.edges.length, 2);

const searchedTopology = context.projectOntologyTopology(topology, {
  viewId: "all", views: topologyViews, query: "销售额", maxNodes: 30,
});
assert.deepEqual(Array.from(searchedTopology.nodes, (node) => node.technical), ["sales.net_revenue"]);

const crowdedTopology = {
  nodes: Array.from({ length: 45 }, (_, index) => ({
    key: `object-${index}`, id: `object-${index}`, kind: "object", label: `对象 ${index}`,
    english: "Business object", technical: "region", source: null,
  })),
  edges: [],
};
const crowdedProjection = context.projectOntologyTopology(crowdedTopology, { maxNodes: 30 });
assert.equal(crowdedProjection.nodes.length, 30);
assert.equal(crowdedProjection.totalNodes, 45);
assert.equal(crowdedProjection.truncated, true, "large graphs stay bounded and direct the user to search or focus");

const crowdedLayout = context.topologyNodeLayout(crowdedProjection.nodes, crowdedProjection.edges);
assert.ok(crowdedLayout.height > 660, "dense columns grow the canvas instead of collapsing node spacing");
const objectYPositions = crowdedProjection.nodes.map((node) => crowdedLayout.positions.get(node.key).y);
assert.ok(objectYPositions.every((value, index) => index === 0 || value - objectYPositions[index - 1] >= 100));

const renderedTopology = context.renderOntologyTopology(topology);
assert.equal(renderedTopology.querySelectorAll(".ontology-node").length, 5);
assert.equal(renderedTopology.querySelectorAll(".ontology-edge-hit").length, 3);
assert.equal(renderedTopology.querySelectorAll(".ontology-layer").length, 3, "topology has explicit business, event and Cube layers");
assert.match(
  renderedTopology.querySelector(".ontology-edge-line").getAttribute("d"),
  /H .* V .* H/,
  "relations use orthogonal routing instead of overlapping cubic curves",
);

const contextualView = context.renderSemanticSource({
  ...source,
  context: {
    objects: [{ kind: "object", target_id: "campaign:summer-2026", payload: { object_id: "campaign:summer-2026", object_type: "campaign", name: "夏季活动" } }],
    links: [{ kind: "link", target_id: "link:summer-south", payload: { link_id: "link:summer-south", link_type: "campaign_active_in_region" } }],
    events: [{ kind: "event", target_id: "event:summer-ended", payload: { event_id: "event:summer-ended", event_type: "campaign_ended_early" } }],
    bindings: [{ kind: "binding", target_id: "binding:cn-south", payload: { binding_id: "binding:cn-south", cube_member_id: "sales.region", cube_filter_value: "华南" } }],
  },
});
const contextPanel = contextualView.querySelector(".semantic-context");
assert.equal(contextPanel.hidden, true);
await contextualView.querySelector("[data-action='semantic-detail']").listeners.click();
assert.equal(contextPanel.hidden, false, "detail action visibly opens related semantic context");
assert.match(contextPanel.textContent, /夏季活动/);
assert.match(contextPanel.textContent, /sales.region/);

requests.length = 0;
await context.loadOntologyTopology();
assert.deepEqual(
  requests.filter((request) => request.url.startsWith("/ontology/catalog?kind=")).map((request) => request.url).sort(),
  ["binding", "event", "link", "metric_reference", "object"].map((kind) => `/ontology/catalog?kind=${kind}`).sort(),
  "one refresh loads every governed semantic kind needed by the graph",
);
assert.equal(root("#ontology-topology").querySelectorAll(".ontology-node").length, 5);
assert.equal(root("#ontology-view-select").children.length, 3, "the workspace exposes every derived semantic view");
const standaloneView = topologyViews.find((item) => item.nodeKeys.length === 1);
root("#ontology-view-select").value = standaloneView.id;
root("#ontology-view-select").listeners.change();
assert.equal(root("#ontology-topology").querySelectorAll(".ontology-node").length, 1, "switching views renders only that semantic projection");
root("#ontology-view-select").value = "all";
root("#ontology-view-select").listeners.change();
root("#ontology-search").value = "销售额";
root("#ontology-search").listeners.input();
assert.equal(root("#ontology-topology").querySelectorAll(".ontology-node").length, 1, "search narrows the active semantic view");
root("#ontology-clear-focus").listeners.click();
assert.equal(root("#ontology-topology").querySelectorAll(".ontology-node").length, 5, "reset restores the selected semantic view");
const regionNode = root("#ontology-topology").querySelector("[data-target-id='region:cn-south']");
regionNode.listeners.click();
assert.equal(root("#ontology-topology").querySelectorAll(".ontology-node").length, 4, "selecting a node shows its two-hop context instead of the whole graph");
assert.equal(root("#ontology-clear-focus").hidden, false);

const orderedAnswer = context.buildCard({
  text: "华南销售额下降。",
  metrics: [],
  visualizations: [],
  tables: [],
  evidence: [],
  claims: [],
  trace: [{ id: "route", title: "选择能力", summary: "已完成", input: {}, output: {} }],
});
assert.equal(orderedAnswer.querySelector(".result").children[0].className, "analysis-card", "the conclusion appears before the folded execution trace");
assert.equal(orderedAnswer.querySelector(".result").children[1].className, "trace-card");

const hybridClaims = [
  { id: "fact", type: "fact", display_text: "事实：已验证 Cube 数字证据。", source_refs: ["cube-query"] },
  { id: "association", type: "association", display_text: "关联：Cube 数字与 Ontology 业务证据匹配；该关联不证明因果。", source_refs: ["cube-query"] },
];
const hybridConclusion = context.renderConclusionMarkdown([
  "事实：已验证 Cube 数字证据。",
  "关联：Cube 数字与 Ontology 业务证据匹配；该关联不证明因果。",
  "销售额合计 576,508.00；华南最高。",
].join("\n"), hybridClaims);
assert.deepEqual(
  hybridConclusion.children.map((item) => item.innerHTML),
  ["销售额合计 576,508.00；华南最高。"],
  "claim cards own fact and association text instead of duplicating it in the conclusion",
);

const cubeEvidence = {
  id: "run-1:cube:current:row:0",
  canonical_id: "cube:current:row:0",
  kind: "cube_row",
  purpose: "baseline · 第 1 行",
  query: {
    measures: ["sales.net_revenue"],
    filters: [{ member: "sales.region", operator: "equals", values: ["华南"] }],
    timeDimensions: [{ dimension: "sales.order_date", dateRange: ["2026-07-01", "2026-07-31"] }],
  },
  rows: [{ "sales.net_revenue": "151528.00", "sales.order_count": "248" }],
  row_count: 1,
  semantic_context: { definition: "支付金额扣除退款金额", caveats: ["退款按支付日期冲减"] },
};
const previousEvidence = {
  ...cubeEvidence,
  id: "run-1:cube:previous:row:0",
  canonical_id: "cube:previous:row:0",
  rows: [{ "sales.net_revenue": "145000.00" }],
};
const sourceCard = context.buildCard({
  text: "",
  metrics: [],
  visualizations: [],
  tables: [],
  trace: [],
  evidence: [cubeEvidence, previousEvidence, source],
  claims: [{
    id: "many-sources",
    type: "association",
    display_text: "关联：已验证联合证据。",
    source_refs: [cubeEvidence.id, cubeEvidence.id, previousEvidence.id, source.id],
  }],
});
const groupedSources = sourceCard.querySelector(".claim-sources");
assert.equal(groupedSources.querySelectorAll("button").length, 3, "duplicate source references render once");
assert.deepEqual(
  groupedSources.querySelectorAll("button").map((button) => button.textContent),
  ["当前期汇总 · 华南", "上期对比 · 华南", "业务对象 · 华南"],
  "source links explain what each source proves instead of using source numbers",
);
assert.deepEqual(
  groupedSources.querySelectorAll(".source-group-label").map((label) => label.textContent),
  ["数字依据", "业务对象"],
  "source links are grouped by evidence meaning",
);

const cubeSourceView = context.renderEvidenceSource(cubeEvidence);
assert.match(cubeSourceView.textContent, /华南销售额为 151,528.00 元/);
assert.match(cubeSourceView.textContent, /支付金额扣除退款金额/);
assert.match(cubeSourceView.textContent, /2026-07-01 至 2026-07-31/);
const technicalSource = cubeSourceView.querySelector(".source-technical");
assert.equal(technicalSource.open, false, "raw Query and Response stay collapsed by default");
assert.match(technicalSource.querySelector("pre").textContent, /"sales.net_revenue"/);
assert.equal(context.sourceLabel({
  ...cubeEvidence,
  canonical_id: "cube:breakdown:row:0",
  purpose: "breakdown · 第 1 行",
  query: { ...cubeEvidence.query, dimensions: ["sales.region"] },
  rows: [{ "sales.region": "华南", "sales.net_revenue": "151528.00" }],
}), "按销售区域拆分 · 华南", "technical query names do not leak into source labels");

assert.equal(typeof context.semanticMemberLabel, "function", "semantic members need business-facing labels");
assert.equal(context.semanticMemberLabel("sales.net_revenue"), "销售额（元）");
assert.equal(context.semanticMemberLabel("sales.product_category"), "商品品类");
assert.equal(context.semanticMemberLabel("object_id"), "业务对象 ID");
assert.equal(context.datasetTitle({ title: "breakdown", dimension: "sales.region" }), "按销售区域拆分");
assert.equal(
  context.datasetTitle({ title: "breakdown", data: [{ "sales.region": "华南", "sales.net_revenue": "151528.00" }] }),
  "按销售区域拆分",
  "one-row table results still receive a business title",
);
assert.equal(context.datasetTitle({ title: "metric_lookup", data: [] }), "指标查询结果");
assert.equal(context.datasetTitle({ title: "业务对象", data: [{ name: "华南" }] }), "业务对象 · 华南");
assert.equal(context.formatDataValue("sales.average_order_value", "611.0000000000000000"), "611.00");
assert.equal(context.formatDataValue("object_type", "region"), "销售区域");
assert.equal(context.formatDataValue("sales.order_date.month", "2026-07-01T00:00:00.000"), "2026-07");
assert.equal(context.formatDataValue("sales.order_date", "2026-07-01T00:00:00.000"), "2026-07-01");

const oneRowCard = {
  metrics: [{ label: "sales.net_revenue", value: "151528.00", source_ref: "cube-key" }],
  tables: [
    {
      title: "breakdown",
      data: [{ "sales.region": "华南", "sales.net_revenue": "151528.00" }],
      source_refs: ["cube-query"], row_source_refs: ["cube-row"],
    },
    {
      title: "Cube 维度绑定",
      data: [{ object_id: "region:cn-south", object_type: "region", cube_member_id: "sales.region", cube_filter_value: "华南" }],
      source_refs: ["ontology-binding"], row_source_refs: ["ontology-binding"],
    },
  ],
};
assert.equal(context.dataSummary(oneRowCard), "华南销售额为 151,528.00 元。");
assert.equal(context.dataSummary({
  metrics: [],
  tables: [{
    data: [
      { "sales.region": "华东", "sales.net_revenue": "146744.00" },
      { "sales.region": "华南", "sales.net_revenue": "151528.00" },
    ],
  }],
}), "");
assert.equal(
  context.semanticBindingSummary(oneRowCard),
  "业务语义：华南对象（region:cn-south）映射到 Cube 维度“销售区域”，筛选值为“华南”。",
);

const metricPresentation = context.metricDisplay(oneRowCard.metrics[0]);
assert.equal(metricPresentation.label, "销售额（元）");
assert.equal(metricPresentation.value, "151,528.00");

const whySpec = {
  title: "breakdown",
  dimension: "sales.product_category",
  measure: "sales.net_revenue",
  data: [
    { "sales.product_category": "家居", "sales.net_revenue": "73512.00" },
    { "sales.product_category": "服饰", "sales.net_revenue": "78016.00" },
  ],
};
assert.equal(typeof context.breakdownEquation, "function", "why questions need a deterministic composition explanation");
assert.equal(
  context.breakdownEquation("华南为什么是这个数字？", whySpec),
  "构成：家居 73,512.00 + 服饰 78,016.00 = 151,528.00。",
);
assert.match(
  context.answerContextText({ date_range: ["2026-07-01", "2026-07-31"], metric_concept: "销售额" }),
  /2026-07-01 至 2026-07-31/,
);
assert.equal(
  context.answerContextText({ date_range: ["2026-07-01", "2026-07-31"], metric_concept: "sales.net_revenue" }),
  "时间范围：2026-07-01 至 2026-07-31 · 指标：销售额（元）",
);

const threadStorageValues = new Map();
const threadStorage = {
  getItem: (key) => threadStorageValues.get(key) || null,
  setItem: (key, value) => threadStorageValues.set(key, value),
};
assert.equal(typeof context.resolveThreadId, "function", "conversation identity must survive a same-tab refresh");
assert.equal(context.resolveThreadId(threadStorage), "web-thread-id");
assert.equal(context.resolveThreadId(threadStorage), "web-thread-id", "a page refresh reuses the current tab's conversation context");
assert.deepEqual([...threadStorageValues], [["cube-data-agent.thread-id", "web-thread-id"]]);

const orderedList = context.renderMarkdown("1. 识别问题\n2. 查询证据\n3. 形成结论");
assert.equal(orderedList.children.length, 1);
assert.equal(orderedList.children[0].tagName, "OL", "ordered Markdown stays an ordered list");
assert.deepEqual(
  orderedList.children[0].children.map((item) => item.innerHTML),
  ["识别问题", "查询证据", "形成结论"],
);

await new Promise((resolve) => setTimeout(resolve, 0));
assert.equal(root("#development-identity-field").hidden, false, "local identity selector is shown only when the backend enables it");
await context.loadOntologyTopology();
assert.equal(requests.at(-1).options.headers["X-Subject"], "local-ontology-editor");
assert.equal(requests.at(-1).options.headers["X-Tenant"], "tenant-a");
assert.equal(requests.at(-1).options.headers["X-Scopes"], "ontology:read,ontology:edit");
const staleIdentityDetail = new FakeElement("p");
staleIdentityDetail.textContent = "旧身份表单";
root("#semantic-detail").replaceChildren(staleIdentityDetail);
root("#development-identity").value = "reviewer";
const requestsBeforeIdentityChange = requests.length;
await root("#development-identity").listeners.change();
assert.ok(requests.length > requestsBeforeIdentityChange, "identity switch refreshes the governed topology automatically");
assert.equal(requests.at(-1).options.headers["X-Subject"], "local-ontology-reviewer");
assert.equal(requests.at(-1).options.headers["X-Scopes"], "ontology:read,ontology:approve");
root("#development-identity").value = "editor";
root("#development-identity").listeners.change();
assert.equal(context.renderSemanticSource(source).querySelector("[data-action='correct']").textContent, "提出修正 / Propose");

const answerCard = context.buildCard({
  text: "",
  metrics: [],
  visualizations: [],
  tables: [],
  trace: [],
  evidence: [source],
  claims: [{
    id: "governed-dimension-association",
    type: "association",
    display_text: "关联：Cube 数字与已发布业务对象在区域维度上重合；该关联不证明因果。",
    source_refs: [source.id],
  }],
});
const claimSourceButton = answerCard.querySelector(".claim-sources").querySelector("button");
root("#source-drawer").classList.remove("open");
root("#drawer-backdrop").hidden = true;
await claimSourceButton.listeners.click();
const openedSource = root("#semantic-source-content").children[0];
assert.equal(root("#source-drawer").classList.contains("open"), true, "claim source opens the drawer");
assert.equal(root("#source-drawer").getAttribute("aria-hidden"), "false");
assert.equal(root("#drawer-backdrop").hidden, false);
assert.equal(openedSource.querySelector("[data-field='object_id']").textContent, "region:cn-south");
assert.equal(openedSource.querySelector("[data-field='name']").textContent, "华南");
assert.equal(openedSource.querySelector("[data-field='valid_from']").textContent, "2020-01-01");
assert.equal(openedSource.querySelector("[data-field='unsupported_field']"), null);

const drawerOpener = new FakeElement("button");
drawerOpener.focus();
await context.openSource("plain-source");
assert.equal(focusedElement, root("#close-drawer"), "drawer moves focus to its close control");
context.document.listeners.keydown({ key: "Escape" });
assert.equal(root("#source-drawer").classList.contains("open"), false, "Escape closes the source drawer");
assert.equal(focusedElement, drawerOpener, "closing the drawer restores the prior focus");

const originalAddMessage = context.addMessage;
const originalBuildCard = context.buildCard;
const originalFailureFetch = context.fetch;
const failureMessages = [];
const failureCards = [];
context.addMessage = (text, kind) => { failureMessages.push({ text, kind }); return new FakeElement("div"); };
context.buildCard = (card) => { failureCards.push(structuredClone(card)); return new FakeElement("article"); };
const failedEvent = new TextEncoder().encode('event: failed\ndata: {"code":"INVALID_REQUEST","message":"请求无法处理"}\n\n');
let failedEventSent = false;
context.fetch = async () => ({
  ok: true,
  body: { getReader: () => ({ read: async () => {
    if (failedEventSent) return { done: true };
    failedEventSent = true;
    return { done: false, value: failedEvent };
  } }) },
});
const composerButton = new FakeElement("button");
root("#composer").appendChild(composerButton);
root("#question").value = "触发失败";
await root("#composer").listeners.submit({ preventDefault() {} });
assert.deepEqual(failureMessages, [{ text: "触发失败", kind: "user" }], "a failed turn does not append a second assistant bubble");
assert.equal(failureCards.at(-1).text, "请求无法处理", "the error stays inside the original assistant result card");
context.addMessage = originalAddMessage;
context.buildCard = originalBuildCard;
context.fetch = originalFailureFetch;

const semanticFixtures = [
  ["link", { link_id: "link-1", link_type: "campaign_active_in_region", source_object_id: "campaign:a", target_object_id: "region:cn-south", valid_from: "2026-01-01", valid_to: "2026-12-31" }, ["link_id", "link_type", "source_object_id", "target_object_id", "valid_from", "valid_to"]],
  ["event", { event_id: "event-1", event_type: "campaign_ended_early", campaign_id: "campaign:a", occurred_at: "2026-03-01", planned_end_on: "2026-03-31", actual_end_on: "2026-03-01", valid_from: "2026-03-01", valid_to: "2026-12-31" }, ["event_id", "event_type", "campaign_id", "occurred_at", "planned_end_on", "actual_end_on", "valid_from", "valid_to"]],
  ["binding", { binding_id: "binding-1", object_id: "region:cn-south", object_type: "region", cube_member_id: "sales.region", cube_filter_value: "cn-south", valid_from: "2026-01-01", valid_to: "2026-12-31" }, ["binding_id", "object_id", "object_type", "cube_member_id", "cube_filter_value", "valid_from", "valid_to"]],
  ["metric_reference", { metric_id: "sales.net_revenue", cube_member_id: "sales.net_revenue", display_name: "净销售额", owner: "财务", certification_status: "certified", valid_from: "2026-01-01", valid_to: "2026-12-31", metric_name: "invented" }, ["metric_id", "cube_member_id", "display_name", "owner", "certification_status", "valid_from", "valid_to"]],
];

semanticFixtures.forEach(([kind, payload, fields]) => {
  const typedView = context.renderSemanticSource({ kind: `ontology_${kind}`, target_id: `${kind}-1`, rows: [payload] });
  fields.forEach((field) => assert.equal(typedView.querySelector(`[data-field='${field}']`).textContent, payload[field], `${kind} renders ${field}`));
});
assert.equal(context.renderSemanticSource({ kind: "ontology_metric_reference", rows: [semanticFixtures[3][1]] }).querySelector("[data-field='metric_name']"), null, "metric fields must match the contract exactly");

context.setCubeDataAgentBearerToken("editor-token");
const editableView = context.renderSemanticSource(source);
assert.equal(editableView.querySelector("[data-action='correct']").textContent, "提出修正 / Propose");
root("#source-drawer").classList.add("open");
context.showWorkspace("conversation");
await editableView.querySelector("[data-action='correct']").listeners.click();
assert.equal(root("#source-drawer").classList.contains("open"), false, "drawer correction closes the evidence drawer");
assert.equal(root("#semantic-workspace").hidden, false, "drawer correction opens the semantic workspace");

function regionChangeForm() {
  const form = new FakeElement("form");
  form.dataset.kind = "object";
  form.dataset.targetId = "region:cn-south";
  form.dataset.baseVersion = "1";
  [
    ["object_id", "region:cn-south", true],
    ["object_type", "region", true],
    ["name", "华南", false],
    ["valid_from", "2020-01-01", false],
    ["valid_to", "", false],
    ["reason", "名称与业务口径一致", false],
  ].forEach(([field, value, readOnly]) => {
    const input = new FakeElement("input");
    input.setAttribute("data-field", field);
    input.value = value;
    input.readOnly = readOnly;
    form.appendChild(input);
  });
  const status = new FakeElement("p");
  status.setAttribute("role", "status");
  form.appendChild(status);
  return form;
}

const form = regionChangeForm();
assert.equal(form.querySelector("[data-field='unsupported_field']"), null, "unsupported fields are never editable");
await context.submitChangeDraft(form);
assert.equal(requests.at(-1).url, "/ontology/change-requests");
assert.equal(requests.at(-1).options.headers.Authorization, "Bearer editor-token");
assert.deepEqual(JSON.parse(requests.at(-1).options.body), {
  target_kind: "object",
  target_id: "region:cn-south",
  base_version: 1,
  proposed_payload: {
    object_id: "region:cn-south", object_type: "region", name: "华南",
    valid_from: "2020-01-01", valid_to: null,
  },
  reason: "名称与业务口径一致",
});

staleResponse = true;
await context.submitChangeDraft(form);
assert.match(form.querySelector("[role='status']").textContent, /重新基于最新版本/);
staleResponse = false;

function buttonsIn(rootElement) {
  const descendants = rootElement.children.flatMap((child) => [child, ...buttonsIn(child)]);
  return descendants.filter((child) => child.tagName === "BUTTON");
}

const lifecycleForm = context.openCorrectionForm({ ...source, version: 3, source_question: "华南区域销售额是多少？" });
lifecycleForm.querySelector("[data-field='reason']").value = "修正名称";
await lifecycleForm.listeners.submit({ preventDefault() {} });
const submitButton = buttonsIn(lifecycleForm).find((button) => button.textContent === "提交审核");
await submitButton.listeners.click();
assert.equal(requests.at(-1).url, "/ontology/change-requests/change-1/submit");
assert.deepEqual(JSON.parse(requests.at(-1).options.body), { expected_version: 2 });

const approveButton = buttonsIn(lifecycleForm).find((button) => button.textContent === "批准");
await approveButton.listeners.click();
assert.equal(requests.at(-2).url, "/ontology/change-requests/change-1/approve");
assert.deepEqual(JSON.parse(requests.at(-2).options.body), { expected_request_version: 3, expected_target_version: 3 });
const rerun = buttonsIn(root("#semantic-detail")).find((button) => button.textContent === "重新执行原问题");
context.showWorkspace("semantic");
await rerun.listeners.click();
assert.equal(root("#question").value, "华南区域销售额是多少？", "rerun only copies the original question to the existing composer");
assert.equal(root("#conversation-view").hidden, false, "rerun returns to the existing chat view before focusing the composer");

const rejectForm = context.openCorrectionForm({ ...source, version: 3 });
rejectForm.querySelector("[data-field='reason']").value = "修正名称";
await rejectForm.listeners.submit({ preventDefault() {} });
const rejectSubmitButton = buttonsIn(rejectForm).find((button) => button.textContent === "提交审核");
await rejectSubmitButton.listeners.click();
const rejectButton = buttonsIn(rejectForm).find((button) => button.textContent === "拒绝");
const requestCountBeforeReject = requests.length;
await rejectButton.listeners.click();
assert.equal(requests.length, requestCountBeforeReject, "rejecting without a review reason must not dispatch a command");
rejectForm.querySelector("[data-field='review_reason']").value = "业务依据不足";
await rejectButton.listeners.click();
assert.equal(requests.at(-2).url, "/ontology/change-requests/change-1/reject");
assert.deepEqual(JSON.parse(requests.at(-2).options.body), { expected_version: 3, review_reason: "业务依据不足" });
assert.match(requests.at(-1).url, /^\/ontology\/sources\/object\//, "rejection refreshes the unchanged published source and context");
assert.equal(requests.filter((request) => request.url.startsWith("/ontology/change-requests")).every((request) => request.options.method === "POST"), true, "governance uses explicit POST commands only");

const originalFetch = context.fetch;
const resolveCatalog = [];
context.fetch = (url, options) => {
  if (!url.startsWith("/ontology/catalog")) return originalFetch(url, options);
  return new Promise((resolve) => { resolveCatalog.push(resolve); });
};
const catalogLoading = context.loadOntologyTopology();
assert.equal(root("#refresh-ontology-topology").disabled, true, "topology refresh disables while its requests are loading");
resolveCatalog.forEach((resolve) => resolve({ ok: true, json: async () => [] }));
await catalogLoading;
assert.equal(root("#refresh-ontology-topology").disabled, false, "topology refresh re-enables after loading");
context.fetch = originalFetch;

assert.equal(context.sourceTargetKind({ kind: "dimension_binding" }), "binding", "presentation binding kind maps to the API target kind");
assert.equal(context.semanticVersion({ kind: "ontology_object", rows: [source.rows[0]] }), null, "missing published versions are never invented");

const hydratedBinding = await context.hydrateSemanticSource({
  id: "run-8:ontology:binding:binding%3Acn-south",
  kind: "dimension_binding",
  canonical_id: "ontology:binding:binding%3Acn-south",
  rows: [{ ...semanticFixtures[2][1], binding_id: "binding:cn-south" }],
  source_question: "华南绑定使用哪个 Cube 维度？",
});
assert.equal(requests.at(-1).url, "/ontology/sources/binding/binding%3Acn-south");
assert.equal(hydratedBinding.version, 7, "hydration uses the current published version returned by the API");
assert.equal(hydratedBinding.source_evidence_id, "run-8:ontology:binding:binding%3Acn-south");
assert.equal(hydratedBinding.source_question, "华南绑定使用哪个 Cube 维度？");
const hydratedView = context.renderSemanticSource(hydratedBinding);
assert.match(hydratedView.textContent, /已发布版本 7/);
assert.match(hydratedView.textContent, /证据标识/);

const immutabilityCases = [
  ["link", semanticFixtures[0][1], ["link_id"], ["link_type", "source_object_id", "target_object_id"]],
  ["event", semanticFixtures[1][1], ["event_id", "event_type"], ["campaign_id"]],
  ["binding", semanticFixtures[2][1], ["binding_id"], ["object_id", "object_type"]],
];
immutabilityCases.forEach(([kind, payload, immutableFields, editableFields]) => {
  const typedForm = context.openCorrectionForm({ kind, target_id: payload[`${kind}_id`] || payload.event_id, version: 4, payload });
  immutableFields.forEach((field) => assert.equal(typedForm.querySelector(`[data-field='${field}']`).readOnly, true, `${kind}.${field} stays immutable`));
  editableFields.forEach((field) => assert.equal(typedForm.querySelector(`[data-field='${field}']`).readOnly, false, `${kind}.${field} remains editable`));
});

const nullValiditySources = [
  { kind: "object", target_id: "region:cn-south", version: 4, payload: source.rows[0] },
  ...semanticFixtures.map(([kind, payload], index) => ({
    kind,
    target_id: payload.object_id || payload.link_id || payload.event_id || payload.binding_id || payload.metric_id,
    version: 5 + index,
    payload: { ...payload, valid_to: null },
  })),
];
for (const current of nullValiditySources) {
  const typedForm = context.openCorrectionForm(current);
  typedForm.querySelector("[data-field='reason']").value = "验证开放结束日期";
  const change = await context.submitChangeDraft(typedForm);
  assert.equal(change.status, "draft");
  const submittedBody = JSON.parse(requests.at(-1).options.body);
  assert.equal(submittedBody.target_kind, current.kind);
  assert.equal(submittedBody.base_version, current.version);
  assert.equal(submittedBody.proposed_payload.valid_to, null, `${current.kind} sends blank optional valid_to as null`);
}

const missingRequiredDate = context.openCorrectionForm({ kind: "object", target_id: source.target_id, version: 4, payload: source.rows[0] });
missingRequiredDate.querySelector("[data-field='reason']").value = "验证必填日期";
missingRequiredDate.querySelector("[data-field='valid_from']").value = "";
const requestsBeforeMissingDate = requests.length;
assert.equal(await context.submitChangeDraft(missingRequiredDate), null);
assert.equal(requests.length, requestsBeforeMissingDate, "blank required dates never reach the API");
assert.match(missingRequiredDate.querySelector("[role='status']").textContent, /生效日期/);

context.setCubeDataAgentBearerToken("reviewer-token");
const loadedReviewForm = await context.loadOntologyChange("change-1");
assert.equal(requests.at(-2).url, "/ontology/change-requests/change-1", "reviewer loads the pending request by public change ID");
assert.equal(requests.at(-2).options.headers.Authorization, "Bearer reviewer-token");
assert.match(loadedReviewForm.textContent, /change-1/);
assert.match(loadedReviewForm.textContent, /影响字段/);
assert.ok(buttonsIn(loadedReviewForm).some((button) => button.textContent === "批准"));
assert.ok(buttonsIn(loadedReviewForm).some((button) => button.textContent === "拒绝"));

root("#question").value = "";
const oldEvidence = { ...source, id: "old-card-source", canonical_id: "ontology:object:region%3Acn-south" };
context.buildCard({
  originating_question: "旧卡片原问题",
  text: "",
  metrics: [], visualizations: [], tables: [], trace: [], claims: [], evidence: [oldEvidence],
});
context.buildCard({
  originating_question: "新卡片原问题",
  text: "",
  metrics: [], visualizations: [], tables: [], trace: [], claims: [],
  evidence: [{ ...oldEvidence, id: "new-card-source" }],
});
await context.openSource("old-card-source");
const oldSourceView = root("#semantic-source-content").children[0];
await oldSourceView.querySelector("[data-action='correct']").listeners.click();
const oldCardForm = root("#semantic-detail").children[0];
oldCardForm.querySelector("[data-field='reason']").value = "修正旧卡片来源";
await oldCardForm.listeners.submit({ preventDefault() {} });
await buttonsIn(oldCardForm).find((button) => button.textContent === "提交审核").listeners.click();
context.setCubeDataAgentBearerToken("reviewer-token");
const oldCardReview = await context.loadOntologyChange("change-1");
await buttonsIn(oldCardReview).find((button) => button.textContent === "批准").listeners.click();
const oldCardRerun = buttonsIn(root("#semantic-detail")).find((button) => button.textContent === "重新执行原问题");
await oldCardRerun.listeners.click();
assert.equal(root("#question").value, "旧卡片原问题", "rerun is bound to the originating AnswerCard instead of the newest turn");

async function runRealGovernanceVertical() {
  const baseUrl = process.env.ONTOLOGY_GOVERNANCE_BASE_URL;
  if (!baseUrl) return;
  const objectId = process.env.ONTOLOGY_GOVERNANCE_OBJECT_ID;
  const authorToken = process.env.ONTOLOGY_GOVERNANCE_AUTHOR_TOKEN;
  const reviewerToken = process.env.ONTOLOGY_GOVERNANCE_REVIEWER_TOKEN;
  const afterName = process.env.ONTOLOGY_GOVERNANCE_AFTER_NAME;
  assert.ok(objectId && authorToken && reviewerToken && afterName);

  const networkRequests = [];
  context.fetch = async (url, options = {}) => {
    networkRequests.push({ url, options });
    return networkFetch(`${baseUrl}${url}`, options);
  };
  context.setCubeDataAgentBearerToken(authorToken);
  const encodedObjectId = encodeURIComponent(objectId);
  const evidence = {
    id: `run-old:ontology:object:${encodedObjectId}`,
    canonical_id: `ontology:object:${encodedObjectId}`,
    kind: "ontology_object",
    target_id: objectId,
    rows: [{
      object_type: "region", object_id: objectId, name: "垂直测试区域",
      valid_from: "2020-01-01", valid_to: null,
    }],
  };
  context.buildCard({
    originating_question: "旧卡片的真实原问题",
    text: "", metrics: [], visualizations: [], tables: [], trace: [], claims: [], evidence: [evidence],
  });
  context.buildCard({
    originating_question: "更新的一轮问题",
    text: "", metrics: [], visualizations: [], tables: [], trace: [], claims: [],
    evidence: [{ ...evidence, id: `run-new:ontology:object:${encodedObjectId}` }],
  });

  await context.openSource(evidence.id);
  const hydratedView = root("#semantic-source-content").children[0];
  assert.match(hydratedView.textContent, /已发布版本 4/);
  await hydratedView.querySelector("[data-action='correct']").listeners.click();
  const form = root("#semantic-detail").children[0];
  form.querySelector("[data-field='name']").value = afterName;
  form.querySelector("[data-field='reason']").value = "真实跨层修正";
  const created = await context.submitChangeDraft(form);
  assert.equal(created.status, "draft");
  context.renderChangeRequestControls(form, created, form.source);
  const createRequest = networkRequests.find((request) => request.url === "/ontology/change-requests" && request.options.method === "POST");
  assert.equal(JSON.parse(createRequest.options.body).proposed_payload.valid_to, null, "real JS sends null through strict API validation");
  await buttonsIn(form).find((button) => button.textContent === "提交审核").listeners.click();

  context.setCubeDataAgentBearerToken(reviewerToken);
  const reviewerForm = await context.loadOntologyChange(created.change_id);
  const reviewerGet = networkRequests.find((request) => request.url === `/ontology/change-requests/${created.change_id}`);
  assert.equal(reviewerGet.options.headers.Authorization, `Bearer ${reviewerToken}`);
  assert.match(reviewerForm.textContent, /影响字段/);
  await buttonsIn(reviewerForm).find((button) => button.textContent === "批准").listeners.click();
  const publishedView = root("#semantic-detail").children[0];
  assert.match(publishedView.textContent, /已发布版本 5/);
  assert.match(publishedView.textContent, /相关 Cube 绑定 1/);
  const rerun = buttonsIn(root("#semantic-detail")).find((button) => button.textContent === "重新执行原问题");
  await rerun.listeners.click();
  assert.equal(root("#question").value, "旧卡片的真实原问题");

  context.setCubeDataAgentBearerToken(authorToken);
  const refreshed = await context.hydrateSemanticSource({ ...evidence, source_question: "拒绝分支问题" });
  const rejectDraftForm = context.openCorrectionForm(refreshed);
  rejectDraftForm.querySelector("[data-field='name']").value = `${afterName}-不发布`;
  rejectDraftForm.querySelector("[data-field='reason']").value = "真实拒绝分支";
  const rejectDraft = await context.submitChangeDraft(rejectDraftForm);
  context.renderChangeRequestControls(rejectDraftForm, rejectDraft, rejectDraftForm.source);
  await buttonsIn(rejectDraftForm).find((button) => button.textContent === "提交审核").listeners.click();
  context.setCubeDataAgentBearerToken(reviewerToken);
  const rejectReviewForm = await context.loadOntologyChange(rejectDraft.change_id);
  rejectReviewForm.querySelector("[data-field='review_reason']").value = "依据不足";
  await buttonsIn(rejectReviewForm).find((button) => button.textContent === "拒绝").listeners.click();
  const afterRejectView = root("#semantic-detail").children[0];
  assert.match(afterRejectView.textContent, /已发布版本 5/);
  assert.equal(afterRejectView.querySelector("[data-field='name']").textContent, afterName);
  console.log("real ontology governance cross-layer test passed");
}

await runRealGovernanceVertical();

console.log("static ontology governance tests passed");
