"use strict";

const $ = (selector) => document.querySelector(selector);
const state = { filters: {}, filterOptions: null, waterfall: [], skuPage: 1, skuTotal: 0, charts: {}, memoReturnFocus: null };

class ApiFailure extends Error {
  constructor(message, id) { super(message); this.id = id || ""; }
}

function element(tag, className, text) {
  const value = document.createElement(tag);
  if (className) value.className = className;
  if (text !== undefined && text !== null) value.textContent = String(text);
  return value;
}

async function api(path, options = {}) {
  const response = await fetch(path, { headers: { "Content-Type": "application/json", ...(options.headers || {}) }, ...options });
  const contentType = response.headers.get("content-type") || "";
  const payload = contentType.includes("application/json") ? await response.json() : await response.text();
  if (!response.ok) {
    const detail = payload && payload.error;
    throw new ApiFailure(detail?.message || `Request failed (${response.status}).`, detail?.id || "");
  }
  return payload;
}

function showError(error) {
  $("#error-message").textContent = error?.message || "The request could not be completed.";
  $("#error-id").textContent = error?.id ? `Reference: ${error.id}` : "";
  $("#error-banner").hidden = false;
}

function clearError() { $("#error-banner").hidden = true; }
function fmtMoney(value) {
  if (value === null || value === undefined || !Number.isFinite(Number(value))) return "—";
  return new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(Number(value));
}
function fmtPct(value) { return value === null || value === undefined ? "—" : `${Number(value).toFixed(1)}%`; }
function fmtCount(value) { return Number(value || 0).toLocaleString("en-US"); }
function queryFilters(extra = {}) {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries({ ...state.filters, ...extra })) if (value !== "" && value !== null && value !== undefined) params.set(key, value);
  return params.toString();
}

function renderTable(target, columns, rows, emptyText = "No rows match these filters.") {
  const root = typeof target === "string" ? $(target) : target;
  root.replaceChildren();
  if (!rows || rows.length === 0) { root.append(element("div", "empty-state", emptyText)); return; }
  const wrap = element("div", "table-wrap");
  const table = element("table");
  const head = element("thead"); const headerRow = element("tr");
  for (const column of columns) headerRow.append(element("th", "", column.label));
  head.append(headerRow); table.append(head);
  const body = element("tbody");
  for (const row of rows) {
    const tr = element("tr");
    for (const column of columns) {
      const cell = element("td");
      const value = row[column.key];
      cell.textContent = column.format ? column.format(value, row) : (value === null || value === undefined ? "—" : String(value));
      if (column.numeric) cell.classList.add("numeric-cell");
      tr.append(cell);
    }
    body.append(tr);
  }
  table.append(body); wrap.append(table); root.append(wrap);
}

function renderKpis(data) {
  const items = [
    { label: "Gross sales", value: fmtMoney(data.gross_sales), foot: "Before discounts" },
    { label: "Discount spend", value: fmtMoney(data.discount_amount), foot: "Recorded reductions", tone: "leakage-text" },
    { label: "Net profit", value: fmtMoney(data.net_profit), foot: "After discounts, costs, and refunds", tone: Number(data.net_profit) >= 0 ? "profit-text" : "leakage-text" },
    { label: "Net margin", value: fmtPct(data.net_margin_pct), foot: "Recomputed from summed dollars" },
    { label: "Refunds", value: fmtMoney(data.refund_amount), foot: "Returned merchandise" },
    { label: "Latest month change", value: data.mom_net_profit_change === null ? "—" : fmtMoney(data.mom_net_profit_change), foot: data.latest_month ? `${data.latest_month} vs ${data.previous_month || "no prior month"}` : "No monthly data", tone: Number(data.mom_net_profit_change) >= 0 ? "profit-text" : "leakage-text" },
  ];
  const grid = $("#kpi-grid"); grid.replaceChildren();
  for (const item of items) {
    const card = element("article", "card kpi-card");
    card.append(element("p", "kpi-label", item.label));
    card.append(element("p", `kpi-value ${item.tone || ""}`, item.value));
    card.append(element("p", "kpi-foot", item.foot)); grid.append(card);
  }
}

