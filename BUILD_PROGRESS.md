# BUILD PROGRESS

- Flask app, SQLite schema and all service modules (database, OCR, PDF, Excel import,
  extraction, reconciliation, reports) and operator screens.
- OCR: RapidOCR (PP-OCR models on ONNX Runtime), fully local; runs on Python 3.10+ including 3.14.
- Master data import from Excel / SAP exports with automatic header detection and column mapping.
- Operator workflow: upload operator (assigned label) document and customer document, OCR both,
  auto-detect the master record, compare the two documents side by side and both against master data.
- Dispatch approval only when the documents match each other and the master data.
- Box-sequence detection ignores dates (e.g. 12/05/2026) and repeated text on the same page.
- History page with filters and CSV/Excel export; per-verification Excel/CSV report.
- Sample data generator: `scripts/make_samples.py`.
- Verified end to end: matching docs -> READY TO DISPATCH; missing box, different order number
  -> NOT OK; no master data -> REVIEW REQUIRED with the document comparison shown.
