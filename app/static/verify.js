// Operator workflow: upload operator + customer documents -> OCR -> compare the two
// documents and both against master data -> dispatch only when everything matches.
const SIDES = { internal: "Operator document", customer: "Customer document" };
let sessionId = null;
let session = null;
let masterHits = [];

function parseJSON(text, fallback) {
  try { return JSON.parse(text); } catch (_) { return fallback; }
}

function setStepEnabled(id, enabled) {
  $(id).classList.toggle("disabled", !enabled);
}

function operatorDetails() {
  return { assigned_by: $("#operator").value.trim(), shift_name: $("#shift").value, cm_number: $("#cm").value.trim() };
}

// A verification is created automatically on the first upload.
async function ensureSession(masterIds = []) {
  if (sessionId) return sessionId;
  const details = operatorDetails();
  if (!details.assigned_by) {
    $("#operator").focus();
    throw new Error("Enter the operator name first.");
  }
  localStorage.setItem("kbv-operator", details.assigned_by);
  const data = await api("/api/sessions", { json: { ...details, master_record_ids: masterIds } });
  sessionId = data.id;
  history.replaceState(null, "", `/?session=${sessionId}`);
  return sessionId;
}

// ---------- Step 2: master search ----------
async function searchMaster() {
  const q = $("#search").value.trim();
  if (!q) { toast("Type an order number, kit part number, model or material to search.", true); return; }
  const data = await api(`/api/master/lookup?q=${encodeURIComponent(q)}`);
  masterHits = data.records;
  const table = $("#master-results");
  table.classList.toggle("hidden", !masterHits.length);
  $("#search-info").textContent = masterHits.length
    ? `${data.count} record(s) found${data.count >= 100 ? " (showing first 100 — refine your search)" : ""}`
    : "No master record matches. Check the number or import the master Excel first.";
  table.tBodies[0].innerHTML = masterHits.map(r => `
    <tr>
      <td><input type="checkbox" value="${r.id}" ${masterHits.length === 1 ? "checked" : ""}></td>
      <td class="mono">${esc(r.order_number)}</td><td class="mono">${esc(r.kit_part_number)}</td>
      <td>${esc(r.model_number)}</td><td>${esc(r.expected_box_quantity)}</td>
      <td>${esc(r.batch_number)}</td><td>${esc(r.material_number)}</td>
    </tr>`).join("");
  updateStartButton();
}

function selectedMasterIds() {
  return $$("#master-results tbody input:checked").map(el => Number(el.value));
}

function updateStartButton() {
  $("#btn-start").disabled = !selectedMasterIds().length;
}

async function useSelectedMasters() {
  const ids = selectedMasterIds();
  if (!sessionId) {
    await ensureSession(ids);
  } else {
    await api(`/api/sessions/${sessionId}/masters`, { json: { master_record_ids: ids } });
  }
  await refresh();
  toast("Master record set for this verification.");
  // Re-read so box numbers are linked to the chosen kits.
  if (session.documents.length) await extract($("#btn-extract"));
}

// ---------- Load & render ----------
async function refresh() {
  session = await api(`/api/sessions/${sessionId}`);
  renderSession();
}

function renderSession() {
  const masters = session.master_records || [];
  $("#btn-new-top").classList.remove("hidden");
  $("#operator").value = session.assigned_by || $("#operator").value;
  $("#shift").value = session.shift_name || "";
  $("#cm").value = session.cm_number || "";
  $("#session-banner").classList.remove("hidden");
  $("#session-banner").innerHTML = `<b>Verification #${session.id}</b> · ${badge(session.overall_status)} · Dispatch ${badge(session.dispatch_status)}`;

  $("#master-detected").innerHTML = masters.length ? `
    <table><thead><tr><th>Order</th><th>Kit part number</th><th>Model</th><th>Expected boxes</th><th>Batch</th><th>Material</th></tr></thead>
    <tbody>${masters.map(m => `<tr><td class="mono">${esc(m.order_number)}</td><td class="mono">${esc(m.kit_part_number)}</td>
      <td>${esc(m.model_number)}</td><td>${esc(m.expected_box_quantity)}</td><td>${esc(m.batch_number)}</td>
      <td>${esc(m.material_number)}</td></tr>`).join("")}</tbody></table>
    <div class="muted" style="margin-top:4px">Wrong record? Search below and choose the right one.</div>`
    : session.boxes.length
      ? `<span style="color:var(--warn)">No master record was recognised in the documents. Search for the order below.</span>`
      : `<span class="muted">Will be detected when the documents are read.</span>`;

  for (const kind of Object.keys(SIDES)) {
    $(`#manual-kit-${kind}`).innerHTML = masters.length
      ? masters.map(m => `<option value="${esc(m.kit_part_number)}">${esc(m.kit_part_number)} (${esc(m.expected_box_quantity)} boxes)</option>`).join("")
      : `<option value="">Select the order in step 2 first</option>`;
    const doc = session.documents.find(d => d.document_type === kind);
    const manual = session.boxes.filter(b => b.document_type === kind && b.status === "manual");
    $(`#box-${kind}`).classList.toggle("has-file", Boolean(doc || manual.length));
    $(`#status-${kind}`).innerHTML = doc
      ? `✔ <b>${esc(doc.filename)}</b> · ${doc.page_count} page(s)`
      : manual.length ? `✔ Manual entry: ${manual.map(b => esc(b.original_identifier)).join(", ")}` : "No document yet.";
  }

  const has = kind => session.documents.some(d => d.document_type === kind) || session.boxes.some(b => b.document_type === kind);
  setStepEnabled("#step3", session.documents.length > 0);
  setStepEnabled("#step4", has("internal") && has("customer"));
  renderExtraction();
  renderResults();
}

