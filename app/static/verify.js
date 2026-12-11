// Operator workflow: upload operator + customer documents -> OCR -> compare the two
// documents and both against master data -> dispatch only when everything matches.
const SIDES = { internal: "Operator document", customer: "Customer document" };
let sessionId = null;
let session = null;
let masterHits = [];

function parseJSON(text, fallback) {
  try { return JSON.parse(text); } catch (_) { return fallback; }
}

function lock(id, locked) {
  $(id).classList.toggle("is-locked", locked);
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
  await refreshMasterStatus();
  if (MASTER_STATUS?.stale) toast(`Warning: ${MASTER_STATUS.message}`, true);
  const data = await api("/api/sessions", { json: { ...details, master_record_ids: masterIds } });
  sessionId = data.id;
  history.replaceState(null, "", `/?session=${sessionId}`);
  return sessionId;
}

// ---------- Stepper ----------
function updateStepper() {
  const s = session;
  const has = kind => s && (s.documents.some(d => d.document_type === kind) || s.boxes.some(b => b.document_type === kind));
  const done = {
    1: Boolean(s && has("internal") && has("customer")),
    2: Boolean(s && s.master_records && s.master_records.length),
    3: Boolean(s && s.boxes.length),
    4: Boolean(s && s.status === "complete" && s.results.length),
  };
  const active = [1, 3, 4].find(n => !done[n]) || 4;
  $$(".stepper a").forEach(a => {
    const n = Number(a.dataset.step);
    a.classList.toggle("done", done[n]);
    a.classList.toggle("active", n === active && !done[n]);
    $(".step-num", a).innerHTML = done[n] ? icon("check", 14) : String(n);
  });
  for (const [id, n] of [["#step-docs", 1], ["#step-master", 2], ["#step3", 3], ["#step4", 4]]) {
    const num = $(`${id} .card-head .step-num`);
    num.classList.toggle("done", done[n]);
    num.innerHTML = done[n] ? icon("check", 14) : String(n);
  }
}

// ---------- Step 2: master search ----------
async function searchMaster() {
  const q = $("#search").value.trim();
  if (!q) { toast("Type an order number, kit part number, model or material to search.", true); return; }
  const data = await api(`/api/master/lookup?q=${encodeURIComponent(q)}`);
  masterHits = data.records;
  $("#master-results-wrap").classList.toggle("hidden", !masterHits.length);
  $("#search-info").textContent = masterHits.length
    ? `${data.count} record(s) found${data.count >= 100 ? " — showing the first 100, refine your search" : ""}`
    : "No master record matches. Check the number or import the master Excel first.";
  $("#master-results").tBodies[0].innerHTML = masterHits.map(r => `
    <tr>
      <td><input type="checkbox" value="${r.id}" ${masterHits.length === 1 ? "checked" : ""} aria-label="Select ${esc(r.kit_part_number)}"></td>
      <td class="mono">${esc(r.order_number)}</td><td class="mono"><b>${esc(r.kit_part_number)}</b></td>
      <td>${esc(r.model_number)}</td><td>${esc(r.expected_box_quantity)}</td>
      <td>${esc(r.batch_number)}</td><td>${esc(r.material_number)}</td>
    </tr>`).join("");
  updateStartButton();
}

function selectedMasterIds() {
  return $$("#master-results tbody input:checked").map(el => Number(el.value));
}

