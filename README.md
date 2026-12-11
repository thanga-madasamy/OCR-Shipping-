# Kit Box Verification (OCR)

Offline web app for dispatch checking. Master data comes from Excel. The operator scans the
**assigned label** document and the **customer document**. OCR reads the box numbers
(`1/3`, `2/3`, `3 OF 3` …) and the identifiers from both, and the shipment is
**READY TO DISPATCH only when both documents match the master data**.

## Run

Double-click `run_app.bat`. The first run creates `.venv` and installs the packages (internet
needed once, including the ~15 MB OCR models). After that it works fully offline.
The browser opens at http://127.0.0.1:5000.

Manual start:

```powershell
py -3 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python app.py
```

## Workflow

1. **Master data** page: upload the master Excel (for example an SAP VL02N export). The header
   row is detected and columns are matched automatically. Check the matches, then import.
   Required columns: kit part number and expected box quantity. Optional: order/delivery number,
   model, batch, material, description. Re-importing updates existing order + kit rows.
2. **Verify** page:
   1. Enter the operator name, search the order or kit, tick the kits in this shipment and
      press *Start verification*.
   2. Upload or scan the **assigned label** document and the **customer document**
      (PDF or image; on a phone or tablet the camera opens). If a scan is unreadable you
      can type the box numbers in instead.
   3. Press *Read both documents*. The detected box numbers are highlighted on each page.
   4. Press *Verify against master data*.
3. Verification rules for each kit:
   - both documents must contain every box `1..N` exactly once, where N is the master's
     expected box quantity;
   - every box must say "of N" (a wrong total fails);
   - identifiers read from the documents (kit part, order, model, batch, material) must
     equal the master values;
   - boxes for a kit that is not in the selected master records fail the shipment.
   *Approve dispatch* is enabled only for **READY TO DISPATCH**. Otherwise the result is
   **NOT OK** (with the reasons listed) or **REVIEW REQUIRED** (nothing found for a kit).
4. **History** page: every verification with filters, CSV/Excel export, and re-open.

## Master data freshness (24-hour rule)

Master data must be refreshed every 24 hours. When the last import is older than that, every
page shows a red **"Master data is out of date"** banner, the sidebar status turns red, the
operator gets a warning when starting a verification, and the result card notes that the check
used out-of-date master data. Change the limit on **Master data → Freshness and automatic
refresh** (default 24 h, or set `KBV_MASTER_MAX_AGE_HOURS`).

**Automatic refresh (optional):** enter the full path of the master file the SAP export writes
(e.g. `D:\SAP\Exports\VL02N.xlsx`) and press **Save**. The app checks that file every 15 minutes
(`KBV_MASTER_CHECK_MINUTES`) and re-imports it whenever it changes, using the column matching of
the last manual import. **Import now** forces an import. If the file is not refreshed, the
24-hour alert still fires.

## OCR

[RapidOCR](https://github.com/RapidAI/RapidOCR) runs PP-OCR models on ONNX Runtime locally.
No document leaves the computer. For PDFs with real text, that text is used directly. Scanned
pages and photos go through OCR. Tips for good results: scan at 200–300 dpi and keep labels flat
and well lit.

## Layout

```
app.py                      Flask routes
config.py                   paths, port, render DPI
app/database/db.py          SQLite schema (data/zf_kit_verification.sqlite3)
app/services/               OCR, PDF, Excel import, extraction, reconciliation, reports
app/templates, app/static   operator screens
scripts/make_samples.py     generates sample master Excel + label/customer PDFs
```