function renderExtraction() {
  const out = $("#extract-output");
  if (!session.boxes.length && !session.fields.length) { out.innerHTML = ""; return; }
  out.innerHTML = Object.entries(SIDES).map(([kind, title]) => {
    const boxes = session.boxes.filter(b => b.document_type === kind);
    const docs = session.documents.filter(d => d.document_type === kind);
    const seenFields = new Set();
    const fields = session.fields.filter(f => {
      if (f.field_name === "ocr_text" || !docs.some(d => d.id === f.document_id)) return false;
      const key = `${f.field_name}|${f.normalized_value}`;
      if (seenFields.has(key)) return false;
      seenFields.add(key);
      return true;
    });
    const text = session.fields.filter(f => f.field_name === "ocr_text" && docs.some(d => d.id === f.document_id));
    const pages = docs.flatMap(d => Array.from({ length: d.page_count }, (_, i) => ({ doc: d, page: i + 1 })));
    return `<div>
      <h3 style="margin:0 0 6px;font-size:15px">${title}</h3>
      <div class="small muted">Box numbers found (${boxes.length}):</div>
      <div class="chips" style="margin:4px 0 8px">${boxes.length ? boxes.map(b =>
        `<span class="chip">${esc(b.current_box)}/${esc(b.total_boxes)}${b.kit_part_number ? " · " + esc(b.kit_part_number) : ""}</span>`).join("")
        : '<span class="small" style="color:var(--bad)">None — check the scan quality or enter the boxes manually.</span>'}</div>
      <div class="small muted">Identifiers found:</div>
      <div class="chips" style="margin:4px 0 8px">${fields.length ? fields.map(f =>
        `<span class="chip ${f.verification_status === "matched_master" ? "ok" : ""}" title="${esc(f.field_name)} · page ${f.page_number}">${esc(f.field_name.replace(/_/g, " "))}: ${esc(f.original_value)}</span>`).join("")
        : '<span class="small muted">—</span>'}</div>
      <div class="pages">${pages.map(p => `
        <div class="page-view" data-doc="${p.doc.id}" data-page="${p.page}">
          <img alt="${esc(p.doc.filename)} page ${p.page}" src="/api/documents/${p.doc.id}/preview/${p.page}">
        </div>`).join("")}</div>
      ${text.length ? `<details><summary>Show all text read by OCR (${text.length} lines)</summary>
        <div class="small mono" style="white-space:pre-wrap;max-height:220px;overflow:auto;margin-top:6px">${text.map(t =>
          `${esc(t.original_value)}  <span class="muted">(${Math.round(t.confidence * 100)}%)</span>`).join("\n")}</div></details>` : ""}
    </div>`;
  }).join("");

  // Overlay highlight rectangles once each preview knows its natural size.
  $$(".page-view", out).forEach(view => {
    const img = $("img", view);
    const draw = () => {
      const docId = Number(view.dataset.doc), page = Number(view.dataset.page);
      const rects = session.boxes
        .filter(b => b.document_id === docId && b.page_number === page)
        .map(b => parseJSON(b.bounding_box, []))
        .filter(r => r.length === 4);
      view.querySelectorAll(".hl").forEach(n => n.remove());
      for (const [x1, y1, x2, y2] of rects) {
        const el = document.createElement("div");
        el.className = "hl";
        el.style.left = `${(x1 / img.naturalWidth) * 100}%`;
        el.style.top = `${(y1 / img.naturalHeight) * 100}%`;
        el.style.width = `${((x2 - x1) / img.naturalWidth) * 100}%`;
        el.style.height = `${((y2 - y1) / img.naturalHeight) * 100}%`;
        view.appendChild(el);
      }
    };
    img.complete && img.naturalWidth ? draw() : img.addEventListener("load", draw);
    view.addEventListener("click", () => view.classList.toggle("zoomed"));
  });
}