function updateStartButton() {
  $$("#master-results tbody tr").forEach(tr => tr.classList.toggle("selected", $("input", tr).checked));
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
  if (session.documents.length) await extract($("#btn-extract"));  // re-link boxes to the chosen kits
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
  const banner = $("#session-banner");
  banner.classList.remove("hidden");
  banner.innerHTML = `
    <b>Verification #${session.id}</b>
    <div class="meta">
      <span>Operator <b>${esc(session.assigned_by || "—")}</b></span>
      ${session.shift_name ? `<span>Shift <b>${esc(session.shift_name)}</b></span>` : ""}
      ${session.cm_number ? `<span>CM <b>${esc(session.cm_number)}</b></span>` : ""}
      <span>Started <b>${esc((session.created_at || "").slice(0, 16))}</b></span>
    </div>
    <span class="spacer"></span>
    ${badge(session.overall_status)} <span class="small muted">Dispatch</span> ${badge(session.dispatch_status)}`;

  $("#master-detected").innerHTML = masters.length ? `
    <div class="table-wrap"><table><thead><tr><th>Order</th><th>Kit part number</th><th>Model</th><th>Expected boxes</th><th>Batch</th><th>Material</th></tr></thead>
    <tbody>${masters.map(m => `<tr><td class="mono">${esc(m.order_number)}</td><td class="mono"><b>${esc(m.kit_part_number)}</b></td>
      <td>${esc(m.model_number)}</td><td><b>${esc(m.expected_box_quantity)}</b></td><td>${esc(m.batch_number)}</td>
      <td>${esc(m.material_number)}</td></tr>`).join("")}</tbody></table></div>
    <div class="small muted" style="margin-top:8px">Wrong record? Search below and choose the right one.</div>`
    : session.boxes.length
      ? `<div class="inline-alert warn">${icon("alert", 16)}<div>No master record was recognised in the documents. Search for the order below.</div></div>`
      : `<div class="inline-alert info">${icon("info", 16)}<div>The master record will be detected when the documents are read.</div></div>`;

  for (const kind of Object.keys(SIDES)) {
    $(`#manual-kit-${kind}`).innerHTML = masters.length
      ? masters.map(m => `<option value="${esc(m.kit_part_number)}">${esc(m.kit_part_number)} (${esc(m.expected_box_quantity)} boxes)</option>`).join("")
      : `<option value="">Select the order in step 2 first</option>`;
    const doc = session.documents.find(d => d.document_type === kind);
    const manual = session.boxes.filter(b => b.document_type === kind && b.status === "manual");
    const zone = $(`#box-${kind}`);
    zone.classList.toggle("has-file", Boolean(doc || manual.length));
    $(".dz-icon", zone).innerHTML = icon(doc || manual.length ? "check" : "upload", 22);
    $(`#status-${kind}`).innerHTML = doc
      ? `<span class="dz-file">${icon("file", 14)}<span>${esc(doc.filename)}</span></span><div style="margin-top:6px">${doc.page_count} page(s) · click or drop to replace</div>`
      : manual.length
        ? `<span class="dz-file">${icon("edit", 14)}<span>Manual: ${manual.map(b => esc(b.original_identifier)).join(", ")}</span></span>`
        : `<b>Click to browse</b> or drag a file here · PDF, JPG, PNG, TIFF`;
  }

  const has = kind => session.documents.some(d => d.document_type === kind) || session.boxes.some(b => b.document_type === kind);
  lock("#step3", session.documents.length === 0);
  lock("#step4", !(has("internal") && has("customer")));
  renderExtraction();
  renderResults();
  updateStepper();
}

function renderExtraction() {
  const out = $("#extract-output");
  const any = session.boxes.length || session.fields.length;
  $("#extract-empty").classList.toggle("hidden", Boolean(any));
  if (!any) { out.innerHTML = ""; return; }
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
    return `<div class="ocr-col">
      <div class="ocr-col-head"><h3>${title}</h3>${boxes.length ? `<span class="badge ok">${boxes.length} box(es)</span>` : `<span class="badge bad">No boxes</span>`}</div>
      <div class="ocr-col-body">
        <div><div class="kv-label">Box numbers</div>
          <div class="chips">${boxes.length ? boxes.map(b => `<span class="chip">${esc(b.current_box)}/${esc(b.total_boxes)}</span>`).join("")
            : `<div class="inline-alert bad">${icon("alert", 16)}<div>No box numbers found. Rescan, or enter them manually in step 1.</div></div>`}</div></div>
        <div><div class="kv-label">Identifiers</div>
          <div class="chips">${fields.length ? fields.map(f =>
            `<span class="chip ${f.verification_status === "matched_master" ? "ok" : ""}" title="page ${f.page_number}"><span class="chip-label">${esc(f.field_name.replace(/_number$/, "").replace(/_/g, " "))}</span>${esc(f.original_value)}</span>`).join("")
            : '<span class="small subtle">None found</span>'}</div></div>
        ${pages.length ? `<div><div class="kv-label">Pages · click to enlarge</div><div class="pages">${pages.map(p => `
          <div class="page-view" data-doc="${p.doc.id}" data-page="${p.page}">
            <img alt="${esc(p.doc.filename)} page ${p.page}" src="/api/documents/${p.doc.id}/preview/${p.page}"><span class="page-no">${p.page}</span>
          </div>`).join("")}</div></div>` : ""}
        ${text.length ? `<details class="manual"><summary>${icon("file", 14)} All text read by OCR (${text.length} lines)</summary>
          <div class="ocr-text">${text.map(t => `${esc(t.original_value)}  <span class="subtle">${Math.round(t.confidence * 100)}%</span>`).join("\n")}</div></details>` : ""}
      </div>
    </div>`;
  }).join("");

  // Outline detected box numbers on each page once the preview knows its size.
  $$(".page-view", out).forEach(view => {
    const img = $("img", view);
    const draw = () => {
      const docId = Number(view.dataset.doc), page = Number(view.dataset.page);
      view.querySelectorAll(".hl").forEach(n => n.remove());
      session.boxes
        .filter(b => b.document_id === docId && b.page_number === page)
        .map(b => parseJSON(b.bounding_box, []))
        .filter(r => r.length === 4)
        .forEach(([x1, y1, x2, y2]) => {
          const el = document.createElement("div");
          el.className = "hl";
          el.style.left = `${(x1 / img.naturalWidth) * 100}%`;
          el.style.top = `${(y1 / img.naturalHeight) * 100}%`;
          el.style.width = `${((x2 - x1) / img.naturalWidth) * 100}%`;
          el.style.height = `${((y2 - y1) / img.naturalHeight) * 100}%`;
          view.appendChild(el);
        });
    };
    img.complete && img.naturalWidth ? draw() : img.addEventListener("load", draw);
    view.addEventListener("click", () => view.classList.toggle("zoomed"));
  });
}

