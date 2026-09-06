function supportedChartTypes(spec) {
  const labels = { bar: "柱状图", line: "折线图", pie: "饼图" };
  return (spec.allowed_types || []).map((value) => ({ value, label: labels[value] })).filter((item) => item.label);
}

function renderVisualization(spec, tableSpec) {
  const card = document.createElement("div"); card.className = "chart-card";
  const header = document.createElement("div"); header.className = "chart-header"; header.innerHTML = `<h3 class="chart-title"></h3><div class="view-controls"><div class="view-toggle"><button class="view-button active" data-view="chart" aria-label="图表" title="图表">▥</button><button class="view-button" data-view="table" aria-label="原始表格" title="原始表格">▤</button></div><label class="chart-type-label">图表类型 <select class="chart-type-select"></select></label></div>`;
  header.querySelector("h3").textContent = datasetTitle(spec); const buttons = [...header.querySelectorAll(".view-button")]; const chartSelect = header.querySelector(".chart-type-select");
  supportedChartTypes(spec).forEach((type) => { const option = document.createElement("option"); option.value = type.value; option.textContent = type.label; chartSelect.appendChild(option); });
  chartSelect.value = spec.type;
  card.appendChild(header); const host = document.createElement("div"); host.className = "chart-host"; card.appendChild(host);
  let view = "chart";
  const draw = () => { host.replaceChildren(); host.appendChild(view === "table" && tableSpec ? renderTableContent(tableSpec, false) : renderChart(spec, chartSelect.value)); header.querySelector(".chart-type-label").hidden = view === "table"; buttons.forEach((button) => button.classList.toggle("active", button.dataset.view === view)); };
  buttons.forEach((button) => button.addEventListener("click", () => { view = button.dataset.view; draw(); })); chartSelect.addEventListener("change", draw); draw(); return card;
}

function renderChart(spec, type = spec.type) {
  if (!supportedChartTypes(spec).some((item) => item.value === type)) return renderTableContent(spec);
  if (type === "pie") return renderPieChart(spec);
  const chart = document.createElement("div"); chart.className = "chart-visual";
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg"); svg.classList.add("chart"); svg.setAttribute("viewBox", "0 0 700 300");
  const values = spec.data.map((row) => Number(row[spec.measure]) || 0); const min = Math.min(0, ...values); const max = Math.max(0, ...values); const span = max - min || 1; const width = 580 / Math.max(values.length, 1); const top = 24; const bottom = 238; const left = 68; const right = 660; const height = bottom - top; const scaleY = (value) => bottom - ((value - min) / span) * height; const zero = scaleY(0);
  for (let tick = 0; tick <= 4; tick += 1) {
    const y = bottom - (height * tick / 4); const grid = document.createElementNS("http://www.w3.org/2000/svg", "line"); grid.setAttribute("x1", left); grid.setAttribute("x2", right); grid.setAttribute("y1", y); grid.setAttribute("y2", y); grid.setAttribute("stroke", "var(--color-rule)"); grid.setAttribute("stroke-dasharray", "3 4"); svg.appendChild(grid);
    const label = document.createElementNS("http://www.w3.org/2000/svg", "text"); label.setAttribute("x", left - 10); label.setAttribute("y", y + 4); label.setAttribute("text-anchor", "end"); label.setAttribute("fill", "var(--color-muted)"); label.setAttribute("font-size", "11"); label.textContent = (min + span * tick / 4).toLocaleString(undefined, { maximumFractionDigits: 4 }); svg.appendChild(label);
  }
  const yAxis = document.createElementNS("http://www.w3.org/2000/svg", "line"); yAxis.setAttribute("x1", left); yAxis.setAttribute("x2", left); yAxis.setAttribute("y1", top); yAxis.setAttribute("y2", bottom); yAxis.setAttribute("stroke", "var(--color-rule-strong)"); svg.appendChild(yAxis);
  const xAxis = document.createElementNS("http://www.w3.org/2000/svg", "line"); xAxis.setAttribute("x1", left); xAxis.setAttribute("x2", right); xAxis.setAttribute("y1", zero); xAxis.setAttribute("y2", zero); xAxis.setAttribute("stroke", "var(--color-rule-strong)"); svg.appendChild(xAxis);
  const yTitle = document.createElementNS("http://www.w3.org/2000/svg", "text"); yTitle.setAttribute("x", 16); yTitle.setAttribute("y", 16); yTitle.setAttribute("fill", "var(--color-muted)"); yTitle.setAttribute("font-size", "11"); yTitle.textContent = [semanticMemberLabel(spec.measure), spec.unit].filter(Boolean).join(" · "); svg.appendChild(yTitle);
  if (type === "line") {
    const points = spec.data.map((row, index) => `${left + index * width + width / 2},${scaleY(values[index])}`).join(" ");
    const line = document.createElementNS("http://www.w3.org/2000/svg", "polyline"); line.setAttribute("points", points); line.setAttribute("fill", "none"); line.setAttribute("stroke", "var(--color-chart-1)"); line.setAttribute("stroke-width", "3"); svg.appendChild(line);
  }
  spec.data.forEach((row, index) => {
    const pointY = scaleY(values[index]); const barHeight = Math.abs(pointY - zero); const x = left + index * width + 8; const y = Math.min(pointY, zero);
    const mark = document.createElementNS("http://www.w3.org/2000/svg", type === "line" ? "circle" : "rect");
    if (type === "line") { mark.setAttribute("cx", x + (width - 16) / 2); mark.setAttribute("cy", pointY); mark.setAttribute("r", "5"); } else { mark.setAttribute("x", x); mark.setAttribute("y", y); mark.setAttribute("width", Math.max(width - 16, 8)); mark.setAttribute("height", barHeight); mark.setAttribute("rx", 6); }
    mark.setAttribute("fill", "var(--color-chart-1)"); mark.style.cursor = "pointer"; mark.addEventListener("click", () => openSource(spec.row_source_refs[index] || spec.source_refs[0])); svg.appendChild(mark);
    const value = document.createElementNS("http://www.w3.org/2000/svg", "text"); value.setAttribute("x", x + Math.max(width - 16, 8) / 2); value.setAttribute("y", values[index] < 0 ? pointY + 13 : Math.max(pointY - 7, 14)); value.setAttribute("text-anchor", "middle"); value.setAttribute("fill", "var(--color-ink)"); value.setAttribute("font-size", "11"); value.textContent = values[index].toLocaleString(); svg.appendChild(value);
    const label = document.createElementNS("http://www.w3.org/2000/svg", "text"); label.setAttribute("x", x + Math.max(width - 16, 8) / 2); label.setAttribute("y", 260); label.setAttribute("text-anchor", "middle"); label.setAttribute("fill", "var(--color-muted)"); label.setAttribute("font-size", "11"); label.textContent = spec.granularity ? String(row[spec.dimension]).slice(0, 10) : String(row[spec.dimension]); svg.appendChild(label);
  });
  const xTitle = document.createElement("div"); xTitle.className = "axis-caption"; xTitle.textContent = semanticMemberLabel(spec.dimension); chart.appendChild(svg); chart.appendChild(xTitle); return chart;
}