function sideList(value) {
  const parsed = typeof value === "string" ? parseJSON(value, []) : value;
  if (Array.isArray(parsed)) return parsed.join(", ");
  if (parsed && typeof parsed === "object") {
    return Object.entries(parsed).filter(([, v]) => v && v.length)
      .map(([k, v]) => `${k === "internal" ? "Operator" : "Customer"}: ${v.join(", ")}`).join("<br>");
  }
  return "";
}

function compareBadge(status) {
  const cls = status === "MATCH" ? "ok" : status === "MISMATCH" ? "bad" : "warn";
  return `<span class="badge ${cls}">${esc(status)}</span>`;
}

function renderComparison(cmp) {
  if (!cmp) return "";
  const list = values => values && values.length ? values.map(v => `<span class="mono">${esc(v)}</span>`).join("<br>") : '<span class="muted">not found</span>';
  return `
    <h3 style="font-size:15px;margin:0 0 6px">Operator document vs customer document</h3>
    <div class="table-wrap" style="margin-bottom:16px"><table>
      <thead><tr><th style="width:170px">Check</th><th>Operator document</th><th>Customer document</th><th style="width:150px">Result</th></tr></thead>
      <tbody>
        ${cmp.fields.map(f => `<tr><td>${esc(f.label)}</td><td>${list(f.internal)}</td><td>${list(f.customer)}</td><td>${compareBadge(f.status)}</td></tr>`).join("")}
        ${cmp.boxes.map(b => `<tr><td>Boxes · <span class="mono">${esc(b.kit)}</span></td>
          <td>${list([b.internal.join(", ")].filter(Boolean))}${b.only_internal.length ? `<div class="small" style="color:var(--bad)">only here: ${esc(b.only_internal.join(", "))}</div>` : ""}</td>
          <td>${list([b.customer.join(", ")].filter(Boolean))}${b.only_customer.length ? `<div class="small" style="color:var(--bad)">only here: ${esc(b.only_customer.join(", "))}</div>` : ""}</td>
          <td>${compareBadge(b.status)}</td></tr>`).join("")}
      </tbody>
    </table></div>`;
}

function renderResults() {
  const out = $("#verify-output");
  const results = session.results || [];
  const actions = $("#dispatch-actions");
  if (!results.length || session.status !== "complete") { out.innerHTML = ""; actions.classList.add("hidden"); return; }
  const overall = session.overall_status;
  const cls = statusClass(overall);
  const message = {
    ok: "Operator document and customer document match each other and the master data. Shipment can be dispatched.",
    bad: "Do NOT dispatch. Fix the problems listed below and verify again.",
    warn: "Not enough information to approve. See the details below.",
  }[cls];
  out.innerHTML = `
    <div class="verdict ${cls}">${esc(overall)}<div class="sub">${message}
      ${session.dispatch_status !== "PENDING" ? ` · Dispatch <b>${esc(session.dispatch_status)}</b>` : ""}</div></div>
    ${renderComparison(session.comparison)}
    <h3 style="font-size:15px;margin:0 0 6px">Against master data</h3>
    <div class="table-wrap"><table>
      <thead><tr><th>Status</th><th>Order</th><th>Kit part number</th><th>Model</th><th>Expected</th>
        <th>Operator boxes</th><th>Customer boxes</th><th>Missing</th><th>Duplicate</th><th>Details</th></tr></thead>
      <tbody>${results.map(r => `<tr>
        <td>${badge(r.status)}</td><td class="mono">${esc(r.order_number)}</td><td class="mono">${esc(r.kit_part_number)}</td>
        <td>${esc(r.model_number)}</td><td>${esc(r.expected_quantity ?? "—")}</td>
        <td>${esc(r.internal_quantity)}</td><td>${esc(r.customer_quantity)}</td>
        <td class="small">${sideList(r.missing_boxes)}</td><td class="small">${sideList(r.duplicate_boxes)}</td>
        <td class="small">${esc(r.details)}</td></tr>`).join("")}</tbody>
    </table></div>`;
  actions.classList.remove("hidden");
  $("#btn-approve").disabled = overall !== "READY TO DISPATCH" || session.dispatch_status === "APPROVED";
  $("#btn-block").disabled = session.dispatch_status === "BLOCKED";
  $("#dl-xlsx").href = `/api/reports/${sessionId}/xlsx`;
  $("#dl-csv").href = `/api/reports/${sessionId}/csv`;
}

