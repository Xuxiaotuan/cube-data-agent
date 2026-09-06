import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

class FakeClassList {
  add() {}
  remove() {}
  toggle() {}
}

class FakeElement {
  constructor(tagName = "div") {
    this.tagName = tagName.toUpperCase();
    this.children = [];
    this.classList = new FakeClassList();
    this.listeners = {};
    this.textContent = "";
    this.value = "";
    this.disabled = false;
    this.hidden = false;
    this.style = {};
    this.attributes = {};
  }

  appendChild(child) {
    this.children.push(child);
    child.parent = this;
    return child;
  }

  addEventListener(name, listener) {
    this.listeners[name] = listener;
  }

  querySelector(selector) {
    if (!this.queries) this.queries = new Map();
    if (!this.queries.has(selector)) this.queries.set(selector, new FakeElement());
    return this.queries.get(selector);
  }

  setAttribute(name, value) { this.attributes[name] = String(value); }
  replaceWith(replacement) { this.replacement = replacement; }
  scrollIntoView() {}
  focus() {}
}

const roots = new Map();
const elementFor = (selector) => {
  if (!roots.has(selector)) roots.set(selector, new FakeElement());
  return roots.get(selector);
};
const actionRequests = [];
const chatRequests = [];
const forbiddenStorage = new Proxy({}, {
  get() { throw new Error("Bearer integration must not access browser storage"); },
});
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
    querySelector: elementFor,
    createElement: (tagName) => new FakeElement(tagName),
    createElementNS: (_namespace, tagName) => new FakeElement(tagName),
  },
  fetch: async (url, options) => {
    if (url === "/config") return { json: async () => ({}) };
    const request = { url, options };
    const isAction = url.startsWith("/actions/");
    (isAction ? actionRequests : chatRequests).push(request);
    if (options?.headers?.Authorization !== "Bearer integration-token") {
      return { ok: false, status: 401, json: async () => ({ detail: "unauthorized" }) };
    }
    if (!isAction) {
      return {
        ok: true,
        body: { getReader: () => ({ read: async () => ({ done: true }) }) },
      };
    }
    const command = url.endsWith("/cancel") ? "cancel" : "confirm";
    return {
      ok: true,
      json: async () => command === "confirm"
        ? { outcome: "succeeded", action: { status: "succeeded", version: 4 } }
        : { status: "cancelled", version: 2 },
    };
  },
};
context.globalThis = context;
vm.createContext(context);
vm.runInContext(fs.readFileSync(new URL("../app/static/charts.js", import.meta.url), "utf8"), context);
vm.runInContext(fs.readFileSync(new URL("../app/static/app.js", import.meta.url), "utf8"), context);

const equalParts = {
  type: "bar", dimension: "category", measure: "amount", allowed_types: ["bar", "pie"],
  data: ["a", "b", "c", "d"].map((category) => ({ category, amount: 10 })),
  source_refs: ["query"], row_source_refs: ["a", "b", "c", "d"],
};
const pie = context.renderPieChart(equalParts);
const sectors = pie.children[0].children;
assert.equal(sectors.length, 4);
const firstArc = Number(sectors[0].attributes["stroke-dasharray"].split(" ")[0]);
assert.ok(Math.abs(firstArc - Math.PI * 70 / 2) < 1e-8, "equal quarter must span a quarter of the actual circumference");
assert.ok(Math.abs(Number(sectors[3].attributes["stroke-dashoffset"]) + Math.PI * 105) < 1e-8);
assert.deepEqual(Array.from(context.supportedChartTypes({ ...equalParts, allowed_types: ["bar"] }), (t) => t.value), ["bar"]);
const summary = new FakeElement();
context.appendDataConclusion(summary, { text: "", visualizations: [{ ...equalParts, measure: "margin" }] });
assert.equal(summary.children.length, 0, "frontend must not invent a total for ratios or an unverified conclusion");
const signedChart = context.renderChart({ ...equalParts, allowed_types: ["bar"],
  data: [{ category: "loss", amount: -10 }, { category: "gain", amount: 10 }] }, "bar");
const signedBars = signedChart.children[0].children.filter((node) => node.tagName === "RECT");
assert.ok(signedBars.every((node) => Number(node.attributes.height) > 0), "losses must have positive SVG bar heights below zero");
assert.notEqual(signedBars[0].attributes.y, signedBars[1].attributes.y);
assert.deepEqual([...sessionValues], [["cube-data-agent.thread-id", "web-thread-id"]], "only the non-secret conversation id is kept for same-tab refreshes");

const proposal = {
  action_id: "action/1",
  action_type: "campaign_review",
  status: "awaiting_confirmation",
  campaign_id: "summer-sale",
  recommendation_claim_id: "recommendation-1",
  reason: "复核活动提前结束",
  version: 1,
};

const structuredClaims = context.renderClaims([{
  id: "association-1",
  type: "association",
  display_text: "关联：已验证结构化关系；该关联不证明因果。",
  text: "活动导致销售下降。",
  source_refs: [],
}]);
assert.equal(
  structuredClaims.children[0].children[1].textContent,
  "关联：已验证结构化关系；该关联不证明因果。",
  "claim cards must render server-generated display_text",
);

function buttonsIn(root) {
  const descendants = root.children.flatMap((child) => [child, ...buttonsIn(child)]);
  return descendants.filter((child) => child.tagName === "BUTTON");
}

const confirmation = context.renderActionProposal(proposal);
assert.equal(actionRequests.length, 0, "rendering must never dispatch an action");
const [confirmButton] = buttonsIn(confirmation);
assert.equal(confirmButton.textContent, "确认执行");
await confirmButton.listeners.click();
assert.equal(actionRequests.length, 0, "confirmation without a token must not send a request");
assert.equal(
  confirmation.children[0].children[0].children[1].textContent,
  "请先登录后再确认或取消此动作。",
);

const unauthenticatedCancellation = context.renderActionProposal(proposal);
const unauthenticatedCancel = buttonsIn(unauthenticatedCancellation)
  .find((button) => button.textContent === "取消");
await unauthenticatedCancel.listeners.click();
assert.equal(actionRequests.length, 0, "cancellation without a token must not send a request");

assert.equal(typeof context.setCubeDataAgentBearerToken, "function");
assert.equal(typeof context.openSemanticSource, "function", "ontology evidence must expose a structured source opener");
context.setCubeDataAgentBearerToken("integration-token");

const authenticatedConfirmation = context.renderActionProposal(proposal);
const authenticatedConfirm = buttonsIn(authenticatedConfirmation)[0];
await authenticatedConfirm.listeners.click();
assert.equal(actionRequests[0].url, "/actions/action%2F1/confirm");
assert.deepEqual(JSON.parse(actionRequests[0].options.body), { expected_version: 1 });
assert.equal(actionRequests[0].options.headers.Authorization, "Bearer integration-token");

const cancellation = context.renderActionProposal(proposal);
const cancelButton = buttonsIn(cancellation).find((button) => button.textContent === "取消");
await cancelButton.listeners.click();
assert.equal(actionRequests[1].url, "/actions/action%2F1/cancel");
assert.deepEqual(JSON.parse(actionRequests[1].options.body), { expected_version: 1 });
assert.equal(actionRequests[1].options.headers.Authorization, "Bearer integration-token");

elementFor("#question").value = "查询区域销售额";
await elementFor("#composer").listeners.submit({ preventDefault() {} });
assert.equal(chatRequests.length, 1);
assert.equal(chatRequests[0].url, "/threads/web-thread-id/messages");
assert.equal(chatRequests[0].options.headers.Authorization, "Bearer integration-token");
