function applyFilters() {
  const q = $("#f-search").value.trim().toLowerCase();
  const date = $("#f-date").value;
  const result = $("#f-result").value;
  const method = $("#f-method").value;
  let shown = 0;
  $$("#history tbody tr[data-date]").forEach(tr => {
    const show = (!q || tr.textContent.toLowerCase().includes(q))
      && (!date || tr.dataset.date === date)
      && (!result || tr.dataset.result === result)
      && (!method || tr.dataset.method === method);
    tr.classList.toggle("hidden", !show);
    if (show) shown++;
  });
  $("#no-match")?.classList.toggle("hidden", shown > 0);
  const params = new URLSearchParams({ search: $("#f-search").value, date, result, method }).toString();
  $("#exp-xlsx").href = `/api/history/export/xlsx?${params}`;
  $("#exp-csv").href = `/api/history/export/csv?${params}`;
}
$("#filters").addEventListener("input", applyFilters);
$("#filters").addEventListener("submit", e => e.preventDefault());