function sideList(value) {
  const parsed = typeof value === "string" ? parseJSON(value, []) : value;
  if (Array.isArray(parsed)) return esc(parsed.join(", "));
  if (parsed && typeof parsed === "object") {
    return Object.entries(parsed).filter(([, v]) => v && v.length)
      .map(([k, v]) => `${k === "internal" ? "Operator" : "Customer"}: ${esc(v.join(", "))}`).join("<br>");
  }
  return "";
}

function cmpStatus(status) {
  const cls = status === "MATCH" ? "ok" : status === "MISMATCH" ? "bad" : "warn";
  const ico = cls === "ok" ? "check" : cls === "bad" ? "x" : "info";
  const label = { MATCH: "Match", MISMATCH: "Mismatch", "ONLY ON LABEL": "Only on operator doc", "ONLY ON CUSTOMER DOC": "Only on customer doc" }[status] || status;
  return `<span class="cmp-status ${cls}">${icon(ico, 16)} ${esc(label)}</span>`;
}

function renderComparison(cmp) {
  if (!cmp) return "";
  const vals = values => values && values.length ? values.map(v => `<span class="mono">${esc(v)}</span>`).join("<br>") : '<span class="subtle">not found</span>';
  const rows = [
    ...cmp.fields.map(f => `<tr><td><b>${esc(f.label)}</b></td><td>${vals(f.internal)}</td><td>${vals(f.customer)}</td><td>${cmpStatus(f.status)}</td></tr>`),
    ...cmp.boxes.map(b => `<tr><td><b>Boxes</b><div class="small muted mono">${esc(b.kit)}</div></td>
      <td><span class="mono">${esc(b.internal.join(", ")) || '<span class="subtle">none</span>'}</span>${b.only_internal.length ? `<div class="only-here">Only here: ${esc(b.only_internal.join(", "))}</div>` : ""}</td>
      <td><span class="mono">${esc(b.customer.join(", ")) || '<span class="subtle">none</span>'}</span>${b.only_customer.length ? `<div class="only-here">Only here: ${esc(b.only_customer.join(", "))}</div>` : ""}</td>
      <td>${cmpStatus(b.status)}</td></tr>`),
  ];
  return `
    <div class="section-title">${icon("compare", 16)} Operator document vs customer document</div>
    <div class="table-wrap" style="margin-bottom:24px"><table>
      <thead><tr><th style="width:180px">Check</th><th>Operator document</th><th>Customer document</th><th style="width:200px">Result</th></tr></thead>
      <tbody>${rows.join("")}</tbody>
    </table></div>`;
}

