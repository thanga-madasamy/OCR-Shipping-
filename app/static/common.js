// Shared helpers for every page.
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

let toastTimer;
function toast(message, isError = false) {
  const el = $("#toast");
  el.textContent = message;
  el.className = "toast" + (isError ? " error" : "");
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.hidden = true; }, isError ? 7000 : 3500);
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
    throw new Error("Cannot reach the server. Is the application running?");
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
  if (s === "OK" || s === "READY TO DISPATCH" || s === "APPROVED") return "ok";
  if (s === "NOT OK" || s === "BLOCKED") return "bad";
  return "warn";
}

function badge(status) {
  return `<span class="badge ${statusClass(status)}">${esc(status || "—")}</span>`;
}