function drawProfitChart(rows) {
  if (!window.Chart) return;
  if (state.charts.profit) state.charts.profit.destroy();
  state.charts.profit = new Chart($("#profit-chart"), {
    type: "bar", data: { labels: rows.map((row) => row.year_month), datasets: [{ label: "Net profit", data: rows.map((row) => row.net_profit), backgroundColor: rows.map((row) => Number(row.net_profit) >= 0 ? "#10b981" : "#ef4444"), borderRadius: 4, maxBarThickness: 26 }] },
    options: { responsive: true, maintainAspectRatio: false, plugins: { legend: { display: false }, tooltip: { callbacks: { label: (ctx) => fmtMoney(ctx.raw) } } }, scales: { x: { grid: { display: false }, ticks: { color: "#475569", maxRotation: 0, autoSkip: true, maxTicksLimit: 12 } }, y: { grid: { color: "#e2e8f0" }, ticks: { color: "#475569", callback: (value) => fmtMoney(value) } } } },
  });
}

function drawDiscountChart(rows) {
  if (!window.Chart) return;
  if (state.charts.discount) state.charts.discount.destroy();
  state.charts.discount = new Chart($("#discount-chart"), {
    type: "bar", data: { labels: rows.map((row) => row.discount_band), datasets: [{ label: "Net profit", data: rows.map((row) => row.net_profit), backgroundColor: "#4f46e5", borderRadius: 4, maxBarThickness: 34 }] },
    options: { indexAxis: "y", responsive: true, maintainAspectRatio: false, plugins: { legend: { display: false }, tooltip: { callbacks: { label: (ctx) => fmtMoney(ctx.raw) } } }, scales: { x: { grid: { color: "#e2e8f0" }, ticks: { color: "#475569", callback: (value) => fmtMoney(value) } }, y: { grid: { display: false }, ticks: { color: "#475569" } } } },
  });
}

async function loadOverview() {
  $("#overview-loading").hidden = false;
  try {
    const suffix = queryFilters();
    const [kpis, waterfall, bands, regions] = await Promise.all([
      api(`/api/kpis${suffix ? `?${suffix}` : ""}`),
      api(`/api/waterfall${suffix ? `?${suffix}` : ""}`),
      api(`/api/discount-bands${suffix ? `?${suffix}` : ""}`),
      api(`/api/regions${suffix ? `?${suffix}` : ""}`),
    ]);
    renderKpis(kpis); state.waterfall = waterfall.rows;
    drawProfitChart(waterfall.rows); drawDiscountChart(bands.rows);
    renderTable("#waterfall-table", [
      { key: "year_month", label: "Month" }, { key: "gross_sales", label: "Gross sales", format: fmtMoney },
      { key: "discount_amount", label: "Discounts", format: fmtMoney }, { key: "net_profit", label: "Net profit", format: fmtMoney },
      { key: "net_margin_pct", label: "Margin", format: fmtPct }, { key: "mom_net_profit_change", label: "MoM Δ", format: fmtMoney },
    ], waterfall.rows.slice(-8).reverse());
    renderTable("#region-table", [
      { key: "region", label: "Region" }, { key: "shipping_to_revenue_ratio", label: "Shipping / revenue", format: fmtPct },
      { key: "net_margin_pct", label: "Net margin", format: fmtPct }, { key: "net_profit", label: "Net profit", format: fmtMoney },
    ], regions.rows);
    const start = $("#filter-start").value; const end = $("#filter-end").value;
    $("#range-label").textContent = start || end ? `${start || "First date"} – ${end || "Latest date"}` : `${$("#filter-region").value || "All regions"} · ${$("#filter-category").value || "All categories"}`;
    clearError();
  } catch (error) { showError(error); }
  finally { $("#overview-loading").hidden = true; }
}

async function loadFilterOptions() {
  const result = await api("/api/filters"); state.filterOptions = result;
  for (const [selector, values, label] of [["#filter-region", result.regions, "All regions"], ["#filter-category", result.categories, "All categories"]]) {
    const select = $(selector); select.replaceChildren(); const all = element("option", "", label); all.value = ""; select.append(all);
    for (const value of values) { const option = element("option", "", value); option.value = value; select.append(option); }
  }
  $("#filter-start").min = result.min_date; $("#filter-start").max = result.max_date;
  $("#filter-end").min = result.min_date; $("#filter-end").max = result.max_date;
  const presetList = $("#preset-list"); presetList.replaceChildren();
  for (const question of result.preset_questions) {
    const chip = element("button", "chip", question); chip.type = "button";
    chip.addEventListener("click", () => { $("#ask-input").value = question; runAsk(); }); presetList.append(chip);
  }
}

