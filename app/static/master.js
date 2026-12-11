let upload = null;

async function readFile() {
  const file = $("#master-file").files[0];
  if (!file) { toast("Choose the master Excel file first.", true); return; }
  const form = new FormData();
  form.append("file", file);
  upload = await api("/api/master/upload", { method: "POST", body: form });
  renderMapping();
}

function renderMapping() {
  const { columns, fields, required, suggested_mapping: suggested, preview, row_count } = upload;
  $("#mapping-panel").classList.remove("hidden");
  $("#mapping-info").textContent = `${row_count} data rows found. Columns were matched automatically where possible — check each one. Fields marked * are required.`;
  $("#mapping-fields").innerHTML = Object.entries(fields).map(([key, label]) => `
    <div>
      <label for="map-${key}">${esc(label)}${required.includes(key) ? " *" : ""}</label>
      <select id="map-${key}" data-field="${key}">
        <option value="">— not in file —</option>
        ${columns.map(c => `<option ${suggested[key] === c ? "selected" : ""}>${esc(c)}</option>`).join("")}
      </select>
    </div>`).join("");
  $("#preview-table").tHead.innerHTML = `<tr>${columns.map(c => `<th>${esc(c)}</th>`).join("")}</tr>`;
  $("#preview-table").tBodies[0].innerHTML = preview.map(row =>
    `<tr>${columns.map(c => `<td>${esc(row[c])}</td>`).join("")}</tr>`).join("");
  $("#mapping-panel").scrollIntoView({ behavior: "smooth" });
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

$("#btn-upload").addEventListener("click", e => busy(e.currentTarget, "Reading", readFile));
$("#btn-import").addEventListener("click", e => busy(e.currentTarget, "Importing", importRows));
$("#master-table").addEventListener("click", e => {
  const btn = e.target.closest("[data-delete]");
  if (btn) deleteRow(btn.dataset.delete, btn);
});
$("#filter").addEventListener("input", e => {
  const q = e.target.value.trim().toLowerCase();
  $$("#master-table tbody tr[data-id]").forEach(tr => {
    tr.classList.toggle("hidden", q && !tr.textContent.toLowerCase().includes(q));
  });
});
