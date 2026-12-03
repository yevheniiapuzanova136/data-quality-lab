"use strict";
// Data Quality Lab browser interface. All values coming from uploaded files are
// inserted with textContent, never as HTML, so that CSV content cannot inject markup.

const MAX_FILES = 5;
const MAX_FILE_BYTES = 6 * 1024 * 1024;
const MAX_SCAN_BYTES = 20 * 1024 * 1024;
const PAGE_SIZE = 25;
const SVG_NS = "http://www.w3.org/2000/svg";

const state = { files: [], scan: null, offset: 0, total: 0 };
const $ = (id) => document.getElementById(id);

function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = String(text);
  if (className) node.className = className;
  return node;
}

function formatBytes(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
  return `${(bytes / 1024 / 1024).toFixed(2)} MiB`;
}

function formatNumber(n) { return Number(n).toLocaleString("en-GB"); }
function formatPct(v) { return v === null || v === undefined ? "n/a" : `${Number(v).toFixed(2)} %`; }

async function api(path, options) {
  const response = await fetch(path, options);
  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`;
    try {
      const body = await response.json();
      if (body.detail) detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch (_) { /* response without JSON body */ }
    throw new Error(detail);
  }
  return response.json();
}

// ---------------------------------------------------------------- upload
function setMessage(text, isError) {
  const m = $("upload-message");
  m.textContent = text || "";
  m.className = isError ? "message error" : "message";
}

function validateSelection(files) {
  if (files.length === 0) return "Select at least one CSV file.";
  if (files.length > MAX_FILES) return `A scan accepts at most ${MAX_FILES} files.`;
  let total = 0;
  for (const f of files) {
    if (!f.name.toLowerCase().endsWith(".csv")) return `${f.name}: only .csv files are accepted.`;
    if (f.size > MAX_FILE_BYTES) return `${f.name}: file exceeds the 6 MiB limit.`;
    total += f.size;
  }
  if (total > MAX_SCAN_BYTES) return "The selected files exceed the 20 MiB limit per scan.";
  return null;
}

function setFiles(fileList) {
  state.files = Array.from(fileList);
  const list = $("selected-files");
  list.replaceChildren();
  for (const f of state.files) {
    const li = el("li");
    li.append(el("span", f.name), el("span", formatBytes(f.size)));
    list.append(li);
  }
  const problem = validateSelection(state.files);
  $("scan-button").disabled = Boolean(problem);
  setMessage(state.files.length ? problem : "", Boolean(problem));
}

async function runScan(event) {
  event.preventDefault();
  const problem = validateSelection(state.files);
  if (problem) { setMessage(problem, true); return; }
  const form = new FormData();
  for (const f of state.files) form.append("files", f, f.name);
  $("scan-button").disabled = true;
  setMessage("Running checks...");
  try {
    const scan = await api("/api/scans", { method: "POST", body: form });
    setMessage(`Scan ${scan.id} completed in ${scan.duration_ms} ms.`);
    await loadHistory();
    showScan(scan);
  } catch (err) {
    setMessage(err.message, true);
  } finally {
    $("scan-button").disabled = Boolean(validateSelection(state.files));
  }
}

// ---------------------------------------------------------------- history
async function loadHistory() {
  const data = await api("/api/scans?limit=20");
  const list = $("history");
  list.replaceChildren();
  if (data.scans.length === 0) {
    list.append(el("li", "No scans yet.", "muted"));
    return;
  }
  for (const s of data.scans) {
    const li = el("li");
    li.dataset.id = s.id;
    if (state.scan && state.scan.id === s.id) li.classList.add("active");
    const title = el("div", null, "h-title");
    title.append(el("span", `Scan ${s.id}`), el("span", formatPct(s.quality_score)));
    li.append(title, el("div", `${s.created_at.replace("T", " ").replace("Z", " UTC")}`, "h-files"), el("div", s.files, "h-files"));
    li.addEventListener("click", async () => showScan(await api(`/api/scans/${s.id}`)));
    list.append(li);
  }
}

// ---------------------------------------------------------------- dashboard
function showScan(scan) {
  state.scan = scan;
  state.offset = 0;
  $("empty-state").hidden = true;
  $("dashboard").hidden = false;
  for (const li of $("history").children) li.classList.toggle("active", Number(li.dataset.id) === scan.id);

  $("scan-title").textContent = `Scan ${scan.id}`;
  $("scan-meta").textContent = `${scan.created_at.replace("T", " ").replace("Z", " UTC")} · ${scan.file_count} file(s) · processed in ${scan.duration_ms} ms`;
  $("export-csv").href = `/api/scans/${scan.id}/findings.csv`;
  $("export-pdf").href = `/api/scans/${scan.id}/report.pdf`;

  $("kpi-score").textContent = formatPct(scan.quality_score);
  $("kpi-rows").textContent = formatNumber(scan.rows_analysed);
  $("kpi-rows-note").textContent = `${formatNumber(scan.rows_failing)} with critical findings`;
  $("kpi-critical").textContent = formatNumber(scan.critical_count);
  $("kpi-warning").textContent = formatNumber(scan.warning_count);
  $("kpi-anomaly").textContent = formatNumber(scan.anomaly_count);

  renderDimensions(scan);
  renderFiles(scan);
  renderRuleFilter(scan);
  renderVolumeSelector(scan);
  loadFindings();
}

function renderDimensions(scan) {
  const box = $("dimensions");
  box.replaceChildren();
  const labels = { completeness: "Completeness", uniqueness: "Uniqueness", validity: "Validity", consistency: "Consistency" };
  for (const [key, label] of Object.entries(labels)) {
    const value = scan[key];
    const row = el("div", null, "dim-row");
    const bar = el("div", null, "dim-bar");
    const fill = el("div", null, "dim-fill");
    fill.style.width = value === null ? "0%" : `${Math.max(0, Math.min(100, value))}%`;
    bar.append(fill);
    const text = el("span", value === null ? "n/a" : formatPct(value), value === null ? "dim-value dim-na" : "dim-value");
    if (value === null && key === "consistency") text.title = "Requires events and an identifier mapping in the same scan";
    row.append(el("span", label), bar, text);
    box.append(row);
  }
}

function renderFiles(scan) {
  const body = $("files-body");
  body.replaceChildren();
  for (const f of scan.files) {
    const tr = el("tr");
    tr.append(el("td", f.file_name, "wrap"), el("td", f.dataset_type), el("td", f.inference_method),
      el("td", formatNumber(f.row_count), "num"), el("td", f.column_count, "num"), el("td", formatNumber(f.rows_failing), "num"));
    body.append(tr);
  }
}

function renderRuleFilter(scan) {
  const select = $("f-rule");
  const rules = [...new Set(scan.rule_totals.map((t) => t.rule))].sort();
  select.replaceChildren(el("option", "All rules"));
  select.firstChild.value = "";
  for (const r of rules) {
    const o = el("option", r);
    o.value = r;
    select.append(o);
  }
}

// ---------------------------------------------------------------- volume chart
function renderVolumeSelector(scan) {
  const select = $("volume-file");
  select.replaceChildren();
  const withVolume = scan.files.filter((f) => f.daily_volume.length > 0);
  $("volume-card").hidden = withVolume.length === 0;
  for (const f of withVolume) {
    const o = el("option", f.file_name);
    o.value = String(f.position);
    select.append(o);
  }
  if (withVolume.length) drawVolume(withVolume[0].daily_volume);
}

function svg(tag, attrs, text) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs || {})) node.setAttribute(k, v);
  if (text !== undefined) node.textContent = text;
  return node;
}

function drawVolume(points) {
  const box = $("volume-chart");
  box.replaceChildren();
  const W = 900, H = 240, L = 52, R = 28, T = 12, B = 30;
  const root = svg("svg", { viewBox: `0 0 ${W} ${H}`, preserveAspectRatio: "none", role: "img", "aria-label": "Daily record volume" });
  box.append(root);
  if (!points.length) { root.append(svg("text", { x: W / 2, y: H / 2, "text-anchor": "middle", class: "empty-chart" }, "No valid timestamps")); return; }
  const values = points.map((p) => p.count).concat(points.filter((p) => p.baseline !== null).map((p) => p.baseline));
  const vmax = Math.max(1, ...values) * 1.1;
  const pw = W - L - R, ph = H - T - B;
  const x = (i) => L + (points.length > 1 ? (pw * i) / (points.length - 1) : pw / 2);
  const y = (v) => T + ph - (ph * v) / vmax;
  for (let k = 0; k <= 4; k++) {
    const v = (vmax * k) / 4;
    root.append(svg("line", { x1: L, x2: L + pw, y1: y(v), y2: y(v), class: "grid" }));
    root.append(svg("text", { x: L - 6, y: y(v) + 4, "text-anchor": "end", class: "tick" }, Math.round(v).toString()));
  }
  root.append(svg("line", { x1: L, x2: L + pw, y1: T + ph, y2: T + ph, class: "axis" }));
  const step = Math.max(1, Math.ceil(points.length / 10));
  points.forEach((p, i) => {
    if (i % step === 0) root.append(svg("text", { x: x(i), y: H - 10, "text-anchor": "middle", class: "tick" }, p.day.slice(5)));
  });
  const countPath = points.map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(p.count).toFixed(1)}`).join(" ");
  root.append(svg("path", { d: countPath, class: "line-count" }));
  if (points.length === 1) {
    // A path with a single point is invisible, so a one-day file is drawn as a marker.
    const p = points[0];
    const dot = svg("circle", { cx: x(0), cy: y(p.count), r: 5, class: p.flagged ? "flag" : "point" });
    dot.append(svg("title", {}, `${p.day}: ${p.count} records`));
    root.append(dot, svg("text", { x: x(0), y: y(p.count) - 10, "text-anchor": "middle", class: "tick" },
      `${formatNumber(p.count)} records`));
    return;
  }
  let basePath = "";
  points.forEach((p, i) => {
    if (p.baseline === null) return;
    basePath += `${basePath ? "L" : "M"}${x(i).toFixed(1)},${y(p.baseline).toFixed(1)} `;
  });
  if (basePath) root.append(svg("path", { d: basePath, class: "line-base" }));
  points.forEach((p, i) => {
    if (!p.flagged) return;
    const c = svg("circle", { cx: x(i), cy: y(p.count), r: 5, class: "flag" });
    c.append(svg("title", {}, `${p.day}: ${p.count} records, median ${p.baseline} (${Math.round(p.ratio * 100)} %)`));
    root.append(c);
  });
}