function filtersFromForm() {
  state.filters = Object.fromEntries(Object.entries({ start: $("#filter-start").value, end: $("#filter-end").value,
    region: $("#filter-region").value, category: $("#filter-category").value }).filter(([, value]) => value !== ""));
}

async function loadHealth() {
  try {
    const data = await api("/api/health");
    $("#db-badge").textContent = `DB · ${data.db_engine}`;
    $("#ai-badge").textContent = `AI · ${data.ai_mode}`;
  } catch (error) { showError(error); }
}

async function runAsk() {
  const question = $("#ask-input").value.trim();
  if (!question) { $("#ask-status").textContent = "Enter a question or choose a preset."; $("#ask-input").focus(); return; }
  $("#ask-status").textContent = "Checking query and reading filtered rows…";
  $("#ask-button").disabled = true;
  try {
    const result = await api("/api/ai/ask", { method: "POST", body: JSON.stringify({ question }) });
    $("#answer-mode").textContent = `Mode · ${result.mode}`;
    $("#answer-summary").textContent = result.answer_summary || "No summary returned.";
    $("#sql-output").textContent = result.generated_sql || "";
    if (result.rows?.length) renderTable("#answer-table", result.columns.map((column) => ({ key: column, label: column })), result.rows);
    else {
      const table = $("#answer-table"); table.replaceChildren();
      if (result.supported_question_patterns) {
        const list = element("ul", "");
        for (const pattern of result.supported_question_patterns) list.append(element("li", "", pattern));
        table.append(list);
      }
    }
    $("#ask-status").textContent = result.validation_status === "ok" ? "Read-only query complete." : `Query status: ${result.validation_status}.`;
    clearError();
  } catch (error) { showError(error); $("#ask-status").textContent = "Question could not be completed."; }
  finally { $("#ask-button").disabled = false; }
}

async function runMemo() {
  const button = $("#memo-button"); button.disabled = true; button.textContent = "Building memo…";
  try {
    const result = await api("/api/ai/memo", { method: "POST", body: JSON.stringify({ filters: state.filters }) });
    state.memoReturnFocus = button;
    $("#memo-text").textContent = result.memo_markdown || "No rows matched these filters.";
    $("#memo-mode").textContent = `Mode · ${result.mode}`;
    const score = result.grounding?.grounding_score;
    const badge = $("#grounding-badge");
    badge.classList.remove("grounding-green", "grounding-amber");
    if (score === 1.0) { badge.textContent = "Grounding · 100% verified"; badge.classList.add("grounding-green"); }
    else { badge.textContent = score === null || score === undefined ? "Grounding · no figures cited" : `Grounding · ${Math.round(score * 100)}% verified`; badge.classList.add("grounding-amber"); }
    const unverified = result.grounding?.unverified || []; const list = $("#unverified-list"); list.replaceChildren();
    if (unverified.length) { list.hidden = false; for (const item of unverified) list.append(element("li", "", `${item.text} (${item.unit})`)); }
    else list.hidden = true;
    $("#memo-note").textContent = result.facts?.anomaly_filter_note || result.fallback_reason || "";
    $("#memo-dialog").showModal(); $("#memo-close").focus(); clearError();
  } catch (error) { showError(error); }
  finally { button.disabled = false; button.textContent = "Generate CFO memo"; }
}

async function runSimulation() {
  const cap = Number($("#cap-slider").value); const lost = Number($("#lost-share-slider").value);
  $("#cap-value").textContent = `${cap.toFixed(1)}%`; $("#lost-share-value").textContent = `${Math.round(lost * 100)}%`;
  const thresholdEnabled = $("#shipping-enabled").checked;
  const body = { cap_pct: cap, shipping_threshold: thresholdEnabled ? Number($("#shipping-threshold").value) : null,
    lost_order_share: lost, filters: state.filters };
  try {
    const result = await api("/api/simulate", { method: "POST", body: JSON.stringify(body) });
    const sim = result.simulation; const target = $("#simulation-results"); target.replaceChildren();
    for (const item of [
      ["Projected net profit", fmtMoney(sim.projected_net_profit)], ["Net profit change", fmtMoney(sim.delta)],
      ["Margin after", fmtPct(sim.margin_after_pct)], ["Margin change", `${Number(sim.margin_delta_pp || 0).toFixed(2)} pp`],
      ["Orders affected", fmtCount(sim.orders_affected)], ["Discount spend recovered", fmtPct((sim.recovery_pct_of_discount_spend || 0) * 100)],
    ]) {
      const tile = element("div", "result-tile"); tile.append(element("span", "", item[0]), element("strong", "", item[1])); target.append(tile);
    }
    const note = element("p", "helper-text", sim.demand_unchanged_upper_bound ? "Demand unchanged: upper-bound scenario." : `Lost-order share assumed at ${Math.round(lost * 100)}%.`);
    target.append(note); clearError();
  } catch (error) { showError(error); }
}

