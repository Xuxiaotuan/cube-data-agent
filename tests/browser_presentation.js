// Runs against the real static app and a deterministic AnswerCard, not live business data.
window.addEventListener("load", async () => {
  const result = document.createElement("pre"); result.id = "browser-test-result";
  document.body.appendChild(result);
  const check = (condition, message) => { if (!condition) throw new Error(message); };
  try {
    const card = await (await fetch("/fixture-card")).json();
    conversation.replaceChildren(buildCard(card));
    const chart = conversation.querySelector(".chart");
    check(chart && chart.textContent.includes("2026-06-29"), "weekly labels missing");
    check(!chart.textContent.includes("华南"), "constant region incorrectly used as time axis");
    check(!conversation.textContent.includes("华南最高"), "invented summary returned");
    const selector = conversation.querySelector(".chart-type-select");
    check(selector.value === "line", "time series should initially be a line chart");
    check(![...selector.options].some((o) => o.value === "pie"), "time series offered as pie");
    const firstMark = chart.querySelector("circle");
    firstMark.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    check(drawer.getAttribute("aria-hidden") === "false", "source drawer did not open");
    check(semanticSourceContent.textContent.replaceAll(",", "").includes("31180"), "sorted chart points to wrong evidence row");
    closeDrawerButton.click();
    check(drawer.getAttribute("aria-hidden") === "true", "source drawer did not close");
    conversation.querySelector('[data-view="table"]').click();
    check(conversation.querySelectorAll("tbody tr").length === 2, "table switch lost rows");
    check(!conversation.querySelector(".trace-card").open, "trace must start collapsed");
    check(conversation.querySelector(".analysis-status")?.textContent.includes("部分完成"), "partial result not marked");
    check(document.documentElement.scrollWidth <= window.innerWidth, "page overflows viewport");
    const equal = { type: "bar", dimension: "d", measure: "m", allowed_types: ["bar", "pie"],
      data: ["A", "B", "C", "D"].map((d) => ({ d, m: 10 })), source_refs: ["q"], row_source_refs: [] };
    const pie = renderPieChart(equal);
    conversation.appendChild(pie);
    const sector = pie.querySelector("circle");
    const length = Number(sector.getAttribute("stroke-dasharray").split(" ")[0]);
    check(Math.abs(length / sector.getTotalLength() - .25) < .001, "SVG sector is not a quarter circle");
    const topology = renderOntologyTopology({ nodes: [
      { key: "a", kind: "object", id: "a", label: "活动", english: "Campaign" },
      { key: "b", kind: "object", id: "b", label: "区域", english: "Region" },
      { key: "c", kind: "cube_member", id: "c", label: "指标", english: "Measure" },
    ], edges: [{ source: "a", target: "b", kind: "link", label: "覆盖" }] });
    conversation.appendChild(topology);
    check(topology.querySelector('[aria-label="适应画布"]'), "topology fit control missing");
    topology.querySelector('[aria-label="适应画布"]').click();
    check(topology.scrollWidth <= conversation.clientWidth + 2, "fitted topology overflows");
    check(document.documentElement.scrollWidth <= window.innerWidth, "pie or topology causes page overflow");
    result.dataset.status = "passed"; result.textContent = "PASS: axes, source, table, trace, partial status, pie geometry, topology fit";
  } catch (error) {
    result.dataset.status = "failed"; result.textContent = error.stack;
  }
  if (window.parent !== window) window.parent.postMessage(`${window.innerWidth}px: ${result.textContent}`, location.origin);
});
