"""Pull business identifiers (order, kit part, model, batch, material) out of page text.

Two strategies, in order:
1. Known master values: if a value from the session's master records appears in the
   page text, report it (this is the most reliable signal for scanned labels).
2. Labelled values: "Order No: 4500012345", "Material: A1234-56" ... Only used for a
   field when no master value was found for it, so a label with the WRONG value is
   still detected and flagged as a mismatch by reconciliation.
"""
import re

FIELDS = ("order_number", "kit_part_number", "model_number", "batch_number", "material_number")

# Common OCR confusions inside identifiers are NOT auto-corrected here; we only
# strip spacing/punctuation so "4500 0123-45" and "4500012345" compare equal.
_STRIP = re.compile(r"[\s\-_./:,;|]+")


def normalize_identifier(value):
    if value is None:
        return ""
    text = str(value).strip().upper()
    if text.endswith(".0") and text[:-2].isdigit():  # Excel numbers read as floats
        text = text[:-2]
    return _STRIP.sub("", text)


_TOKEN = r"([A-Z0-9][A-Z0-9\-_/.]{2,30}[A-Z0-9])"
_SEP = r"\s*(?:NO\.?|NUMBER|NR\.?|#)?\s*[:=\-]?\s*"

LABEL_PATTERNS = {
    "order_number": [r"(?:SALES\s*ORDER|PURCHASE\s*ORDER|ORDER|DELIVERY|P\.?\s*O\.?|S\.?\s*O\.?)"],
    "kit_part_number": [r"(?:KIT\s*PART|KIT\s*P/?N|KIT|PART)"],
    "model_number": [r"(?:MODEL)"],
    "batch_number": [r"(?:BATCH|LOT)"],
    "material_number": [r"(?:MATERIAL|MAT\.?|ITEM\s*CODE)"],
}


def _master_values(masters):
    values = {field: {} for field in FIELDS}
    for master in masters or []:
        for field in FIELDS:
            raw = str(master.get(field) or "").strip()
            norm = normalize_identifier(raw)
            if len(norm) >= 3:
                values[field][norm] = raw
    return values


def extract_text_fields(text, page_number, masters=None, method="embedded_pdf", confidence=1.0):
    text = text or ""
    upper = text.upper()
    compact = normalize_identifier(upper)
    results = []
    seen = set()

    def add(field, original, norm, conf, status):
        key = (field, norm)
        if not norm or key in seen:
            return
        seen.add(key)
        results.append({
            "field_name": field,
            "original_value": original,
            "normalized_value": norm,
            "page_number": page_number,
            "bounding_box": [],
            "extraction_method": method,
            "confidence": round(float(conf), 4),
            "verification_status": status,
        })

    known = _master_values(masters)
    found_known = set()
    for field, values in known.items():
        for norm, raw in values.items():
            if norm in compact:
                add(field, raw, norm, confidence, "matched_master")
                found_known.add(field)

    for field, patterns in LABEL_PATTERNS.items():
        if field in found_known:
            continue
        for label in patterns:
            for match in re.finditer(rf"\b{label}{_SEP}{_TOKEN}", upper):
                token = match.group(1)
                norm = normalize_identifier(token)
                # Identifiers contain at least one digit; skip words like "NUMBER".
                if not re.search(r"\d", norm) or len(norm) < 4:
                    continue
                add(field, token, norm, confidence * 0.8, "extracted")
    return results