async function loadMl() {
  try {
    const [metrics, anomalyData] = await Promise.all([
      api("/api/ml-metrics"), api(`/api/anomalies${queryFilters() ? `?${queryFilters()}` : ""}`),
    ]);
    const detector = metrics.metrics.anomaly_detector; const classifier = metrics.metrics.line_classifier;
    const winner = classifier.winner; const test = classifier.models[winner].test;
    const lines = [
      ["Selected line model", winner], ["Test PR-AUC", Number(test.pr_auc).toFixed(3)],
      ["Test ROC-AUC", Number(test.roc_auc).toFixed(3)], ["Test F1", Number(test.f1).toFixed(3)],
      ["Detector flagged rows", fmtCount(detector.flagged_rows)], ["Eligible SKU / day rows", fmtCount(detector.eligible_sku_days)],
    ];
    const target = $("#ml-summary"); target.replaceChildren();
    for (const [label, value] of lines) { const row = element("div", "metric-row"); row.append(element("span", "", label), element("strong", "", value)); target.append(row); }
    $("#ml-note").textContent = "Detector ranking is descriptive; Stage 2 evaluation recorded zero planted-event hits at top 20, top 50, and the five-row flag count.";
    $("#anomaly-count").textContent = `${fmtCount(anomalyData.rows.length)} rows`;
    $("#anomaly-note").textContent = anomalyData.category_filter_note || "Filtered by date and primary region.";
    renderTable("#anomaly-table", [
      { key: "event_date", label: "Date" }, { key: "sku", label: "SKU" }, { key: "primary_region", label: "Primary region" },
      { key: "score", label: "Score", format: (value) => Number(value).toFixed(4) },
      { key: "drivers", label: "Drivers", format: (value) => Array.isArray(value) ? value.map((item) => item.text).join(" · ") : "—" },
    ], anomalyData.rows);
  } catch (error) {
    $("#ml-note").textContent = "Model metrics are not available.";
    showError(error);
  }
  runSimulation();
}

async function loadSkus() {
  const params = new URLSearchParams(queryFilters({ search: $("#sku-search").value, sort: $("#sku-sort").value,
    order: $("#sku-order").value, page: state.skuPage, page_size: 25 }));
  try {
    const result = await api(`/api/skus?${params.toString()}`); state.skuTotal = result.total;
    renderTable("#sku-table", [
      { key: "sku", label: "SKU" }, { key: "product_name", label: "Product" }, { key: "category", label: "Category" },
      { key: "units_sold", label: "Units" }, { key: "gross_sales", label: "Gross sales", format: fmtMoney },
      { key: "discount_amount", label: "Discounts", format: fmtMoney }, { key: "net_profit", label: "Net profit", format: fmtMoney },
      { key: "net_margin_pct", label: "Margin", format: fmtPct }, { key: "return_rate", label: "Return rate", format: fmtPct },
    ], result.rows);
    const pages = Math.max(1, Math.ceil(result.total / result.page_size));
    $("#sku-page-label").textContent = `Page ${result.page} of ${pages} · ${fmtCount(result.total)} SKUs`;
    $("#sku-prev").disabled = result.page <= 1; $("#sku-next").disabled = result.page >= pages;
  } catch (error) { showError(error); }
}

async function loadQuality() {
  try {
    const result = await api("/api/data-quality");
    const summary = $("#quality-summary"); summary.replaceChildren();
    const source = result.data_quality || {}; const recon = result.reconciliation || {};
    for (const [title, text] of [["Data source", "Deterministic synthetic order, line, return, product, and customer records."],
      ["Reconciliation", recon.status || recon.summary || "Reconciliation details loaded."],
      ["Environment", `Database engine: ${result.db_engine}. Raw and database values remain in integer cents until presentation.`]]) {
      const card = element("article", "card quality-card"); card.append(element("h3", "", title), element("p", "", text)); summary.append(card);
    }
    $("#quality-json").textContent = JSON.stringify({ data_quality: source, reconciliation: recon }, null, 2);
  } catch (error) { showError(error); }
}

