"""Analyse every worksheet (including hidden ones) of a Kit Label / master workbook."""
from pathlib import Path

import pandas as pd

from excel_service import GUESSES, _clean, _detect_header_row, guess_mapping

RECORD_FIELDS = ("order_number", "kit_part_number", "model_number", "expected_box_quantity",
                 "batch_number", "material_number", "box_sequence")


def _visibility(path):
    if Path(path).suffix.lower() != ".xlsx":
        return {}
    try:
        from openpyxl import load_workbook
        wb = load_workbook(path, read_only=True)
        states = {ws.title: ws.sheet_state for ws in wb.worksheets}
        wb.close()
        return states
    except Exception:
        return {}


def analyse_workbook(path):
    path = Path(path)
    engine = "xlrd" if path.suffix.lower() == ".xls" else None
    book = pd.read_excel(path, sheet_name=None, header=None, dtype=str, engine=engine)
    states = _visibility(path)
    sheets = []
    for name, raw in book.items():
        raw = raw.fillna("")
        rows = [[_clean(v) for v in row] for row in raw.values.tolist()]
        sheet = {"name": name, "visibility": states.get(name, "visible"), "rows": rows,
                 "preview_rows": rows[:15], "header_row": None, "detected_columns": {}, "records": []}
        sheets.append(sheet)
        if not any(any(c for c in r) for r in rows):
            continue
        header = _detect_header_row(raw)
        headers = [c or f"Column {i + 1}" for i, c in enumerate(rows[header])]
        mapping = guess_mapping(headers)
        sheet["header_row"] = header + 1
        sheet["detected_columns"] = mapping
        index = {h: i for i, h in enumerate(headers)}
        for row_number in range(header + 1, len(rows)):
            row = rows[row_number]
            fields = {f: (row[index[mapping[f]]] if f in mapping else "") for f in RECORD_FIELDS}
            if not fields["kit_part_number"]:
                continue
            flags = [f"{f.replace('_', ' ')} missing" for f in
                     ("order_number", "model_number", "expected_box_quantity") if not fields[f]]
            qty = fields["expected_box_quantity"].replace(",", "")
            if qty and not qty.replace(".0", "").isdigit():
                flags.append("expected box quantity is not a number")
            sheet["records"].append({
                "source_rows": [row_number + 1],
                "source_cells": {f: row[index[mapping[f]]] for f in mapping if f in RECORD_FIELDS},
                "fields": fields,
                "review_flags": flags,
                "needs_review": bool(flags),
            })
    return sheets