function renderResults() {
  const out = $("#verify-output");
  const results = session.results || [];
  const actions = $("#dispatch-actions");
  const ready = results.length && session.status === "complete";
  $("#verify-empty").classList.toggle("hidden", Boolean(ready));
  if (!ready) { out.innerHTML = ""; actions.classList.add("hidden"); return; }
  const overall = session.overall_status;
  const cls = statusClass(overall);
  const text = {
    ok: "Operator document and customer document match each other and the master data. The shipment can be dispatched.",
    bad: "Do not dispatch. Fix the problems listed below, then read and verify again.",
    warn: "Not enough information to approve dispatch. See the details below.",
  }[cls];
  const dispatchNote = session.dispatch_status !== "PENDING"
    ? `<div style="margin-top:8px">${badge(session.dispatch_status)}</div>` : "";
  out.innerHTML = `
    <div class="verdict ${cls}">
      <div class="v-icon">${icon(cls === "ok" ? "check" : cls === "bad" ? "x" : "alert", 32)}</div>
      <div><div class="v-title">${esc(overall)}</div><div class="v-text">${text}</div>${dispatchNote}</div>
    </div>
    ${MASTER_STATUS?.stale ? `<div class="inline-alert bad" style="margin:-8px 0 24px">${icon("alert", 16)}<div><b>Checked against out-of-date master data.</b> ${esc(MASTER_STATUS.message)} Ask the supervisor before approving dispatch.</div></div>` : ""}
    ${renderComparison(session.comparison)}
    <div class="section-title">${icon("database", 16)} Against master data</div>
    <div class="table-wrap"><table>
      <thead><tr><th>Status</th><th>Order</th><th>Kit part number</th><th>Expected</th>
        <th>Operator</th><th>Customer</th><th>Missing</th><th>Duplicate</th><th>Details</th></tr></thead>
      <tbody>${results.map(r => `<tr>
        <td>${badge(r.status)}</td><td class="mono">${esc(r.order_number)}</td><td class="mono"><b>${esc(r.kit_part_number)}</b></td>
        <td>${esc(r.expected_quantity ?? "—")}</td>
        <td>${esc(r.internal_quantity)}</td><td>${esc(r.customer_quantity)}</td>
        <td class="small">${sideList(r.missing_boxes)}</td><td class="small">${sideList(r.duplicate_boxes)}</td>
        <td class="small">${esc(r.details)}</td></tr>`).join("")}</tbody>
    </table></div>`;
  actions.classList.remove("hidden");
  $("#btn-approve").disabled = overall !== "READY TO DISPATCH" || session.dispatch_status === "APPROVED";
  $("#btn-approve").title = overall === "READY TO DISPATCH" ? "" : "Only possible when the result is READY TO DISPATCH";
  $("#btn-block").disabled = session.dispatch_status === "BLOCKED";
  $("#dl-xlsx").href = `/api/reports/${sessionId}/xlsx`;
  $("#dl-csv").href = `/api/reports/${sessionId}/csv`;
}

// ---------- Uploads & manual entry ----------
async function uploadFile(kind, fileOrFiles) {
  const files = Array.from(fileOrFiles instanceof File ? [fileOrFiles] : fileOrFiles || []);
  if (!files.length) return false;
  const zone = $(`#box-${kind}`);
  const status = $(`#status-${kind}`);
  const before = status.innerHTML;
  try {
    await ensureSession();
    zone.classList.add("busy");
    status.innerHTML = `<span class="spinner"></span> Uploading ${files.length > 1 ? `${files.length} pages` : esc(files[0].name)}…`;
    const form = new FormData();
    files.forEach((f, i) => form.append("file", f, f.name || `page_${i + 1}.jpg`));
    form.append("document_type", kind);
    form.append("session_id", sessionId);
    await api("/api/documents/upload", { method: "POST", body: form });
    await refresh();
    const other = kind === "internal" ? "customer" : "internal";
    toast(session.documents.some(d => d.document_type === other)
      ? "Both documents uploaded. Now press Read both documents."
      : `${SIDES[kind]} uploaded. Now add the ${SIDES[other].toLowerCase()}.`);
    return true;
  } catch (err) {
    toast(err.message, true);
    status.innerHTML = before;
    return false;
  } finally {
    zone.classList.remove("busy");
    $(`#file-${kind}`).value = "";
  }
}

// ---------- Camera scan (phone / iPad): collect pages, then upload as one document ----------
const scans = { internal: [], customer: [] };

function renderTray(kind) {
  const pages = scans[kind];
  $(`#tray-${kind}`).classList.toggle("hidden", pages.length === 0);
  $(`#tray-count-${kind}`).textContent = `${pages.length} page${pages.length === 1 ? "" : "s"} scanned`;
  $(`#thumbs-${kind}`).innerHTML = pages.map((p, i) => `
    <figure class="scan-thumb">
      <img src="${p.url}" alt="Scanned page ${i + 1}">
      <figcaption>Page ${i + 1}</figcaption>
      <button class="scan-remove" data-kind="${kind}" data-index="${i}" aria-label="Remove page ${i + 1}">${icon("x", 14)}</button>
    </figure>`).join("");
}