// ---------------------------------------------------------------- findings
async function loadFindings() {
  if (!state.scan) return;
  const params = new URLSearchParams({ offset: state.offset, limit: PAGE_SIZE });
  const sev = $("f-severity").value, ds = $("f-dataset").value, rule = $("f-rule").value, q = $("f-search").value.trim();
  if (sev) params.set("severity", sev);
  if (ds) params.set("dataset", ds);
  if (rule) params.set("rule", rule);
  if (q) params.set("q", q);
  const data = await api(`/api/scans/${state.scan.id}/findings?${params}`);
  state.total = data.total;
  const body = $("findings-body");
  body.replaceChildren();
  if (data.items.length === 0) {
    const tr = el("tr");
    const td = el("td", "No findings match the selected filters.", "muted");
    td.colSpan = 7;
    tr.append(td);
    body.append(tr);
  }
  for (const f of data.items) {
    const tr = el("tr");
    const sevCell = el("td");
    sevCell.append(el("span", f.severity, `sev sev-${f.severity}`));
    tr.append(sevCell, el("td", f.file_name, "nowrap"), el("td", f.row_number ?? "", "num"), el("td", f.column ?? ""),
      el("td", f.rule), el("td", f.value ?? "", "value"), el("td", f.message, "wrap"));
    body.append(tr);
  }
  $("findings-count").textContent = `${formatNumber(data.total)} stored finding(s)`;
  const page = Math.floor(state.offset / PAGE_SIZE) + 1;
  const pages = Math.max(1, Math.ceil(data.total / PAGE_SIZE));
  $("page-info").textContent = `Page ${page} of ${pages}`;
  $("prev-page").disabled = state.offset === 0;
  $("next-page").disabled = state.offset + PAGE_SIZE >= data.total;
}

