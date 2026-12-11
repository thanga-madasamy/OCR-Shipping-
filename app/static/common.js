// Shared helpers for every page.
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

// Same icon set as templates/_icons.html.
const ICONS = {
  check: '<path d="M20 6L9 17l-5-5"/>',
  x: '<path d="M18 6L6 18M6 6l12 12"/>',
  alert: '<path d="M12 9v4M12 17h.01"/><path d="M10.3 3.9L1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/>',
  file: '<path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/><path d="M14 3v6h6"/>',
  camera: '<path d="M4 8h3l2-3h6l2 3h3a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V9a1 1 0 0 1 1-1z"/><circle cx="12" cy="13.5" r="3.5"/>',
  upload: '<path d="M12 16V4"/><path d="M7 9l5-5 5 5"/><path d="M4 16v3a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-3"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8h.01"/>',
  edit: '<path d="M4 20h4L19 9l-4-4L4 16z"/>',
  compare: '<path d="M8 3v18"/><path d="M16 3v18"/><path d="M3 8h5M3 16h5M16 8h5M16 16h5"/>',
  database: '<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5"/><path d="M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/>',
};
function icon(name, size = 18) {
  return `<svg class="icon" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[name] || ""}</svg>`;
}

let toastTimer;
function toast(message, isError = false) {
  const el = $("#toast");
  el.innerHTML = `${icon(isError ? "alert" : "check", 20)}<div>${esc(message)}</div>`;
  el.className = "toast" + (isError ? " error" : "");
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.hidden = true; }, isError ? 7000 : 4000);
}

async function api(url, options = {}) {
  const opts = { ...options };
  if (opts.json !== undefined) {
    opts.method = opts.method || "POST";
    opts.headers = { "Content-Type": "application/json" };
    opts.body = JSON.stringify(opts.json);
    delete opts.json;
  }
  let response;
  try {
    response = await fetch(url, opts);
  } catch (err) {
    throw new Error("Cannot reach the application. Is run_app.bat still running?");
  }
  let data = {};
  try { data = await response.json(); } catch (_) { /* non-JSON */ }
  if (!response.ok) throw new Error(data.error || `Request failed (${response.status})`);
  return data;
}

// Run an async action while a button shows a spinner.
async function busy(button, label, fn) {
  const original = button.innerHTML;
  button.disabled = true;
  button.innerHTML = `<span class="spinner"></span> ${esc(label)}`;
  try { return await fn(); }
  catch (err) { toast(err.message, true); }
  finally { button.disabled = false; button.innerHTML = original; }
}

function statusClass(status) {
  const s = String(status || "").toUpperCase();
  if (s === "OK" || s === "READY TO DISPATCH" || s === "APPROVED" || s === "MATCH") return "ok";
  if (s === "NOT OK" || s === "BLOCKED" || s === "MISMATCH") return "bad";
  if (s === "PENDING" || s === "—" || !s) return "neutral";
  return "warn";
}

// ---------- Master data freshness (alert the operator when it is too old) ----------
let MASTER_STATUS = null;
let masterAlertShown = false;

function applyMasterStatus(status) {
  MASTER_STATUS = status;
  const alert = $("#master-alert");
  if (alert) {
    alert.classList.toggle("hidden", !status.stale);
    $("#master-alert-text").textContent = status.message;
  }
  const side = $("#master-side");
  if (side) {
    $(".dot", side).className = `dot ${status.ok ? "ok" : "bad"}`;
    $("span:last-child", side).textContent = !status.has_data ? "No master data"
      : status.stale ? "Master data out of date" : `Master data ${Math.round(status.age_hours)} h old`;
  }
  // Became stale while the page was open: tell the operator once.
  if (status.stale && !masterAlertShown && document.visibilityState === "visible") {
    masterAlertShown = true;
    if (window.__masterWasFresh) toast(status.message, true);
  }
  if (!status.stale) { masterAlertShown = false; window.__masterWasFresh = true; }
}

async function refreshMasterStatus() {
  try { applyMasterStatus(await api("/api/master/status")); } catch (_) { /* offline: keep last state */ }
}
refreshMasterStatus();
setInterval(refreshMasterStatus, 5 * 60 * 1000);

function badge(status) {
  return `<span class="badge ${statusClass(status)}">${esc(status || "—")}</span>`;
}
