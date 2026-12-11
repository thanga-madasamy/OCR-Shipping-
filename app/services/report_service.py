"""Export reconciliation results to Excel and CSV."""
import json
from pathlib import Path

import pandas as pd

COLUMNS = [
    ("order_number", "Order"), ("kit_part_number", "Kit part number"), ("model_number", "Model"),
    ("expected_quantity", "Expected boxes"), ("internal_quantity", "Assigned label boxes"),
    ("customer_quantity", "Customer doc boxes"), ("missing_boxes", "Missing"),
    ("duplicate_boxes", "Duplicates"), ("invalid_boxes", "Wrong total"),
    ("status", "Status"), ("details", "Details"), ("created_at", "Checked at"),
]


def _flatten(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return value
    if isinstance(value, dict):
        parts = [f"{k}: {', '.join(v)}" for k, v in value.items() if v]
        return "; ".join(parts)
    if isinstance(value, list):
        return ", ".join(map(str, value))
    return value


def export_reconciliation(rows, report_dir, session_id):
    report_dir = Path(report_dir)
    report_dir.mkdir(parents=True, exist_ok=True)
    data = [{label: _flatten(row.get(key, "")) for key, label in COLUMNS} for row in rows]
    frame = pd.DataFrame(data, columns=[label for _, label in COLUMNS])
    excel_path = report_dir / f"verification_{session_id}.xlsx"
    csv_path = report_dir / f"verification_{session_id}.csv"
    frame.to_excel(excel_path, index=False)
    frame.to_csv(csv_path, index=False, encoding="utf-8-sig")
    return excel_path, csv_path
