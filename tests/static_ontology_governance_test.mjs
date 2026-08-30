import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const networkFetch = globalThis.fetch;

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
  focus() {}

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
const forbiddenStorage = new Proxy({}, { get() { throw new Error("governance must not access browser storage"); } });
const context = {
  console,
  TextDecoder,
  crypto: { randomUUID: () => "thread-id" },
  localStorage: forbiddenStorage,
  sessionStorage: forbiddenStorage,
  document: {
    querySelector: root,
    createElement: (tagName) => new FakeElement(tagName),
    createElementNS: (_namespace, tagName) => new FakeElement(tagName),
  },
  fetch: async (url, options) => {
    if (url === "/config") return { json: async () => ({ development_identity_enabled: true }) };
    requests.push({ url, options });
    if (staleResponse) return { ok: false, status: 409, json: async () => ({ detail: "stale" }) };
    if (url === "/ontology/catalog?kind=object") return { ok: true, json: async () => ([]) };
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

await new Promise((resolve) => setTimeout(resolve, 0));
assert.equal(root("#development-identity-field").hidden, false, "local identity selector is shown only when the backend enables it");
await context.loadOntologyCatalog("object");
assert.equal(requests.at(-1).options.headers["X-Subject"], "local-ontology-editor");
assert.equal(requests.at(-1).options.headers["X-Tenant"], "tenant-a");
assert.equal(requests.at(-1).options.headers["X-Scopes"], "ontology:read,ontology:edit");
const staleIdentityDetail = new FakeElement("p");
staleIdentityDetail.textContent = "旧身份表单";
root("#semantic-detail").replaceChildren(staleIdentityDetail);
root("#development-identity").value = "reviewer";
root("#development-identity").listeners.change();
assert.equal(root("#semantic-detail").textContent, "身份已切换，请重新加载业务语义或待审请求。");
await context.loadOntologyCatalog("object");
assert.equal(requests.at(-1).options.headers["X-Subject"], "local-ontology-reviewer");
assert.equal(requests.at(-1).options.headers["X-Scopes"], "ontology:read,ontology:approve");
root("#development-identity").value = "editor";
root("#development-identity").listeners.change();
assert.equal(context.renderSemanticSource(source).querySelector("[data-action='correct']").textContent, "提出修正");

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
assert.equal(editableView.querySelector("[data-action='correct']").textContent, "提出修正");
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
let resolveCatalog;
context.fetch = (url, options) => {
  if (!url.startsWith("/ontology/catalog")) return originalFetch(url, options);
  return new Promise((resolve) => { resolveCatalog = resolve; });
};
const catalogLoading = context.loadOntologyCatalog("object");
assert.equal(root("#load-ontology-catalog").disabled, true, "catalog control disables while its request is loading");
resolveCatalog({ ok: true, json: async () => [] });
await catalogLoading;
assert.equal(root("#load-ontology-catalog").disabled, false, "catalog control re-enables after loading");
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
