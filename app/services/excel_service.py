"""Master data import from Excel (including SAP VL02N / delivery exports)."""
import re
from pathlib import Path

import pandas as pd

MASTER_FIELDS = {
    "order_number": "Order / Delivery number",
    "kit_part_number": "Kit part number",
    "model_number": "Model number",
    "expected_box_quantity": "Expected box quantity",
    "batch_number": "Batch number",
    "material_number": "Material number",
    "description": "Description",
}
REQUIRED_FIELDS = ("kit_part_number", "expected_box_quantity")

# Header keywords, checked in order (first hit wins). Includes SAP column titles.
GUESSES = {
    "order_number": ["order no", "order number", "sales order", "sales doc", "delivery", "outbound delivery",
                     "reference doc", "purchase order", "po number", "order"],
    "kit_part_number": ["kit part", "kit no", "kit p/n", "kit number", "kit", "part number", "part no"],
    "model_number": ["model"],
    "expected_box_quantity": ["box qty", "boxes", "no of box", "no. of box", "number of box", "box quantity",
                              "packages", "no. of packages", "handling unit", "hu qty", "box"],
    "batch_number": ["batch", "lot"],
    "material_number": ["material number", "material no", "material", "matl", "item code"],
    "description": ["description", "material desc", "desc", "short text"],
}


def _clean(value):
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ""
    text = str(value).strip()
    if text.lower() == "nan":
        return ""
    if re.fullmatch(r"-?\d+\.0", text):
        text = text[:-2]
    return text


def _detect_header_row(raw):
    keywords = [k for words in GUESSES.values() for k in words]
    best_row, best_score = 0, -1
    for index in range(min(len(raw), 30)):
        cells = [_clean(v).lower() for v in raw.iloc[index].tolist()]
        filled = [c for c in cells if c]
        if len(filled) < 2:
            continue
        score = sum(1 for c in filled if any(k in c for k in keywords))
        if score > best_score:
            best_row, best_score = index, score
    return best_row


def _read_frame(path):
    path = Path(path)
    engine = "xlrd" if path.suffix.lower() == ".xls" else None
    if path.suffix.lower() == ".csv":
        raw = pd.read_csv(path, header=None, dtype=str)
    else:
        raw = pd.read_excel(path, header=None, dtype=str, engine=engine)
    raw = raw.dropna(how="all").dropna(axis=1, how="all").reset_index(drop=True)
    if raw.empty:
        raise ValueError("The Excel file has no data.")
    header_row = _detect_header_row(raw)
    headers, used = [], set()
    for position, value in enumerate(raw.iloc[header_row].tolist()):
        name = _clean(value) or f"Column {position + 1}"
        base, n = name, 2
        while name in used:
            name, n = f"{base} ({n})", n + 1
        used.add(name)
        headers.append(name)
    frame = raw.iloc[header_row + 1:].copy()
    frame.columns = headers
    frame = frame.dropna(how="all").reset_index(drop=True)
    return frame


def guess_mapping(columns):
    mapping, taken = {}, set()
    lowered = {c: c.lower() for c in columns}
    for field, words in GUESSES.items():
        for word in words:
            hit = next((c for c in columns if c not in taken and word in lowered[c]), None)
            if hit:
                mapping[field] = hit
                taken.add(hit)
                break
    return mapping


def read_excel_columns(path):
    frame = _read_frame(path)
    return list(frame.columns), frame


def import_mapped_excel(path, mapping):
    frame = _read_frame(path)
    missing = [MASTER_FIELDS[f] for f in REQUIRED_FIELDS if not mapping.get(f)]
    if missing:
        raise ValueError("Map these required columns: " + ", ".join(missing))
    unknown = [c for c in mapping.values() if c and c not in frame.columns]
    if unknown:
        raise ValueError("Columns not found in file: " + ", ".join(unknown))

    def cell(row, field):
        column = mapping.get(field)
        return _clean(row[column]) if column else ""

    records, errors = [], []
    for index, row in frame.iterrows():
        excel_row = index + 2
        kit = cell(row, "kit_part_number")
        if not kit:
            continue  # blank / subtotal row
        qty_text = cell(row, "expected_box_quantity").replace(",", "")
        try:
            qty = int(float(qty_text))
        except ValueError:
            errors.append(f"row {excel_row}: box quantity '{qty_text}' is not a number")
            continue
        if qty < 1:
            errors.append(f"row {excel_row}: box quantity must be at least 1")
            continue
        records.append({
            "order_number": cell(row, "order_number"),
            "kit_part_number": kit,
            "model_number": cell(row, "model_number"),
            "expected_box_quantity": qty,
            "batch_number": cell(row, "batch_number"),
            "material_number": cell(row, "material_number"),
            "description": cell(row, "description"),
            "demo": 0,
        })
    if errors:
        shown = "; ".join(errors[:5]) + (f" (+{len(errors) - 5} more)" if len(errors) > 5 else "")
        raise ValueError(f"Fix these rows and upload again: {shown}")
    if not records:
        raise ValueError("No rows with a kit part number were found.")
    return records