async function activatePanel(name) {
  for (const tab of document.querySelectorAll('[role="tab"]')) {
    const active = tab.dataset.panel === name;
    tab.classList.toggle("active", active); tab.setAttribute("aria-selected", String(active)); tab.tabIndex = active ? 0 : -1;
    $(`#panel-${tab.dataset.panel}`).hidden = !active;
  }
  if (name === "ml") await loadMl();
  if (name === "skus") await loadSkus();
  if (name === "quality") await loadQuality();
}

let searchTimer;
let simTimer;
function debouncedSimulation() { window.clearTimeout(simTimer); simTimer = window.setTimeout(runSimulation, 170); }

function bindEvents() {
  document.querySelectorAll('[role="tab"]').forEach((tab, index, tabs) => {
    tab.addEventListener("click", () => activatePanel(tab.dataset.panel));
    tab.addEventListener("keydown", (event) => {
      if (!["ArrowRight", "ArrowLeft", "Home", "End"].includes(event.key)) return;
      event.preventDefault();
      const next = event.key === "Home" ? 0 : event.key === "End" ? tabs.length - 1 : (index + (event.key === "ArrowRight" ? 1 : tabs.length - 1)) % tabs.length;
      tabs[next].focus(); activatePanel(tabs[next].dataset.panel);
    });
  });
  $("#apply-filters").addEventListener("click", () => { filtersFromForm(); loadOverview(); if (!$("#panel-ml").hidden) loadMl(); if (!$("#panel-skus").hidden) loadSkus(); });
  $("#clear-filters").addEventListener("click", () => {
    for (const selector of ["#filter-start", "#filter-end", "#filter-region", "#filter-category"]) $(selector).value = "";
    filtersFromForm(); loadOverview();
  });
  $("#quality-badge").addEventListener("click", () => { activatePanel("quality"); $("#tab-quality").focus(); });
  $("#dismiss-error").addEventListener("click", clearError);
  $("#ask-button").addEventListener("click", runAsk);
  $("#ask-input").addEventListener("keydown", (event) => { if ((event.ctrlKey || event.metaKey) && event.key === "Enter") runAsk(); });
  $("#memo-button").addEventListener("click", runMemo);
  $("#cap-slider").addEventListener("input", debouncedSimulation);
  $("#lost-share-slider").addEventListener("input", debouncedSimulation);
  $("#shipping-enabled").addEventListener("change", (event) => { $("#shipping-threshold").disabled = !event.target.checked; debouncedSimulation(); });
  $("#shipping-threshold").addEventListener("input", debouncedSimulation);
  $("#sku-search").addEventListener("input", () => { window.clearTimeout(searchTimer); searchTimer = window.setTimeout(() => { state.skuPage = 1; loadSkus(); }, 220); });
  $("#sku-sort").addEventListener("change", () => { state.skuPage = 1; loadSkus(); });
  $("#sku-order").addEventListener("change", () => { state.skuPage = 1; loadSkus(); });
  $("#sku-prev").addEventListener("click", () => { state.skuPage -= 1; loadSkus(); });
  $("#sku-next").addEventListener("click", () => { state.skuPage += 1; loadSkus(); });
  $("#memo-close").addEventListener("click", () => $("#memo-dialog").close());
  $("#memo-close-bottom").addEventListener("click", () => $("#memo-dialog").close());
  $("#memo-dialog").addEventListener("close", () => state.memoReturnFocus?.focus());
  $("#memo-dialog").addEventListener("keydown", (event) => {
    if (event.key !== "Tab") return;
    const focusable = [...$("#memo-dialog").querySelectorAll('button:not([disabled]), a[href], [tabindex]:not([tabindex="-1"])')];
    if (!focusable.length) return;
    const first = focusable[0]; const last = focusable[focusable.length - 1];
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
  });
  document.querySelector(".dialog-actions a").addEventListener("click", (event) => {
    const link = event.currentTarget;
    link.href = `/api/export/memo?format=md${queryFilters() ? `&${queryFilters()}` : ""}`;
  });
}

async function init() {
  bindEvents();
  try { await loadFilterOptions(); } catch (error) { showError(error); }
  filtersFromForm(); await Promise.all([loadHealth(), loadOverview()]);
}

document.addEventListener("DOMContentLoaded", init, { once: true });