// ---------- Uploads & manual entry ----------
async function uploadDocument(kind, input) {
  const file = input.files[0];
  if (!file) return;
  const status = $(`#status-${kind}`);
  try {
    await ensureSession();
    status.innerHTML = `<span class="spinner"></span> Uploading ${esc(file.name)}…`;
    const form = new FormData();
    form.append("file", file);
    form.append("document_type", kind);
    form.append("session_id", sessionId);
    await api("/api/documents/upload", { method: "POST", body: form });
    await refresh();
    const other = kind === "internal" ? "customer" : "internal";
    toast(session.documents.some(d => d.document_type === other)
      ? 'Both documents uploaded. Press "Read both documents".'
      : `${SIDES[kind]} uploaded. Now upload the ${SIDES[other].toLowerCase()}.`);
  } catch (err) {
    toast(err.message, true);
    status.textContent = session ? status.textContent : "No document yet.";
  } finally {
    input.value = "";
  }
}

async function saveManual(kind, button) {
  await busy(button, "Saving", async () => {
    await ensureSession();
    await api(`/api/sessions/${sessionId}/boxes/manual`, {
      json: {
        document_type: kind,
        records: [{ kit_part_number: $(`#manual-kit-${kind}`).value, box_sequences: $(`#manual-seq-${kind}`).value }],
      },
    });
    toast(`Manual boxes saved for the ${SIDES[kind].toLowerCase()}.`);
    await refresh();
  });
}

// ---------- Steps 3 & 4 ----------
async function extract(button) {
  await busy(button, "Reading documents (this can take a minute)…", async () => {
    const data = await api(`/api/sessions/${sessionId}/extract`, { method: "POST" });
    const counts = Object.entries(data.boxes).map(([k, v]) => `${SIDES[k]}: ${v.length} box(es)`).join(" · ");
    const found = data.auto_detected_masters?.length
      ? ` Master found: ${data.auto_detected_masters.map(m => m.kit_part_number).join(", ")}.` : "";
    toast(`OCR finished. ${counts}.${found}`);
    await refresh();
  });
}

async function verify(button) {
  await busy(button, "Comparing…", async () => {
    await api(`/api/sessions/${sessionId}/reconcile`, { method: "POST" });
    await refresh();
    $("#step4").scrollIntoView({ behavior: "smooth" });
  });
}

async function dispatch(action, button) {
  if (action === "block" && !confirm("Block dispatch for this shipment?")) return;
  await busy(button, action === "approve" ? "Approving" : "Blocking", async () => {
    const data = await api(`/api/sessions/${sessionId}/dispatch`, { json: { action } });
    toast(`Dispatch ${data.dispatch_status}.`);
    await refresh();
  });
}

// ---------- Wire up ----------
$("#operator").value = localStorage.getItem("kbv-operator") || "";
$("#btn-search").addEventListener("click", e => busy(e.currentTarget, "Searching", searchMaster));
$("#search").addEventListener("keydown", e => { if (e.key === "Enter") busy($("#btn-search"), "Searching", searchMaster); });
$("#master-results").addEventListener("change", updateStartButton);
$("#btn-start").addEventListener("click", e => busy(e.currentTarget, "Saving", useSelectedMasters));
for (const kind of Object.keys(SIDES)) {
  $(`#file-${kind}`).addEventListener("change", e => uploadDocument(kind, e.currentTarget));
}
$$("[data-manual]").forEach(btn => btn.addEventListener("click", e => saveManual(btn.dataset.manual, e.currentTarget)));
$("#btn-extract").addEventListener("click", e => extract(e.currentTarget));
$("#btn-verify").addEventListener("click", e => verify(e.currentTarget));
$("#btn-approve").addEventListener("click", e => dispatch("approve", e.currentTarget));
$("#btn-block").addEventListener("click", e => dispatch("block", e.currentTarget));
for (const id of ["#btn-new", "#btn-new-top"]) $(id).addEventListener("click", () => { location.href = "/"; });

const fromUrl = Number(new URLSearchParams(location.search).get("session"));
if (fromUrl) {
  sessionId = fromUrl;
  refresh().catch(err => { sessionId = null; history.replaceState(null, "", "/"); toast(err.message, true); });
}
