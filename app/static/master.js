let upload = null;

async function readFile(file) {
  if (!file) return;
  const zone = $("#master-drop");
  zone.classList.add("busy");
  $("#master-file-status").innerHTML = `<span class="spinner"></span> Reading ${esc(file.name)}…`;
  try {
    const form = new FormData();
    form.append("file", file);
    upload = await api("/api/master/upload", { method: "POST", body: form });
    zone.classList.add("has-file");
    $(".dz-icon", zone).innerHTML = icon("check", 22);
    $("#master-file-status").innerHTML = `<span class="dz-file">${icon("file", 14)}<span>${esc(file.name)}</span></span><div style="margin-top:6px">${upload.row_count} rows · click or drop to choose another file</div>`;
    renderMapping();
  } catch (err) {
    toast(err.message, true);
    $("#master-file-status").innerHTML = "<b>Click to browse</b> · each row needs a kit part number and the number of boxes";
  } finally {
    zone.classList.remove("busy");
    $("#master-file").value = "";
  }
}

function renderMapping() {
  const { columns, fields, required, suggested_mapping: suggested, preview, row_count } = upload;
  $("#mapping-panel").classList.remove("hidden");
  $("#mapping-info").textContent = `${row_count} data rows found. Columns were matched automatically — check each one. Fields marked * are required.`;
  $("#mapping-fields").innerHTML = Object.entries(fields).map(([key, label]) => `
    <div class="field">
      <label for="map-${key}">${esc(label)}${required.includes(key) ? ' <span class="req">*</span>' : ""}</label>
      <select id="map-${key}" data-field="${key}">
        <option value="">— not in file —</option>
        ${columns.map(c => `<option ${suggested[key] === c ? "selected" : ""}>${esc(c)}</option>`).join("")}
      </select>
    </div>`).join("");
  $("#preview-table").tHead.innerHTML = `<tr>${columns.map(c => `<th>${esc(c)}</th>`).join("")}</tr>`;
  $("#preview-table").tBodies[0].innerHTML = preview.map(row =>
    `<tr>${columns.map(c => `<td>${esc(row[c])}</td>`).join("")}</tr>`).join("");
  $("#mapping-panel").scrollIntoView({ behavior: "smooth", block: "start" });
}

async function importRows() {
  const mapping = {};
  $$("#mapping-fields select").forEach(sel => { if (sel.value) mapping[sel.dataset.field] = sel.value; });
  const missing = upload.required.filter(f => !mapping[f]).map(f => upload.fields[f]);
  if (missing.length) { toast(`Choose a column for: ${missing.join(", ")}`, true); return; }
  const data = await api("/api/master/import", { json: { upload_path: upload.upload_path, mapping } });
  toast(`Imported ${data.imported} rows (${data.duplicates} existing records updated).`);
  setTimeout(() => location.reload(), 900);
}

async function deleteRow(id, button) {
  if (!confirm("Delete this master record?")) return;
  await busy(button, "", async () => {
    await api(`/api/master/${id}/delete`, { method: "POST" });
    button.closest("tr").remove();
    toast("Master record deleted.");
  });
}

// ---------- Freshness settings ----------
async function saveSettings() {
  const data = await api("/api/master/settings", {
    json: { auto_file: $("#auto-file").value.trim(), max_age_hours: $("#max-age").value.trim() },
  });
  applyMasterStatus(data.status);
  toast(data.sync ? `Settings saved. ${data.sync.message}` : "Settings saved. Automatic refresh is off.");
  setTimeout(() => location.reload(), 1200);
}

async function syncNow() {
  const data = await api("/api/master/sync", { method: "POST" });
  applyMasterStatus(data.status_detail);
  toast(data.message);
  setTimeout(() => location.reload(), 1200);
}

$("#btn-save-settings").addEventListener("click", e => busy(e.currentTarget, "Saving", saveSettings));
$("#btn-sync-now").addEventListener("click", e => busy(e.currentTarget, "Importing", syncNow));

const drop = $("#master-drop");
$("#master-file").addEventListener("change", e => readFile(e.currentTarget.files[0]));
drop.addEventListener("dragover", e => { e.preventDefault(); drop.classList.add("dragover"); });
drop.addEventListener("dragleave", () => drop.classList.remove("dragover"));
drop.addEventListener("drop", e => { e.preventDefault(); drop.classList.remove("dragover"); readFile(e.dataTransfer.files[0]); });
$("#btn-import").addEventListener("click", e => busy(e.currentTarget, "Importing", importRows));
$("#master-table")?.addEventListener("click", e => {
  const btn = e.target.closest("[data-delete]");
  if (btn) deleteRow(btn.dataset.delete, btn);
});
$("#filter").addEventListener("input", e => {
  const q = e.target.value.trim().toLowerCase();
  $$("#master-table tbody tr[data-id]").forEach(tr => {
    tr.classList.toggle("hidden", Boolean(q) && !tr.textContent.toLowerCase().includes(q));
  });
});