function renderPieChart(spec) {
  const chart = document.createElement("div"); chart.className = "pie-layout";
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg"); svg.classList.add("pie-chart"); svg.setAttribute("viewBox", "0 0 220 220");
  const values = spec.data.map((row) => Number(row[spec.measure]) || 0); const total = values.reduce((sum, value) => sum + value, 0); let offset = 0; const circumference = 2 * Math.PI * 70; const colors = ["var(--color-chart-1)", "var(--color-chart-2)", "var(--color-chart-3)", "var(--color-chart-4)", "var(--color-chart-5)", "var(--color-chart-6)"];
  values.forEach((value, index) => { const circle = document.createElementNS("http://www.w3.org/2000/svg", "circle"); const length = (value / total) * circumference; circle.setAttribute("cx", "110"); circle.setAttribute("cy", "110"); circle.setAttribute("r", "70"); circle.setAttribute("fill", "none"); circle.setAttribute("stroke", colors[index % colors.length]); circle.setAttribute("stroke-width", "42"); circle.setAttribute("stroke-dasharray", `${length} ${circumference - length}`); circle.setAttribute("stroke-dashoffset", `${-offset}`); circle.setAttribute("transform", "rotate(-90 110 110)"); circle.style.cursor = "pointer"; circle.addEventListener("click", () => openSource(spec.row_source_refs[index] || spec.source_refs[0])); svg.appendChild(circle); offset += length; });
  chart.appendChild(svg); const legend = document.createElement("div"); legend.className = "pie-legend"; spec.data.forEach((row, index) => { const item = document.createElement("div"); item.innerHTML = `<i style="background:${colors[index % colors.length]}"></i><span></span><strong></strong>`; item.querySelector("span").textContent = row[spec.dimension]; item.querySelector("strong").textContent = `${values[index].toLocaleString()} (${(values[index] / total * 100).toFixed(1)}%)`; legend.appendChild(item); }); chart.appendChild(legend); return chart;
}
