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
const ontologyKind = document.querySelector("#ontology-kind");
const loadOntologyCatalogButton = document.querySelector("#load-ontology-catalog");
const ontologySourceList = document.querySelector("#ontology-source-list");
const semanticDetail = document.querySelector("#semantic-detail");
const ontologyRequestStatus = document.querySelector("#ontology-request-status");
const ontologyReviewChangeId = document.querySelector("#ontology-review-change-id");
const loadOntologyChangeButton = document.querySelector("#load-ontology-change");
const developmentIdentityField = document.querySelector("#development-identity-field");
const developmentIdentity = document.querySelector("#development-identity");
const questionCounter = document.querySelector("#question-counter");
let maxQuestionLength = 2000;
const closeDrawer = () => { drawer.classList.remove("open"); drawer.setAttribute("aria-hidden", "true"); backdrop.hidden = true; };
document.querySelector("#close-drawer").addEventListener("click", closeDrawer);
backdrop.addEventListener("click", closeDrawer);

let threadId = `web-${crypto.randomUUID()}`;
let sourceIndex = {};
let pendingCard = { text: "", metrics: [], visualizations: [], evidence: [], claims: [] };
let liveResult = null;
let bearerToken = "";
let developmentIdentityEnabled = false;
const changeOriginQuestions = new Map();

const semanticLabels = {
  object_id: "业务对象 ID",
  object_type: "对象类型",
  name: "名称",
  link_type: "关系类型",
  source_object_id: "来源对象",
  target_object_id: "目标对象",
  occurred_at: "发生时间",
  planned_end_on: "计划结束",
  actual_end_on: "实际结束",
  cube_member_id: "Cube 成员",
  cube_filter_value: "Cube 筛选值",
  valid_from: "生效日期",
  valid_to: "失效日期",
  event_id: "事件 ID",
  event_type: "事件类型",
  campaign_id: "活动 ID",
  link_id: "关系 ID",
  binding_id: "绑定 ID",
  metric_id: "指标 ID",
  display_name: "显示名称",
  owner: "负责人",
  certification_status: "认证状态",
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
  loadOntologyCatalogButton.disabled = false;
  loadOntologyChangeButton.disabled = false;
});

