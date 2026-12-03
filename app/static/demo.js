"use strict";
// Event ingestion demo: builds analytics events in the browser, sends them to
// POST /api/events as a tracking script would, and shows the validation result.

const $ = (id) => document.getElementById(id);
const STATUS_LABEL = { accepted: "Accepted", accepted_with_warnings: "Accepted with warnings", rejected: "Rejected" };
let counter = 0;
let lastBatch = null;

function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = String(text); // values are always text, never HTML
  if (className) node.className = className;
  return node;
}

function nextId() {
  counter += 1;
  const stamp = Date.now().toString(36).toUpperCase();
  return `EVT-${stamp}-${counter}`;
}

function nowIso(offsetMinutes = 0) {
  return new Date(Date.now() + offsetMinutes * 60000).toISOString().replace(/\.\d{3}Z$/, "Z");
}

const TYPES = ["page_view", "purchase", "product_view", "sign_up", "purchase"];

function validEvent(i) {
  const type = TYPES[i % TYPES.length];
  const event = { event_id: nextId(), event_type: type, user_id: `U-${500 + i}`, timestamp: nowIso(-i) };
  if (type !== "sign_up") event.object_id = `OBJ-00${(i % 8) + 1}`;
  if (type === "purchase") event.value = Math.round((35 + Math.random() * 30) * 100) / 100;
  return event;
}

function invalidEvents() {
  const dup = nextId();
  return [
    { event_id: dup, event_type: "page_view", user_id: "U-601", timestamp: nowIso() },
    { event_id: dup, event_type: "page_view", user_id: "U-602", timestamp: nowIso() },              // duplicate event_id
    { event_id: nextId(), event_type: "purchase", user_id: "", timestamp: nowIso(), value: 20 },    // missing user_id
    { event_id: nextId(), event_type: "page_view", user_id: "U-604", timestamp: "2026-09-31T10:00:00Z" }, // impossible date
    { event_id: nextId(), event_type: "purchase", user_id: "U-605", timestamp: nowIso(), value: "24,50" }, // decimal comma
    { event_id: nextId(), event_type: "page_view", user_id: " U-606", timestamp: nowIso(120), campaign: "autumn" }, // warnings only
  ];
}

function buildScenario(name) {
  if (name === "valid") return Array.from({ length: 5 }, (_, i) => validEvent(i));
  if (name === "invalid") return invalidEvents();
  if (name === "mixed") return [validEvent(0), validEvent(4), ...invalidEvents().slice(2, 5), validEvent(2), validEvent(4), validEvent(1)];
  if (name === "outlier") return [{ event_id: nextId(), event_type: "purchase", user_id: "U-777", timestamp: nowIso(), object_id: "OBJ-004", value: 9800 }];
  if (name === "resend") return lastBatch;
  return [];
}

async function send(payload, label) {
  const message = $("send-message");
  message.className = "message";
  message.textContent = "Sending…";
  const body = typeof payload === "string" ? payload : JSON.stringify(payload);
  try {
    const response = await fetch("/api/events", { method: "POST", headers: { "Content-Type": "application/json" }, body });
    const data = await response.json();
    if (!response.ok) {
      message.className = "message error";
      message.textContent = `HTTP ${response.status}: ${data.detail}`;
      return;
    }
    if (typeof payload !== "string") lastBatch = payload;
    message.textContent = `${label}: request ${data.request} answered with HTTP ${response.status}.`;
    showResult(body, data);
    loadTotals();
  } catch (err) {
    message.className = "message error";
    message.textContent = `Request failed: ${err.message}`;
  }
}

function pretty(text) {
  try { return JSON.stringify(JSON.parse(text), null, 2); } catch { return text; }
}

function showResult(requestBody, data) {
  $("empty-result").hidden = true;
  $("result").hidden = false;
  $("r-score").textContent = `${data.quality_score.toFixed(2)} %`;
  $("r-received").textContent = data.received;
  $("r-request").textContent = `request ${data.request}`;
  $("r-accepted").textContent = data.accepted;
  const withWarnings = data.results.filter((r) => r.status === "accepted_with_warnings").length;
  $("r-warn").textContent = `${withWarnings} with warnings`;
  $("r-rejected").textContent = data.rejected;
  $("r-anomaly").textContent = data.counts.anomaly;
  const dims = Object.entries(data.dimensions).filter(([, v]) => v !== null).map(([k, v]) => `${k} ${v} %`);
  $("r-dims").textContent = dims.join(" · ");

  const rows = $("r-rows");
  rows.replaceChildren();
  for (const r of data.results) {
    const tr = document.createElement("tr");
    tr.append(el("td", r.index + 1), el("td", r.event_id ?? "—", "mono"), el("td", r.event_type ?? "—"));
    const status = el("td");
    status.append(el("span", STATUS_LABEL[r.status], `status status-${r.status}`));
    tr.append(status);
    const findings = el("td");
    if (!r.findings.length) findings.append(el("span", "All checks passed", "muted"));
    for (const f of r.findings) {
      const line = el("div", null, "finding-line");
      line.append(el("span", f.severity, `sev sev-${f.severity}`), el("span", ` ${f.rule}: `, "mono"), el("span", f.message));
      findings.append(line);
    }
    tr.append(findings);
    rows.append(tr);
  }
  $("r-request-json").textContent = pretty(requestBody);
  $("r-response-json").textContent = JSON.stringify(data, null, 2);
}

async function loadTotals() {
  const response = await fetch("/api/events?limit=1");
  const t = await response.json();
  const dl = $("totals");
  dl.replaceChildren();
  const items = [
    ["Requests", t.requests],
    ["Events received", t.received],
    ["Accepted", `${t.accepted} (${t.accepted_with_warnings} with warnings)`],
    ["Rejected", t.rejected],
    ["Quality score", t.quality_score === null ? "–" : `${t.quality_score.toFixed(2)} %`],
    ["Anomaly flags", t.counts.anomaly],
  ];
  for (const [k, v] of items) dl.append(el("dt", k), el("dd", v));
  const rules = Object.entries(t.findings_by_rule);
  if (rules.length) {
    dl.append(el("dt", "Findings by rule"), el("dd", rules.map(([r, n]) => `${r} ${n}`).join(", ")));
  }
}

document.addEventListener("DOMContentLoaded", () => {
  for (const button of document.querySelectorAll("[data-scenario]")) {
    button.addEventListener("click", () => {
      const name = button.dataset.scenario;
      const payload = buildScenario(name);
      if (!payload) {
        $("send-message").textContent = "No batch has been sent yet.";
        return;
      }
      send(payload, button.textContent);
    });
  }
  $("send-custom").addEventListener("click", () => send($("custom-json").value, "Custom JSON"));
  $("reset").addEventListener("click", async () => {
    await fetch("/api/events", { method: "DELETE" });
    $("send-message").textContent = "History of received events deleted.";
    loadTotals();
  });
  $("custom-json").value = JSON.stringify(
    { event_id: "EVT-CUSTOM-1", event_type: "purchase", user_id: "U-900", timestamp: nowIso(), object_id: "OBJ-002", value: 59.9 },
    null, 2);
  loadTotals();
});
