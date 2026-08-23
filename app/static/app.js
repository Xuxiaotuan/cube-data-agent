const conversation = document.querySelector("#conversation");
const composer = document.querySelector("#composer");
const question = document.querySelector("#question");
const drawer = document.querySelector("#source-drawer");
const backdrop = document.querySelector("#drawer-backdrop");
const sourceContent = document.querySelector("#source-content");
const closeDrawer = () => { drawer.classList.remove("open"); drawer.setAttribute("aria-hidden", "true"); backdrop.hidden = true; };
document.querySelector("#close-drawer").addEventListener("click", closeDrawer);
backdrop.addEventListener("click", closeDrawer);

let threadId = `web-${crypto.randomUUID()}`;
let sourceIndex = {};
let pendingCard = { text: "", metrics: [], visualizations: [], evidence: [] };
let liveResult = null;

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

function openSource(id) {
  sourceContent.textContent = JSON.stringify(sourceIndex[id] || { id }, null, 2);
  drawer.classList.add("open"); drawer.setAttribute("aria-hidden", "false"); backdrop.hidden = false;
}

function buildCard(card) {
  Object.assign(sourceIndex, Object.fromEntries((card.evidence || []).map((item) => [item.id, item])));
  const result = document.createElement("section");
  result.className = "result";
  const metrics = document.createElement("div"); metrics.className = "metrics";
  (card.metrics || []).forEach((metric) => {
    const button = document.createElement("button"); button.className = "metric";
    button.innerHTML = `<span class="metric-label"></span><span class="metric-value"></span>`;
    button.querySelector(".metric-label").textContent = metric.label;
    button.querySelector(".metric-value").textContent = String(metric.value);
    if (metric.source_ref) button.addEventListener("click", () => openSource(metric.source_ref));
    metrics.appendChild(button);
  });
  result.appendChild(metrics);
  (card.visualizations || []).forEach((spec) => result.appendChild(renderChart(spec)));
  if (card.text) { const text = document.createElement("div"); text.className = "bubble"; text.textContent = card.text; result.appendChild(text); }
  return result;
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

function renderChart(spec) {
  const card = document.createElement("div"); card.className = "chart-card";
  const title = document.createElement("h3"); title.className = "chart-title"; title.textContent = spec.title; card.appendChild(title);
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg"); svg.classList.add("chart"); svg.setAttribute("viewBox", "0 0 640 220");
  const values = spec.data.map((row) => Number(row[spec.measure]) || 0); const max = Math.max(...values, 1); const width = 540 / Math.max(values.length, 1);
  spec.data.forEach((row, index) => {
    const height = (values[index] / max) * 150; const x = 50 + index * width + 8; const y = 175 - height;
    const bar = document.createElementNS("http://www.w3.org/2000/svg", "rect"); bar.setAttribute("x", x); bar.setAttribute("y", y); bar.setAttribute("width", Math.max(width - 16, 8)); bar.setAttribute("height", height); bar.setAttribute("rx", 6); bar.setAttribute("fill", "#6366f1"); bar.style.cursor = "pointer";
    bar.addEventListener("click", () => openSource(spec.source_refs[0])); svg.appendChild(bar);
    const label = document.createElementNS("http://www.w3.org/2000/svg", "text"); label.setAttribute("x", x + Math.max(width - 16, 8) / 2); label.setAttribute("y", 198); label.setAttribute("text-anchor", "middle"); label.setAttribute("fill", "#64748b"); label.setAttribute("font-size", "11"); label.textContent = String(row[spec.dimension]); svg.appendChild(label);
  });
  card.appendChild(svg); return card;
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
  addMessage(value, "user"); question.value = ""; composer.querySelector("button").disabled = true;
  const statuses = []; let card; pendingCard = { text: "", metrics: [], visualizations: [], evidence: [] }; liveResult = null;
  try {
    const response = await fetch(`/threads/${threadId}/messages`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ question: value }) });
    if (!response.ok) throw new Error(`请求失败：${response.status}`);
    await consumeSse(response, {
      status: (payload) => { statuses.push(addStatus(payload.message)); },
      evidence: (payload) => { pendingCard.evidence.push(payload.evidence); renderLiveCard(); },
      visualization: (payload) => { pendingCard.visualizations.push(payload.visualization); renderLiveCard(); },
      text_delta: (payload) => { pendingCard.text = `${pendingCard.text}${payload.text || ""}`; renderLiveCard(); },
      completed: (payload) => { card = payload.answer_card; },
      failed: (payload) => { addMessage(payload.message || "请求失败", "assistant"); },
      clarification: (payload) => { addMessage(payload.answer || "请补充更多信息", "assistant"); },
    });
    statuses.forEach((item) => item.remove()); if (card) { if (liveResult) liveResult.replaceWith(buildCard(card)); else renderCard(card); }
  } catch (error) { statuses.forEach((item) => item.remove()); addMessage(error.message, "assistant"); }
  finally { composer.querySelector("button").disabled = false; question.focus(); }
});
