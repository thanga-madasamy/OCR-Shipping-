"""Compare the internal (assigned label) and customer documents against master data.

A kit is OK only when BOTH documents show every box 1..N exactly once, every box says
"of N", and N equals the master's expected box quantity. The shipment is READY TO
DISPATCH only when every kit is OK and no box belongs to an unknown kit.
"""
from extraction_service import normalize_identifier


def _check_side(boxes, expected, label):
    problems = []
    seen, duplicates, invalid = set(), [], []
    for box in boxes:
        current, total = int(box["current_box"]), int(box["total_boxes"])
        tag = f"{current}/{total}"
        if total != expected or current < 1 or current > total:
            invalid.append(tag)
            continue
        if current in seen:
            duplicates.append(tag)
        seen.add(current)
    missing = [f"{n}/{expected}" for n in range(1, expected + 1) if n not in seen]
    if not boxes:
        problems.append(f"{label}: no boxes found")
    else:
        if missing:
            problems.append(f"{label} missing {', '.join(missing)}")
        if duplicates:
            problems.append(f"{label} duplicate {', '.join(duplicates)}")
        if invalid:
            problems.append(f"{label} wrong total {', '.join(invalid)} (expected of {expected})")
    return {"count": len(seen), "missing": missing, "duplicates": duplicates,
            "invalid": invalid, "problems": problems}


FIELD_LABELS = {
    "order_number": "Order number", "kit_part_number": "Kit part number", "model_number": "Model",
    "batch_number": "Batch", "material_number": "Material",
}


def _seq(box):
    return f"{int(box['current_box'])}/{int(box['total_boxes'])}"


def compare_documents(internal, customer, fields):
    """Compare the assigned label document directly with the customer document.

    fields: extracted identifier rows with field_name, original_value, normalized_value, document_type.
    A field is a MISMATCH only when both documents show a value and they share none
    (a document may print extra numbers, e.g. a delivery number next to the order number).
    Boxes are compared per kit as sets of "current/total".
    """
    field_rows, problems = [], []
    for name, label in FIELD_LABELS.items():
        sides = {}
        for side in ("internal", "customer"):
            values = {}
            for f in fields:
                if f["field_name"] == name and f["document_type"] == side and f["normalized_value"]:
                    values.setdefault(f["normalized_value"], f["original_value"])
            sides[side] = values
        a, b = sides["internal"], sides["customer"]
        if a and b:
            status = "MATCH" if set(a) & set(b) else "MISMATCH"
        elif a:
            status = "ONLY ON LABEL"
        elif b:
            status = "ONLY ON CUSTOMER DOC"
        else:
            continue
        if status == "MISMATCH":
            problems.append(f"{label} differs: label {', '.join(a.values())} vs customer {', '.join(b.values())}")
        field_rows.append({"field": name, "label": label, "internal": sorted(a.values()),
                           "customer": sorted(b.values()), "status": status})

    # Boxes without a kit belong to the only kit seen, if there is exactly one.
    kits = {normalize_identifier(b.get("kit_part_number")) for b in internal + customer} - {""}
    display = {}
    for b in internal + customer:
        key = normalize_identifier(b.get("kit_part_number"))
        if key:
            display.setdefault(key, b.get("kit_part_number"))

    def by_kit(boxes):
        grouped = {}
        for b in boxes:
            key = normalize_identifier(b.get("kit_part_number"))
            if not key and len(kits) == 1:
                key = next(iter(kits))
            grouped.setdefault(key, set()).add(_seq(b))
        return grouped

    ins, cus = by_kit(internal), by_kit(customer)
    sort_key = lambda s: tuple(int(x) for x in s.split("/"))
    box_rows = []
    for key in sorted(set(ins) | set(cus)):
        a, b = ins.get(key, set()), cus.get(key, set())
        only_a, only_b = sorted(a - b, key=sort_key), sorted(b - a, key=sort_key)
        status = "MATCH" if not only_a and not only_b else "MISMATCH"
        kit_label = display.get(key) or "(kit not read)"
        if only_a:
            problems.append(f"{kit_label}: boxes {', '.join(only_a)} are on the label but not on the customer document")
        if only_b:
            problems.append(f"{kit_label}: boxes {', '.join(only_b)} are on the customer document but not on the label")
        box_rows.append({"kit": kit_label, "internal": sorted(a, key=sort_key), "customer": sorted(b, key=sort_key),
                         "only_internal": only_a, "only_customer": only_b, "status": status})
    if not internal or not customer:
        problems.append("Box numbers were not found in " + " and ".join(
            name for name, boxes in (("the label document", internal), ("the customer document", customer)) if not boxes))
    return {"fields": field_rows, "boxes": box_rows, "match": not problems, "problems": problems}


def reconcile(masters, internal, customer, key_mode="order_kit"):
    by_kit = {normalize_identifier(m["kit_part_number"]): m for m in masters}
    single = masters[0] if len(masters) == 1 else None

    def group(boxes):
        grouped, orphans = {}, []
        for box in boxes:
            key = normalize_identifier(box.get("kit_part_number"))
            if not key and single:
                key = normalize_identifier(single["kit_part_number"])
            if key in by_kit:
                grouped.setdefault(key, []).append(box)
            else:
                orphans.append(box)
        return grouped, orphans

    internal_by_kit, internal_orphans = group(internal)
    customer_by_kit, customer_orphans = group(customer)

    results = []
    for key, master in by_kit.items():
        expected = int(master.get("expected_box_quantity") or 0)
        ins = _check_side(internal_by_kit.get(key, []), expected, "Assigned label")
        cus = _check_side(customer_by_kit.get(key, []), expected, "Customer document")
        problems = ins["problems"] + cus["problems"]
        if not internal_by_kit.get(key) and not customer_by_kit.get(key):
            status = "REVIEW REQUIRED"
        else:
            status = "OK" if not problems else "NOT OK"
        results.append({
            "order_number": master.get("order_number", ""),
            "kit_part_number": master.get("kit_part_number", ""),
            "model_number": master.get("model_number", ""),
            "expected_quantity": expected,
            "internal_quantity": ins["count"],
            "customer_quantity": cus["count"],
            "missing_boxes": {"internal": ins["missing"], "customer": cus["missing"]},
            "duplicate_boxes": {"internal": ins["duplicates"], "customer": cus["duplicates"]},
            "invalid_boxes": {"internal": ins["invalid"], "customer": cus["invalid"]},
            "status": status,
            "details": "; ".join(problems) if problems else "Both documents match master data",
        })

    for side, orphans in (("Assigned label", internal_orphans), ("Customer document", customer_orphans)):
        if orphans:
            tags = ", ".join(sorted({b.get("original_identifier") or f"{b['current_box']}/{b['total_boxes']}"
                                     for b in orphans}))
            kits = sorted({b.get("kit_part_number") or "unknown kit" for b in orphans})
            results.append({
                "order_number": "", "kit_part_number": ", ".join(kits), "model_number": "",
                "expected_quantity": None,
                "internal_quantity": len(orphans) if side == "Assigned label" else 0,
                "customer_quantity": len(orphans) if side == "Customer document" else 0,
                "missing_boxes": [], "duplicate_boxes": [], "invalid_boxes": [],
                "status": "NOT OK",
                "details": f"{side}: boxes {tags} do not belong to any kit in this verification",
            })

    statuses = {r["status"] for r in results}
    if "NOT OK" in statuses:
        overall = "NOT OK"
    elif "REVIEW REQUIRED" in statuses or not results:
        overall = "REVIEW REQUIRED"
    else:
        overall = "READY TO DISPATCH"
    return results, overall