developmentIdentity.addEventListener("change", () => {
  ontologySourceList.replaceChildren();
  const prompt = document.createElement("p");
  prompt.textContent = "身份已切换，请重新加载业务语义或待审请求。";
  semanticDetail.replaceChildren(prompt);
  showRequestStatus(developmentIdentity.value === "reviewer" ? "已切换为本地审核者。" : "已切换为本地编辑者。");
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
  semanticSourceContent.replaceChildren();
  sourceContent.hidden = false;
  sourceContent.textContent = JSON.stringify(source, null, 2);
  drawer.classList.add("open"); drawer.setAttribute("aria-hidden", "false"); backdrop.hidden = false;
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
    const controls = document.createElement("div"); controls.className = "semantic-controls";
    const detail = document.createElement("button"); detail.type = "button"; detail.dataset.action = "semantic-detail"; detail.textContent = "查看语义详情";
    detail.addEventListener("click", () => { semanticDetail.replaceChildren(renderSemanticSource(source)); showWorkspace("semantic"); closeDrawer(); }); controls.appendChild(detail);
    if (canUseGovernanceControls() && publishedVersion !== null) {
      const correct = document.createElement("button"); correct.type = "button"; correct.dataset.action = "correct"; correct.textContent = "提出修正";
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
  drawer.classList.add("open"); drawer.setAttribute("aria-hidden", "false"); backdrop.hidden = false;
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

async function loadOntologyCatalog(kind = ontologyKind.value) {
  ontologySourceList.replaceChildren(); loadOntologyCatalogButton.disabled = true; showRequestStatus("正在加载已发布语义…");
  try {
    const response = await fetch(`/ontology/catalog?kind=${encodeURIComponent(kind)}`, { headers: jsonRequestHeaders(), credentials: "same-origin" });
    if (!response.ok) throw new Error(`加载失败（${response.status}）`);
    const payload = await response.json(); const sources = Array.isArray(payload) ? payload : (payload.items || payload.sources || payload.results || []);
    sources.forEach((source) => {
      const button = document.createElement("button"); button.type = "button"; button.className = "ontology-source";
      const sourceKind = sourceTargetKind(source) || kind; const sourcePayload = semanticPayload(source); const target = semanticTargetId(source, sourceKind) || source.name || "未命名语义";
      button.textContent = sourcePayload.name || target; button.addEventListener("click", async () => {
        try {
          const current = await hydrateSemanticSource({ ...source, kind: source.kind || sourceKind });
          semanticDetail.replaceChildren(renderSemanticSource(current));
        } catch (error) { showRequestStatus(error.message); }
      }); ontologySourceList.appendChild(button);
    });
    showRequestStatus(sources.length ? `已加载 ${sources.length} 条已发布语义。` : "暂无可见的已发布语义。");
    return sources;
  } catch (error) { showRequestStatus(error.message); return []; }
  finally { loadOntologyCatalogButton.disabled = false; }
}

function showWorkspace(name) {
  const semantic = name === "semantic";
  conversationView.hidden = semantic; semanticWorkspace.hidden = !semantic;
  conversationNav.classList.toggle("active", !semantic); conversationNav.setAttribute("aria-selected", String(!semantic));
  semanticNav.classList.toggle("active", semantic); semanticNav.setAttribute("aria-selected", String(semantic));
}

conversationNav.addEventListener("click", () => showWorkspace("conversation"));
semanticNav.addEventListener("click", () => showWorkspace("semantic"));
loadOntologyCatalogButton.addEventListener("click", () => loadOntologyCatalog());
loadOntologyChangeButton.addEventListener("click", () => loadOntologyChange());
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
    const bullet = trimmed.match(/^[-*]\s+(.+)$/);
    if (bullet) { if (!list) { list = document.createElement("ul"); } const item = document.createElement("li"); item.innerHTML = inlineMarkdown(bullet[1]); list.appendChild(item); continue; }
    closeList(); const p = document.createElement("p"); p.innerHTML = inlineMarkdown(trimmed); root.appendChild(p);
  }
  closeList(); if (code) root.appendChild(code); return root;
}

function renderConclusionMarkdown(value) {
  const lines = String(value || "").split(/\r?\n/);
  const filtered = lines.filter((line) => {
    const trimmed = line.trim();
    if (/^\|.*\|$/.test(trimmed) || /^\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?$/.test(trimmed)) return false;
    if (/^[-*]\s+/.test(trimmed)) return false;
    return true;
  });
  return renderMarkdown(filtered.join("\n"));
}

function appendDataConclusion(root, card) {
  if (!card.visualizations?.length || /最高|最低|合计|总计/.test(card.text || "")) return;
  const spec = card.visualizations[0]; const rows = spec.data || [];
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
  const summary = document.createElement("summary"); summary.innerHTML = `<span>执行轨迹</span><small>${steps.length} 个步骤 · 输入 / 输出可回放</small>`; details.appendChild(summary);
  const list = document.createElement("div"); list.className = "trace-list";
  steps.forEach((step, index) => {
    const item = document.createElement("article"); item.className = "trace-step";
    item.innerHTML = `<div class="trace-index">${index + 1}</div><div class="trace-body"><h4></h4><p class="trace-summary"></p><details><summary>查看技术详情</summary><div class="trace-grid"><div><span>输入</span><pre></pre></div><div><span>输出</span><pre></pre></div></div></details></div>`;
    item.querySelector("h4").textContent = step.title;
    item.querySelector(".trace-summary").textContent = step.summary || "该步骤已完成";
    item.querySelectorAll("pre")[0].textContent = stringify(step.input);
    item.querySelectorAll("pre")[1].textContent = stringify(step.output);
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
      claim.source_refs.forEach((sourceRef, index) => {
        const button = document.createElement("button"); button.className = "source-link";
        button.textContent = `来源 ${index + 1}`; button.addEventListener("click", () => openSource(sourceRef)); sources.appendChild(button);
      });
      item.appendChild(sources);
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
  const trace = renderTrace(card.trace); if (trace) result.appendChild(trace);
  const analysis = document.createElement("section"); analysis.className = "analysis-card";
  const metrics = document.createElement("div"); metrics.className = "metrics";
  (card.metrics || []).forEach((metric) => {
    const button = document.createElement("button"); button.className = "metric";
    button.innerHTML = `<span class="metric-label"></span><span class="metric-value"></span>`;
    button.querySelector(".metric-label").textContent = metric.label;
    button.querySelector(".metric-value").textContent = String(metric.value);
    if (metric.source_ref) button.addEventListener("click", () => openSource(metric.source_ref));
    metrics.appendChild(button);
  });
  if (card.text) { const text = document.createElement("div"); text.className = "answer-copy"; const hasDataView = (card.visualizations || []).length || (card.tables || []).length; const markdown = hasDataView ? renderConclusionMarkdown(card.text) : renderMarkdown(card.text); if (hasDataView) appendDataConclusion(markdown, card); text.appendChild(markdown); analysis.appendChild(text); }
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
  header.querySelector("h3").textContent = spec.title; const buttons = [...header.querySelectorAll(".view-button")]; const chartSelect = header.querySelector(".chart-type-select");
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
    const y = bottom - (height * tick / 4); const grid = document.createElementNS("http://www.w3.org/2000/svg", "line"); grid.setAttribute("x1", left); grid.setAttribute("x2", right); grid.setAttribute("y1", y); grid.setAttribute("y2", y); grid.setAttribute("stroke", "#e2e8f0"); grid.setAttribute("stroke-dasharray", "3 4"); svg.appendChild(grid);
    const label = document.createElementNS("http://www.w3.org/2000/svg", "text"); label.setAttribute("x", left - 10); label.setAttribute("y", y + 4); label.setAttribute("text-anchor", "end"); label.setAttribute("fill", "#64748b"); label.setAttribute("font-size", "11"); label.textContent = Math.round(max * tick / 4).toLocaleString(); svg.appendChild(label);
  }
  const yAxis = document.createElementNS("http://www.w3.org/2000/svg", "line"); yAxis.setAttribute("x1", left); yAxis.setAttribute("x2", left); yAxis.setAttribute("y1", top); yAxis.setAttribute("y2", bottom); yAxis.setAttribute("stroke", "#94a3b8"); svg.appendChild(yAxis);
  const xAxis = document.createElementNS("http://www.w3.org/2000/svg", "line"); xAxis.setAttribute("x1", left); xAxis.setAttribute("x2", right); xAxis.setAttribute("y1", bottom); xAxis.setAttribute("y2", bottom); xAxis.setAttribute("stroke", "#94a3b8"); svg.appendChild(xAxis);
  const yTitle = document.createElementNS("http://www.w3.org/2000/svg", "text"); yTitle.setAttribute("x", 16); yTitle.setAttribute("y", 16); yTitle.setAttribute("fill", "#64748b"); yTitle.setAttribute("font-size", "11"); yTitle.textContent = spec.measure || "数值"; svg.appendChild(yTitle);
  if (type === "line") {
    const points = spec.data.map((row, index) => `${left + index * width + width / 2},${bottom - (values[index] / max) * height}`).join(" ");
    const line = document.createElementNS("http://www.w3.org/2000/svg", "polyline"); line.setAttribute("points", points); line.setAttribute("fill", "none"); line.setAttribute("stroke", "#6366f1"); line.setAttribute("stroke-width", "3"); svg.appendChild(line);
  }
  spec.data.forEach((row, index) => {
    const barHeight = (values[index] / max) * height; const x = left + index * width + 8; const y = bottom - barHeight;
    const mark = document.createElementNS("http://www.w3.org/2000/svg", type === "line" ? "circle" : "rect");
    if (type === "line") { mark.setAttribute("cx", x + (width - 16) / 2); mark.setAttribute("cy", y); mark.setAttribute("r", "5"); } else { mark.setAttribute("x", x); mark.setAttribute("y", y); mark.setAttribute("width", Math.max(width - 16, 8)); mark.setAttribute("height", barHeight); mark.setAttribute("rx", 6); }
    mark.setAttribute("fill", "#6366f1"); mark.style.cursor = "pointer"; mark.addEventListener("click", () => openSource(spec.row_source_refs[index] || spec.source_refs[0])); svg.appendChild(mark);
    const value = document.createElementNS("http://www.w3.org/2000/svg", "text"); value.setAttribute("x", x + Math.max(width - 16, 8) / 2); value.setAttribute("y", Math.max(y - 7, 14)); value.setAttribute("text-anchor", "middle"); value.setAttribute("fill", "#334155"); value.setAttribute("font-size", "11"); value.textContent = values[index].toLocaleString(); svg.appendChild(value);
    const label = document.createElementNS("http://www.w3.org/2000/svg", "text"); label.setAttribute("x", x + Math.max(width - 16, 8) / 2); label.setAttribute("y", 260); label.setAttribute("text-anchor", "middle"); label.setAttribute("fill", "#64748b"); label.setAttribute("font-size", "11"); label.textContent = String(row[spec.dimension]); svg.appendChild(label);
  });
  const xTitle = document.createElement("div"); xTitle.className = "axis-caption"; xTitle.textContent = spec.dimension || "维度"; chart.appendChild(svg); chart.appendChild(xTitle); return chart;
}

function renderPieChart(spec) {
  const chart = document.createElement("div"); chart.className = "pie-layout";
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg"); svg.classList.add("pie-chart"); svg.setAttribute("viewBox", "0 0 220 220");
  const values = spec.data.map((row) => Number(row[spec.measure]) || 0); const total = values.reduce((sum, value) => sum + value, 0); let offset = 0; const colors = ["#6366f1", "#14b8a6", "#f59e0b", "#ef4444", "#8b5cf6", "#0ea5e9"];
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
  header.querySelector("h3").textContent = spec.title;
  header.querySelector("small").textContent = `${spec.data.length} 行 · Cube 原始结果`;
  header.querySelector("button").addEventListener("click", () => openSource(spec.source_refs[0]));
  if (includeHeader) content.appendChild(header);
  const table = document.createElement("table");
  const columns = [...new Set(spec.data.flatMap((row) => Object.keys(row)))];
  table.innerHTML = `<thead><tr>${columns.map((column) => `<th>${escapeHtml(column)}</th>`).join("")}<th>来源</th></tr></thead>`;
  const body = document.createElement("tbody");
  spec.data.forEach((row, index) => {
    const tr = document.createElement("tr");
    columns.forEach((column) => { const td = document.createElement("td"); td.textContent = row[column] ?? "—"; tr.appendChild(td); });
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
      completed: (payload) => { card = { ...payload.answer_card, action_proposal: payload.action_proposal, ontology_evidence: payload.ontology_evidence, originating_question: value }; },
      failed: (payload) => { addMessage(payload.message || "请求失败", "assistant"); },
      clarification: (payload) => { addMessage(payload.answer || "请补充更多信息", "assistant"); },
    });
    statuses.forEach((item) => item.remove()); if (card) { if (liveResult) liveResult.replaceWith(buildCard(card)); else renderCard(card); }
  } catch (error) { statuses.forEach((item) => item.remove()); addMessage(error.message, "assistant"); }
  finally { composer.querySelector("button").disabled = false; question.focus(); }
});