function addScan(kind, input) {
  for (const file of input.files) {
    const name = `${kind}_page_${scans[kind].length + 1}.jpg`;
    scans[kind].push({ file: new File([file], file.name && file.name !== "image.jpg" ? file.name : name, { type: file.type || "image/jpeg" }),
                       url: URL.createObjectURL(file) });
  }
  input.value = "";
  renderTray(kind);
  if (scans[kind].length) toast(`Page ${scans[kind].length} added. Add the next page or press Use these pages.`);
}

function clearScans(kind) {
  scans[kind].forEach(p => URL.revokeObjectURL(p.url));
  scans[kind] = [];
  renderTray(kind);
}

async function uploadScans(kind, button) {
  if (!scans[kind].length) return;
  await busy(button, "Uploading", async () => {
    if (await uploadFile(kind, scans[kind].map(p => p.file))) clearScans(kind);
  });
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
  const pages = session ? session.documents.reduce((n, d) => n + d.page_count, 0) : 0;
  $("#extract-busy-text").textContent = `${pages} page(s) · about ${Math.max(5, pages * 3)} seconds. Please wait.`;
  $("#extract-busy").classList.remove("hidden");
  $("#extract-empty").classList.add("hidden");
  try {
    await busy(button, "Reading…", async () => {
      const data = await api(`/api/sessions/${sessionId}/extract`, { method: "POST" });
      const counts = Object.entries(data.boxes).map(([k, v]) => `${SIDES[k]}: ${v.length} box(es)`).join(" · ");
      const found = data.auto_detected_masters?.length
        ? ` Master found: ${data.auto_detected_masters.map(m => m.kit_part_number).join(", ")}.` : "";
      toast(`Reading finished. ${counts}.${found}`);
      await refresh();
    });
  } finally {
    $("#extract-busy").classList.add("hidden");
    if (session) renderExtraction();
  }
}

async function verify(button) {
  await busy(button, "Comparing…", async () => {
    await api(`/api/sessions/${sessionId}/reconcile`, { method: "POST" });
    await refresh();
    $("#step4").scrollIntoView({ behavior: "smooth", block: "start" });
  });
}

async function dispatch(action, button) {
  if (action === "block" && !confirm("Block dispatch for this shipment?")) return;
  await busy(button, action === "approve" ? "Approving…" : "Blocking…", async () => {
    const data = await api(`/api/sessions/${sessionId}/dispatch`, { json: { action } });
    toast(`Dispatch ${data.dispatch_status.toLowerCase()}.`);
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
  const zone = $(`#box-${kind}`);
  $(`#file-${kind}`).addEventListener("change", e => uploadFile(kind, e.currentTarget.files));
  zone.addEventListener("dragover", e => { e.preventDefault(); zone.classList.add("dragover"); });
  zone.addEventListener("dragleave", () => zone.classList.remove("dragover"));
  zone.addEventListener("drop", e => {
    e.preventDefault();
    zone.classList.remove("dragover");
    uploadFile(kind, e.dataTransfer.files);
  });
  $(`#cam-${kind}`).addEventListener("change", e => addScan(kind, e.currentTarget));
  $(`#thumbs-${kind}`).addEventListener("click", e => {
    const btn = e.target.closest(".scan-remove");
    if (!btn) return;
    const [removed] = scans[kind].splice(Number(btn.dataset.index), 1);
    URL.revokeObjectURL(removed.url);
    renderTray(kind);
  });
}
$$("[data-scan-upload]").forEach(btn => btn.addEventListener("click", e => uploadScans(btn.dataset.scanUpload, e.currentTarget)));
$$("[data-scan-clear]").forEach(btn => btn.addEventListener("click", () => clearScans(btn.dataset.scanClear)));
$$("[data-manual]").forEach(btn => btn.addEventListener("click", e => saveManual(btn.dataset.manual, e.currentTarget)));
$("#btn-extract").addEventListener("click", e => extract(e.currentTarget));
$("#btn-verify").addEventListener("click", e => verify(e.currentTarget));
$("#btn-approve").addEventListener("click", e => dispatch("approve", e.currentTarget));
$("#btn-block").addEventListener("click", e => dispatch("block", e.currentTarget));
for (const id of ["#btn-new", "#btn-new-top"]) $(id).addEventListener("click", () => { location.href = "/"; });
updateStepper();

const fromUrl = Number(new URLSearchParams(location.search).get("session"));
if (fromUrl) {
  sessionId = fromUrl;
  refresh().catch(err => { sessionId = null; history.replaceState(null, "", "/"); toast(err.message, true); });
}