function resetAndLoad() { state.offset = 0; loadFindings(); }

// ---------------------------------------------------------------- wiring
document.addEventListener("DOMContentLoaded", () => {
  const input = $("file-input");
  const zone = $("dropzone");
  input.addEventListener("change", () => setFiles(input.files));
  zone.addEventListener("dragover", (e) => { e.preventDefault(); zone.classList.add("drag"); });
  zone.addEventListener("dragleave", () => zone.classList.remove("drag"));
  zone.addEventListener("drop", (e) => { e.preventDefault(); zone.classList.remove("drag"); setFiles(e.dataTransfer.files); });
  $("upload-form").addEventListener("submit", runScan);
  for (const id of ["f-severity", "f-dataset", "f-rule"]) $(id).addEventListener("change", resetAndLoad);
  let timer = null;
  $("f-search").addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(resetAndLoad, 300); });
  $("filters").addEventListener("submit", (e) => e.preventDefault());
  $("prev-page").addEventListener("click", () => { state.offset = Math.max(0, state.offset - PAGE_SIZE); loadFindings(); });
  $("next-page").addEventListener("click", () => { state.offset += PAGE_SIZE; loadFindings(); });
  $("volume-file").addEventListener("change", (e) => {
    const f = state.scan.files.find((x) => String(x.position) === e.target.value);
    if (f) drawVolume(f.daily_volume);
  });
  loadHistory().catch((err) => setMessage(err.message, true));
});
