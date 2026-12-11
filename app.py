from flask import Flask, jsonify, render_template, request, send_file, redirect, url_for
from werkzeug.utils import secure_filename
from pathlib import Path
import json, os, uuid
import pymupdf as fitz
import csv
import io
import re
import cv2
import numpy as np
import pandas as pd

import config
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent / "app" / "database"))
sys.path.insert(0, str(Path(__file__).resolve().parent / "app" / "services"))
from db import init_db, get_db
from ocr_service import OCRService
from extraction_service import extract_text_fields, normalize_identifier
from pdf_service import pdf_page_images, save_page_preview
from excel_service import read_excel_columns, import_mapped_excel, guess_mapping, MASTER_FIELDS, REQUIRED_FIELDS
from kit_label_service import analyse_workbook
from reconciliation_service import reconcile, compare_documents
from report_service import export_reconciliation
import master_sync
import scan_service

app = Flask(__name__, template_folder="app/templates", static_folder="app/static")
app.config["MAX_CONTENT_LENGTH"] = config.MAX_UPLOAD_MB * 1024 * 1024
init_db()
OCR = OCRService()

def session_or_404(session_id):
    conn = get_db()
    row = conn.execute("SELECT * FROM verification_sessions WHERE id=?", (session_id,)).fetchone()
    conn.close()
    if not row:
        return None
    return dict(row)

def rows_to_dicts(rows):
    return [dict(row) for row in rows]

def parse_master_ids(body):
    raw_ids = body.get("master_record_ids")
    if isinstance(raw_ids, list):
        ids = [int(value) for value in raw_ids]
    elif body.get("master_record_id"):
        ids = [int(body["master_record_id"])]
    else:
        ids = []
    if any(value < 1 for value in ids):
        raise ValueError("invalid id")
    return list(dict.fromkeys(ids))

def load_masters(conn, ids):
    if not ids:
        return []
    placeholders = ",".join("?" for _ in ids)
    return rows_to_dicts(conn.execute(
        f"SELECT * FROM master_records WHERE id IN ({placeholders}) ORDER BY id", list(ids)
    ).fetchall())

def session_name_for(masters):
    if not masters:
        return "Document comparison"
    return " / ".join(f"{m['order_number']} - {m['kit_part_number']}" for m in masters)

def link_masters(conn, session_id, masters, replace=False):
    if replace:
        conn.execute("DELETE FROM verification_session_master_records WHERE session_id=?", (session_id,))
    conn.executemany(
        "INSERT OR IGNORE INTO verification_session_master_records(session_id,master_record_id) VALUES(?,?)",
        [(session_id, m["id"]) for m in masters],
    )
    if masters:
        conn.execute(
            "UPDATE verification_sessions SET master_record_id=?,name=? WHERE id=?",
            (masters[0]["id"], session_name_for(masters), session_id),
        )

def session_masters(conn, session):
    rows = rows_to_dicts(conn.execute(
        """SELECT m.* FROM master_records m
JOIN verification_session_master_records sm ON sm.master_record_id=m.id
WHERE sm.session_id=? ORDER BY m.id""",
        (session["id"],),
    ).fetchall())
    if not rows and session.get("master_record_id"):
        row = conn.execute("SELECT * FROM master_records WHERE id=?", (session["master_record_id"],)).fetchone()
        rows = [dict(row)] if row else []
    return rows

def detect_masters(conn, page_texts):
    """Find master records whose kit part number is printed in the documents.
    If none, fall back to order numbers. Returns [] when nothing is recognised."""
    compact = normalize_identifier(" ".join(page_texts))
    if not compact:
        return []
    all_masters = rows_to_dicts(conn.execute("SELECT * FROM master_records").fetchall())
    by_kit = [m for m in all_masters
              if len(normalize_identifier(m["kit_part_number"])) >= 4
              and normalize_identifier(m["kit_part_number"]) in compact]
    if by_kit:
        # If an order number is printed too, keep only that order's kits.
        with_order = [m for m in by_kit if len(normalize_identifier(m["order_number"])) >= 4
                      and normalize_identifier(m["order_number"]) in compact]
        return with_order or by_kit
    return [m for m in all_masters if len(normalize_identifier(m["order_number"])) >= 6
            and normalize_identifier(m["order_number"]) in compact]

def load_image(path):
    """cv2.imread fails on non-ASCII Windows paths; decode from bytes instead."""
    data = np.fromfile(str(path), dtype=np.uint8)
    return cv2.imdecode(data, cv2.IMREAD_COLOR) if data.size else None

# Box sequences such as "1/3", "2 / 3", "BOX 3 OF 3". The lookarounds reject dates
# (12/05/2026), decimals and part numbers like A-1/2-B.
BOX_SEQUENCE = re.compile(r"(?<![\d/.\-])(\d{1,3})\s*(?:/|\bOF\b)\s*(\d{1,3})(?![\d/.\-])", re.I)

def fetch_history_rows():
    conn = get_db()
    rows = rows_to_dicts(conn.execute(
        """SELECT s.*,m.order_number,m.kit_part_number,m.model_number,
CASE
 WHEN EXISTS(SELECT 1 FROM box_records b WHERE b.session_id=s.id AND b.status='manual')
  AND EXISTS(SELECT 1 FROM box_records b WHERE b.session_id=s.id AND b.status!='manual') THEN 'MIXED'
 WHEN EXISTS(SELECT 1 FROM box_records b WHERE b.session_id=s.id AND b.status='manual') THEN 'MANUAL'
 WHEN EXISTS(SELECT 1 FROM box_records b WHERE b.session_id=s.id AND b.status!='manual') THEN 'OCR'
 ELSE '—' END AS verification_method
FROM verification_sessions s LEFT JOIN master_records m ON m.id=s.master_record_id
ORDER BY s.id DESC"""
    ).fetchall())
    conn.close()
    return rows

def filter_history_rows(rows, args):
    search = normalize_identifier(args.get("search", ""))
    date_filter = args.get("date", "").strip()
    operator = normalize_identifier(args.get("operator", ""))
    result_filter = args.get("result", "").strip().upper()
    method_filter = args.get("method", "").strip().upper()
    filtered = []
    for row in rows:
        searchable = normalize_identifier(" ".join(str(row.get(key) or "") for key in (
            "id", "name", "order_number", "kit_part_number", "assigned_by", "cm_number"
        )))
        if search and search not in searchable:
            continue
        if date_filter and (row.get("created_at") or "")[:10] != date_filter:
            continue
        if operator and operator not in normalize_identifier(row.get("assigned_by", "")):
            continue
        if result_filter and (row.get("overall_status") or "").upper() != result_filter:
            continue
        if method_filter and (row.get("verification_method") or "").upper() != method_filter:
            continue
        filtered.append(row)
    return filtered

def persist_kit_label_workbook(path, filename):
    sheets = analyse_workbook(path)
    conn = get_db()
    cursor = conn.execute(
        "INSERT INTO kit_label_workbooks(filename,filepath,sheet_count) VALUES(?,?,?)",
        (filename, str(path), len(sheets)),
    )
    workbook_id = cursor.lastrowid
    response_sheets = []
    for sheet in sheets:
        cursor = conn.execute(
            """INSERT INTO kit_label_sheets(
workbook_id,sheet_name,visibility,raw_rows_json,preview_rows_json,header_row,detected_columns_json
) VALUES(?,?,?,?,?,?,?)""",
            (workbook_id, sheet["name"], sheet["visibility"],
             json.dumps(sheet["rows"], ensure_ascii=False),
             json.dumps(sheet["preview_rows"], ensure_ascii=False), sheet["header_row"],
             json.dumps(sheet["detected_columns"], ensure_ascii=False)),
        )
        sheet_id = cursor.lastrowid
        response_records = []
        for record in sheet["records"]:
            cursor = conn.execute(
                """INSERT INTO kit_label_records(
workbook_id,sheet_id,source_rows_json,source_cells_json,fields_json,review_flags_json
) VALUES(?,?,?,?,?,?)""",
                (workbook_id, sheet_id, json.dumps(record["source_rows"]),
                 json.dumps(record["source_cells"], ensure_ascii=False),
                 json.dumps(record["fields"], ensure_ascii=False),
                 json.dumps(record["review_flags"], ensure_ascii=False)),
            )
            response_records.append({
                "id": cursor.lastrowid,
                "source_rows": record["source_rows"],
                "source_cells": record["source_cells"],
                "fields": record["fields"],
                "review_flags": record["review_flags"],
                "needs_review": record["needs_review"],
            })
        response_sheets.append({
            "id": sheet_id,
            "name": sheet["name"],
            "visibility": sheet["visibility"],
            "row_count": len(sheet["rows"]),
            "header_row": sheet["header_row"],
            "detected_columns": sheet["detected_columns"],
            "preview_rows": sheet["preview_rows"],
            "records": response_records,
        })
    conn.commit()
    conn.close()
    return {
        "workbook_id": workbook_id,
        "filename": filename,
        "sheet_count": len(sheets),
        "sheets": response_sheets,
    }

@app.context_processor
def inject_ocr_status():
    return {"ocr_status": OCR.health(), "master_status": master_sync.freshness(), "config": config,
            "tablet_urls": tablet_urls()}

def tablet_urls():
    """Addresses an iPad on the same Wi-Fi can open (empty when the app is local-only)."""
    if config.HOST in ("127.0.0.1", "localhost"):
        return []
    import ipaddress, socket
    addresses = set()
    try:
        addresses.update(socket.gethostbyname_ex(socket.gethostname())[2])
    except OSError:
        pass
    urls = []
    for address in sorted(addresses):
        ip = ipaddress.ip_address(address)
        if ip.version == 4 and ip.is_private and not ip.is_loopback and not ip.is_link_local:
            urls.append(f"http://{address}:{config.PORT}")
    return urls

@app.after_request
def security_headers(response):
    response.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; frame-src 'self'"
    return response

@app.get("/")
def dashboard():
    conn = get_db()
    total = conn.execute("SELECT COUNT(*) FROM verification_sessions").fetchone()[0]
    ready = conn.execute("SELECT COUNT(*) FROM verification_sessions WHERE overall_status='READY TO DISPATCH'").fetchone()[0]
    failed = conn.execute("SELECT COUNT(*) FROM verification_sessions WHERE overall_status='NOT OK'").fetchone()[0]
    review = conn.execute("SELECT COUNT(*) FROM verification_sessions WHERE overall_status='REVIEW REQUIRED'").fetchone()[0]
    master_count = conn.execute("SELECT COUNT(*) FROM master_records").fetchone()[0]
    recent = rows_to_dicts(conn.execute("SELECT * FROM verification_sessions ORDER BY id DESC LIMIT 8").fetchall())
    conn.close()
    return render_template("dashboard.html", cards={
        "total": total, "ready": ready, "failed": failed, "review": review,
        "master_count": master_count, "ocr": OCR.health()
    }, recent=recent)

@app.get("/api/dashboard")
def dashboard_api():
    conn = get_db()
    data = {
        "total": conn.execute("SELECT COUNT(*) FROM verification_sessions").fetchone()[0],
        "ready": conn.execute("SELECT COUNT(*) FROM verification_sessions WHERE overall_status='READY TO DISPATCH'").fetchone()[0],
        "failed": conn.execute("SELECT COUNT(*) FROM verification_sessions WHERE overall_status='NOT OK'").fetchone()[0],
        "review": conn.execute("SELECT COUNT(*) FROM verification_sessions WHERE overall_status='REVIEW REQUIRED'").fetchone()[0],
        "master_count": conn.execute("SELECT COUNT(*) FROM master_records").fetchone()[0],
        "ocr": OCR.health(),
    }
    conn.close()
    return jsonify(data)

@app.get("/health")
def health():
    return jsonify(OCR.health())

@app.post("/api/sessions")
def create_session():
    """Start a verification. Master records are optional: when none are given they are
    detected later from the kit/order numbers printed on the uploaded documents."""
    body = request.get_json(silent=True) or {}
    try:
        master_record_ids = parse_master_ids(body)
    except (TypeError, ValueError):
        return jsonify({"error": "Select a valid master record."}), 400
    conn = get_db()
    masters = load_masters(conn, master_record_ids)
    if len(masters) != len(master_record_ids):
        conn.close()
        return jsonify({"error": "That master record is no longer available. Search and select it again."}), 409
    cur = conn.execute(
        """INSERT INTO verification_sessions(
name,status,overall_status,key_mode,master_record_id,assigned_by,shift_name,cm_number,shift_email
) VALUES(?,?,?,?,?,?,?,?,?)""",
        (body.get("name") or session_name_for(masters),
         "draft", "REVIEW REQUIRED", "order_kit", masters[0]["id"] if masters else None,
         str(body.get("assigned_by", "")).strip(), str(body.get("shift_name", "")).strip(),
         str(body.get("cm_number", "")).strip(), str(body.get("shift_email", "")).strip())
    )
    session_id = cur.lastrowid
    link_masters(conn, session_id, masters)
    conn.commit()
    conn.close()
    return jsonify({"id": session_id, "master_record": masters[0] if masters else None, "master_records": masters})

@app.post("/api/sessions/<int:session_id>/masters")
def set_session_masters(session_id):
    """Attach / replace the master records of an existing verification (keeps uploads)."""
    if not session_or_404(session_id):
        return jsonify({"error": "Verification session not found."}), 404
    try:
        master_record_ids = parse_master_ids(request.get_json(silent=True) or {})
    except (TypeError, ValueError):
        return jsonify({"error": "Select a valid master record."}), 400
    if not master_record_ids:
        return jsonify({"error": "Select at least one master record."}), 400
    conn = get_db()
    masters = load_masters(conn, master_record_ids)
    if len(masters) != len(master_record_ids):
        conn.close()
        return jsonify({"error": "That master record is no longer available. Search and select it again."}), 409
    link_masters(conn, session_id, masters, replace=True)
    conn.execute("DELETE FROM reconciliation_results WHERE session_id=?", (session_id,))
    conn.execute(
        """UPDATE verification_sessions SET status='draft',overall_status='REVIEW REQUIRED',dispatch_status='PENDING',
comparison_json=NULL,updated_at=CURRENT_TIMESTAMP WHERE id=?""", (session_id,))
    conn.commit()
    conn.close()
    return jsonify({"master_records": masters})

@app.get("/api/sessions")
def list_sessions():
    conn = get_db()
    rows = rows_to_dicts(conn.execute("SELECT * FROM verification_sessions ORDER BY id DESC").fetchall())
    conn.close()
    return jsonify(rows)

@app.get("/api/master/lookup")
def lookup_master():
    order_number = normalize_identifier(request.args.get("order_number", ""))
    kit_part_number = normalize_identifier(request.args.get("kit_part_number", ""))
    search = normalize_identifier(request.args.get("q", ""))
    if not (order_number or kit_part_number or search):
        return jsonify({"error": "Enter an order number or kit part number to search master data."}), 400

    def norm_sql(column):
        # Same normalisation as normalize_identifier(): drop spaces and - _ . / : separators.
        expr = f"UPPER(TRIM({column}))"
        for ch in (" ", "-", "_", ".", "/", ":"):
            expr = f"REPLACE({expr}, '{ch}', '')"
        return expr

    terms = []
    values = []
    if order_number:
        terms.append(f"{norm_sql('order_number')} LIKE ?")
        values.append(f"{order_number}%")
    if kit_part_number:
        terms.append(f"{norm_sql('kit_part_number')} LIKE ?")
        values.append(f"{kit_part_number}%")
    if search:
        terms.append(f"""(
{norm_sql('order_number')} LIKE ? OR
{norm_sql('kit_part_number')} LIKE ? OR
{norm_sql('model_number')} LIKE ? OR
{norm_sql('material_number')} LIKE ?
)""")
        values.extend((f"%{search}%",) * 4)

    conn = get_db()
    rows = rows_to_dicts(conn.execute(
        f"SELECT * FROM master_records WHERE {' AND '.join(terms)} ORDER BY order_number, kit_part_number LIMIT 100",
        values,
    ).fetchall())
    conn.close()
    return jsonify({"records": rows, "count": len(rows)})

@app.get("/master")
def master_page():
    conn = get_db()
    rows = rows_to_dicts(conn.execute("SELECT * FROM master_records ORDER BY id DESC").fetchall())
    history = rows_to_dicts(conn.execute("SELECT * FROM master_import_history ORDER BY id DESC").fetchall())
    conn.close()
    return render_template("master.html", rows=rows, history=history)

@app.post("/api/master/upload")
def upload_master():
    file = request.files.get("file")
    if not file:
        return jsonify({"error": "No Excel file uploaded"}), 400
    filename = secure_filename(file.filename)
    path = config.UPLOAD_DIR / f"{uuid.uuid4().hex}_{filename}"
    file.save(path)
    if Path(filename).suffix.lower() not in (".xlsx", ".xls", ".csv"):
        path.unlink(missing_ok=True)
        return jsonify({"error": "Upload an .xlsx, .xls or .csv file."}), 400
    try:
        columns, frame = read_excel_columns(path)
    except Exception as exc:
        path.unlink(missing_ok=True)
        return jsonify({"error": f"Could not read the Excel file: {exc}"}), 422
    return jsonify({"columns": columns, "preview": frame.head(10).fillna("").to_dict("records"),
                    "row_count": len(frame), "upload_path": path.name,
                    "fields": MASTER_FIELDS, "required": list(REQUIRED_FIELDS),
                    "suggested_mapping": guess_mapping(columns)})

@app.get("/api/master/status")
def master_status_api():
    return jsonify(master_sync.freshness())

@app.post("/api/master/settings")
def master_settings():
    """Save the automatic-refresh file and the maximum age of master data (hours)."""
    body = request.get_json(silent=True) or {}
    auto_file = str(body.get("auto_file", "")).strip().strip('"')
    try:
        max_age = float(body.get("max_age_hours", config.MASTER_MAX_AGE_HOURS))
    except (TypeError, ValueError):
        return jsonify({"error": "Maximum age must be a number of hours."}), 400
    if not 1 <= max_age <= 24 * 30:
        return jsonify({"error": "Maximum age must be between 1 and 720 hours."}), 400
    if auto_file:
        path = Path(auto_file)
        if path.suffix.lower() not in (".xlsx", ".xls", ".csv"):
            return jsonify({"error": "The master file must be an .xlsx, .xls or .csv file."}), 400
        if not path.is_file():
            return jsonify({"error": f"File not found: {auto_file}. Check the full path (e.g. D:\\SAP\\VL02N.xlsx)."}), 400
    conn = get_db()
    previous = master_sync.get_setting(conn, "master_auto_file", "")
    master_sync.set_setting(conn, "master_auto_file", auto_file)
    master_sync.set_setting(conn, "master_max_age_hours", max_age)
    if auto_file != previous:
        master_sync.set_setting(conn, "master_auto_mtime", "")  # new file: import it on the next check
    conn.commit()
    conn.close()
    result = master_sync.sync_master_file() if auto_file else None
    return jsonify({"status": master_sync.freshness(), "sync": result})

@app.post("/api/master/sync")
def master_sync_now():
    result = master_sync.sync_master_file(force=True)
    code = 400 if result["status"] in ("disabled", "error") else 200
    return jsonify({**result, "status_detail": master_sync.freshness()}), code

@app.post("/api/master/<int:record_id>/delete")
def delete_master(record_id):
    conn = get_db()
    in_use = conn.execute(
        "SELECT COUNT(*) FROM verification_session_master_records WHERE master_record_id=?", (record_id,)
    ).fetchone()[0]
    if in_use:
        conn.close()
        return jsonify({"error": "This record is used by a verification and cannot be deleted."}), 409
    conn.execute("DELETE FROM master_records WHERE id=?", (record_id,))
    conn.commit()
    conn.close()
    return jsonify({"deleted": True})

@app.post("/api/kit-label/upload")
def upload_kit_label_workbook():
    file = request.files.get("file")
    if not file or not file.filename:
        return jsonify({"error": "Choose a Kit Label Excel workbook first."}), 400
    filename = secure_filename(file.filename)
    if Path(filename).suffix.lower() not in (".xlsx", ".xls"):
        return jsonify({"error": "Upload an Excel workbook with an .xlsx or .xls extension."}), 400

    path = config.UPLOAD_DIR / f"{uuid.uuid4().hex}_{filename}"
    file.save(path)
    try:
        return jsonify(persist_kit_label_workbook(path, filename))
    except Exception as exc:
        path.unlink(missing_ok=True)
        return jsonify({"error": f"Could not analyse workbook: {exc}"}), 422

@app.post("/api/kit-label/bundled")
def load_bundled_kit_label_workbook():
    path = config.KIT_LABEL_WORKBOOK_PATH
    if not path.is_file():
        return jsonify({"error": "The project Kit Label workbook is not available."}), 404
    try:
        return jsonify(persist_kit_label_workbook(path, path.name))
    except Exception as exc:
        return jsonify({"error": f"Could not analyse the project workbook: {exc}"}), 422

@app.post("/api/kit-label/<int:workbook_id>/import")
def import_kit_label_records(workbook_id):
    body = request.get_json(silent=True) or {}
    try:
        sheet_ids = {int(value) for value in body.get("sheet_ids", [])}
        selected_records = body.get("records", [])
        record_ids = {int(record["id"]) for record in selected_records}
    except (TypeError, ValueError, KeyError):
        return jsonify({"error": "Choose valid sheets and records to import."}), 400
    if not sheet_ids or not record_ids:
        return jsonify({"error": "Select at least one worksheet and one record."}), 400

    conn = get_db()
    workbook = conn.execute(
        "SELECT * FROM kit_label_workbooks WHERE id=?", (workbook_id,)
    ).fetchone()
    if not workbook:
        conn.close()
        return jsonify({"error": "The uploaded workbook was not found. Upload it again."}), 404
    valid_sheets = {
        row["id"] for row in conn.execute(
            "SELECT id FROM kit_label_sheets WHERE workbook_id=?", (workbook_id,)
        ).fetchall()
    }
    if not sheet_ids.issubset(valid_sheets):
        conn.close()
        return jsonify({"error": "One or more selected worksheets do not belong to this workbook."}), 400

    saved_records = conn.execute(
        "SELECT * FROM kit_label_records WHERE workbook_id=?", (workbook_id,)
    ).fetchall()
    by_id = {row["id"]: row for row in saved_records}
    if not record_ids.issubset(by_id) or any(by_id[item]["sheet_id"] not in sheet_ids for item in record_ids):
        conn.close()
        return jsonify({"error": "One or more selected records do not belong to the selected worksheets."}), 400

    fields_by_id = {}
    for item in selected_records:
        record_id = int(item["id"])
        fields = item.get("fields")
        if not isinstance(fields, dict):
            conn.close()
            return jsonify({"error": f"Record {record_id} has invalid field data."}), 400
        cleaned = {key: str(fields.get(key, "")) for key in (
            "order_number", "kit_part_number", "model_number", "expected_box_quantity",
            "batch_number", "material_number", "box_sequence",
        )}
        quantity_text = cleaned["expected_box_quantity"].strip().replace(",", "")
        try:
            quantity = int(quantity_text)
        except ValueError:
            conn.close()
            return jsonify({"error": f"Record {record_id}: enter a whole-number expected box quantity."}), 422
        if quantity < 1:
            conn.close()
            return jsonify({"error": f"Record {record_id}: expected box quantity must be greater than zero."}), 422
        if not cleaned["kit_part_number"].strip() or not cleaned["model_number"].strip():
            conn.close()
            return jsonify({"error": f"Record {record_id}: kit part number and model number are required."}), 422
        cleaned["expected_box_quantity"] = str(quantity)
        fields_by_id[record_id] = cleaned

    conn.execute(
        "UPDATE kit_label_records SET selected=0 WHERE workbook_id=?", (workbook_id,)
    )
    imported = 0
    updated = 0
    for record_id in sorted(record_ids):
        source = by_id[record_id]
        fields = fields_by_id[record_id]
        conn.execute(
            "UPDATE kit_label_records SET selected=1,fields_json=? WHERE id=?",
            (json.dumps(fields, ensure_ascii=False), record_id),
        )
        existing = conn.execute(
            """SELECT id FROM master_records
WHERE UPPER(TRIM(order_number))=UPPER(TRIM(?))
AND UPPER(TRIM(kit_part_number))=UPPER(TRIM(?))""",
            (fields["order_number"], fields["kit_part_number"]),
        ).fetchone()
        values = (
            fields["order_number"], fields["kit_part_number"], fields["model_number"],
            int(fields["expected_box_quantity"]), fields["batch_number"],
            fields["material_number"], f"Kit Label workbook: {workbook['filename']}", 0,
        )
        if existing:
            conn.execute(
                """UPDATE master_records SET model_number=?,expected_box_quantity=?,batch_number=?,
material_number=?,description=?,demo=? WHERE id=?""",
                (fields["model_number"], int(fields["expected_box_quantity"]),
                 fields["batch_number"], fields["material_number"], values[6], 0, existing["id"]),
            )
            master_record_id = existing["id"]
            updated += 1
        else:
            cursor = conn.execute(
                """INSERT INTO master_records(order_number,kit_part_number,model_number,
expected_box_quantity,batch_number,material_number,description,demo)
VALUES(?,?,?,?,?,?,?,?)""",
                values,
            )
            master_record_id = cursor.lastrowid
            imported += 1
        conn.execute(
            "UPDATE kit_label_records SET master_record_id=? WHERE id=?",
            (master_record_id, source["id"]),
        )
    history_mapping = {
        "source": "kit_label_workbook",
        "workbook_id": workbook_id,
        "selected_sheet_ids": sorted(sheet_ids),
        "selected_record_ids": sorted(record_ids),
    }
    conn.execute(
        """INSERT INTO master_import_history(filename,record_count,mapping_json,duplicate_count,status)
VALUES(?,?,?,?,?)""",
        (workbook["filename"], len(record_ids), json.dumps(history_mapping), updated, "imported"),
    )
    conn.commit()
    conn.close()
    return jsonify({"imported": imported, "updated": updated, "selected": len(record_ids)})

@app.post("/api/master/import")
def import_master():
    body = request.get_json(silent=True) or {}
    # Only accept files inside the upload folder (the client sends back the bare name).
    path = config.UPLOAD_DIR / Path(str(body.get("upload_path", ""))).name
    if not body.get("upload_path") or not path.is_file():
        return jsonify({"error": "Upload the Excel file again"}), 400
    if not isinstance(body.get("mapping"), dict):
        return jsonify({"error": "Choose which Excel column holds each field."}), 400
    try:
        records = import_mapped_excel(path, body["mapping"])
    except Exception as exc:
        return jsonify({"error": str(exc)}), 422
    conn = get_db()
    duplicates = master_sync.save_master_records(conn, records)
    conn.execute("INSERT INTO master_import_history(filename,record_count,mapping_json,duplicate_count,status) VALUES(?,?,?,?,?)",
                 (path.name.split("_", 1)[-1], len(records), json.dumps(body["mapping"]), duplicates, "imported"))
    conn.commit()
    conn.close()
    return jsonify({"imported": len(records), "duplicates": duplicates})

@app.post("/api/documents/upload")
def upload_document():
    # One file = a normal upload. Several files (camera pages, or several files picked at
    # once) are joined into one multi-page PDF so the document is read as a whole.
    files = [f for f in request.files.getlist("file") if f and f.filename]
    document_type = request.form.get("document_type")
    try:
        session_id = int(request.form.get("session_id", "0"))
    except ValueError:
        session_id = 0
    if not files or document_type not in ("internal", "customer"):
        return jsonify({"error": "File and document type are required"}), 400
    if len(files) > 40:
        return jsonify({"error": "Too many pages: at most 40 per document."}), 400
    if not session_or_404(session_id):
        return jsonify({"error": "Invalid verification session"}), 404
    allowed = (".pdf",) + scan_service.IMAGE_EXTS
    for f in files:
        if Path(secure_filename(f.filename) or "x").suffix.lower() not in allowed:
            return jsonify({"error": "Supported formats: PDF, JPG, JPEG, PNG, TIFF, BMP and WEBP"}), 400
    page_count = 1
    if len(files) > 1:
        filename = scan_service.scan_filename(len(files))
        ext = ".pdf"
        path = config.UPLOAD_DIR / f"{uuid.uuid4().hex}_{filename}"
        try:
            scan_service.build_scan_pdf([(f.filename, f.read()) for f in files], path)
        except Exception as exc:
            path.unlink(missing_ok=True)
            return jsonify({"error": f"Could not combine the pages: {exc}"}), 422
    else:
        file = files[0]
        filename = secure_filename(file.filename)
        ext = Path(filename).suffix.lower()
        path = config.UPLOAD_DIR / f"{uuid.uuid4().hex}_{filename}"
        data = file.read()
        if ext in (".jpg", ".jpeg", ".png", ".webp") and scan_service.needs_normalizing(data):
            # camera photo: store it upright and at a sensible size
            data = scan_service.normalize_photo(data)[0]
            filename = Path(filename).stem + ".jpg"
            ext = ".jpg"
            path = config.UPLOAD_DIR / f"{uuid.uuid4().hex}_{filename}"
        path.write_bytes(data)
    try:
        if ext == ".pdf":
            doc = fitz.open(path)
            page_count = doc.page_count
            doc.close()
        elif load_image(path) is None:
            raise ValueError("the image is damaged or not a supported format")
    except Exception as exc:
        path.unlink(missing_ok=True)
        return jsonify({"error": f"Could not open {filename}: {exc}"}), 422
    conn = get_db()
    previous = conn.execute(
        "SELECT id,filepath,page_count FROM uploaded_documents WHERE session_id=? AND document_type=?",
        (session_id, document_type),
    ).fetchall()
    for old_document in previous:
        conn.execute("DELETE FROM extracted_fields WHERE document_id=?", (old_document["id"],))
        conn.execute("DELETE FROM box_records WHERE document_id=?", (old_document["id"],))
        conn.execute("DELETE FROM uploaded_documents WHERE id=?", (old_document["id"],))
    conn.execute(
        "DELETE FROM box_records WHERE session_id=? AND document_type=? AND status='manual'",
        (session_id, document_type),
    )
    conn.execute("DELETE FROM reconciliation_results WHERE session_id=?", (session_id,))
    conn.execute(
        """UPDATE verification_sessions SET status='draft',overall_status='REVIEW REQUIRED',
dispatch_status='PENDING',updated_at=CURRENT_TIMESTAMP WHERE id=?""",
        (session_id,),
    )
    cur = conn.execute("INSERT INTO uploaded_documents(session_id,document_type,filename,filepath,page_count) VALUES(?,?,?,?,?)",
                       (session_id, document_type, filename, str(path), page_count))
    conn.commit()
    document_id = cur.lastrowid
    conn.close()
    upload_root = config.UPLOAD_DIR.resolve()
    for old_document in previous:
        old_path = Path(old_document["filepath"]).resolve()
        if old_path.is_relative_to(upload_root):
            old_path.unlink(missing_ok=True)
        for old_page in range(1, old_document["page_count"] + 1):
            (config.UPLOAD_DIR / f"{old_document['id']}_p{old_page}.png").unlink(missing_ok=True)
    return jsonify({"document_id": document_id, "filename": filename, "page_count": page_count})

@app.post("/api/sessions/<int:session_id>/extract")
def extract_session(session_id):
    session = session_or_404(session_id)
    if not session:
        return jsonify({"error": "Invalid verification session"}), 404
    conn = get_db()
    docs = rows_to_dicts(conn.execute("SELECT * FROM uploaded_documents WHERE session_id=?", (session_id,)).fetchall())
    all_boxes = {"internal": [], "customer": []}
    extracted_count = 0
    annotation_count = 0
    conn.execute("DELETE FROM extracted_fields WHERE session_id=?", (session_id,))
    conn.execute("DELETE FROM box_records WHERE session_id=? AND status!='manual'", (session_id,))
    conn.commit()
    # Pass 1: read every page of both documents (embedded PDF text, else OCR).
    read_pages = []
    for doc in docs:
        path = Path(doc["filepath"])
        if not path.is_file():
            continue
        if path.suffix.lower() == ".pdf":
            pages = pdf_page_images(str(path), dpi=config.RENDER_DPI)
        else:
            image = load_image(path)
            if image is None:
                continue
            pages = [{"page": 1, "image": image, "width": image.shape[1], "height": image.shape[0],
                      "text": ""}]
        for page in pages:
            text = page["text"].strip()
            method = "embedded_pdf"
            confidence = 1.0
            segments = OCR.ocr_page(page["image"])
            for segment in segments:
                annotation_count += 1
                conn.execute("""INSERT INTO extracted_fields(session_id,document_id,field_name,
original_value,normalized_value,source_document,page_number,bounding_box,
extraction_method,confidence,ambiguity,verification_status)
VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""", (
                    session_id, doc["id"], "ocr_text", segment["text"],
                    normalize_identifier(segment["text"]), doc["filename"], page["page"],
                    json.dumps(segment["box"]), "local_rapidocr", segment["conf"], "", "extracted"))
            if len(text) < 20:
                text = " ".join(s["text"] for s in segments)
                method = "local_rapidocr"
                confidence = sum(s["conf"] for s in segments) / len(segments) if segments else 0.0
            page.pop("image", None)  # free memory before the next page
            read_pages.append((doc, page, text, method, confidence, segments))

    # Master records: the ones the operator picked, otherwise detect them from the text.
    master_rows = session_masters(conn, session)
    auto_detected = []
    if not master_rows:
        auto_detected = detect_masters(conn, [item[2] for item in read_pages])
        if auto_detected:
            link_masters(conn, session_id, auto_detected)
            master_rows = auto_detected
    master_by_kit = {normalize_identifier(row["kit_part_number"]): row for row in master_rows}

    # Pass 2: identifiers and box sequences per page.
    for doc, page, text, method, confidence, segments in read_pages:
            fields = extract_text_fields(text, page["page"], master_rows, method, confidence)
            page_kits = {}
            for field in fields:
                if field["field_name"] == "kit_part_number":
                    page_kits.setdefault(field["normalized_value"], field["original_value"])
                conn.execute("""INSERT INTO extracted_fields(session_id,document_id,field_name,
original_value,normalized_value,source_document,page_number,bounding_box,
extraction_method,confidence,ambiguity,verification_status)
VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""", (session_id, doc["id"], field["field_name"],
                    field["original_value"], field["normalized_value"], doc["filename"],
                    field["page_number"], json.dumps(field["bounding_box"]),
                    field["extraction_method"], field["confidence"], "", field["verification_status"]))
                extracted_count += 1

            page_sequences = set()
            for match in BOX_SEQUENCE.finditer(text):
                current, total = int(match.group(1)), int(match.group(2))
                if current < 1 or total < 1 or current > total or total > 500:
                    continue  # not a box sequence (e.g. a ratio or a fragment of a date)
                kit = next(iter(page_kits.values())) if len(page_kits) == 1 else ""
                if not kit and len(master_rows) == 1:
                    kit = master_rows[0]["kit_part_number"] or ""
                # The same label text read twice on one page is one box, not a duplicate.
                if (normalize_identifier(kit), current, total) in page_sequences:
                    continue
                page_sequences.add((normalize_identifier(kit), current, total))
                matching_master = master_by_kit.get(normalize_identifier(kit), {})
                if matching_master:
                    kit = matching_master.get("kit_part_number") or kit  # show master spelling
                order_number = matching_master.get("order_number", "")
                model_number = matching_master.get("model_number", "")
                sequence_pattern = re.compile(
                    rf"(?<!\d){current}\s*(?:/|OF)\s*{total}(?!\d)", re.I
                )
                annotation = next((s for s in segments if sequence_pattern.search(s["text"])), None)
                record = {"kit_part_number": kit, "order_number": order_number,
                          "model_number": model_number,
                          "current_box": current, "total_boxes": total, "original_identifier": match.group(0),
                          "page_number": page["page"], "confidence": confidence}
                all_boxes[doc["document_type"]].append(record)
                conn.execute("""INSERT INTO box_records(session_id,document_id,document_type,kit_part_number,
order_number,model_number,current_box,total_boxes,original_identifier,page_number,bounding_box,confidence,status)
VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""", (session_id, doc["id"], doc["document_type"], kit,
                    order_number, model_number, current, total, match.group(0), page["page"],
                    json.dumps(annotation["box"] if annotation else []), confidence, "extracted"))

    conn.execute("DELETE FROM reconciliation_results WHERE session_id=?", (session_id,))
    conn.execute(
        """UPDATE verification_sessions SET status='draft',overall_status='REVIEW REQUIRED',
dispatch_status='PENDING',comparison_json=NULL,updated_at=CURRENT_TIMESTAMP WHERE id=?""",
        (session_id,),
    )
    conn.commit()
    conn.close()
    return jsonify({"extracted_fields": extracted_count, "annotations": annotation_count, "boxes": all_boxes,
                    "auto_detected_masters": auto_detected})

@app.post("/api/sessions/<int:session_id>/boxes/manual")
def save_manual_boxes(session_id):
    session = session_or_404(session_id)
    if not session:
        return jsonify({"error": "Invalid verification session"}), 404
    body = request.get_json(silent=True) or {}
    document_type = body.get("document_type")
    records = body.get("records", [])
    if document_type not in ("internal", "customer") or not isinstance(records, list):
        return jsonify({"error": "Choose a document type and provide a list of manual box entries."}), 400

    conn = get_db()
    if body.get("clear_manual") is True:
        conn.execute(
            "DELETE FROM box_records WHERE session_id=? AND document_type=? AND status='manual'",
            (session_id, document_type),
        )
        conn.commit()
        conn.close()
        return jsonify({"document_type": document_type, "box_count": 0, "source": "manual"})
    masters = rows_to_dicts(conn.execute(
        """SELECT m.* FROM master_records m
JOIN verification_session_master_records sm ON sm.master_record_id=m.id
WHERE sm.session_id=?""",
        (session_id,),
    ).fetchall())
    if not masters and session.get("master_record_id"):
        row = conn.execute(
            "SELECT * FROM master_records WHERE id=?", (session["master_record_id"],)
        ).fetchone()
        masters = [dict(row)] if row else []
    master_by_kit = {
        normalize_identifier(master["kit_part_number"]): master for master in masters
    }

    prepared = []
    for index, record in enumerate(records, start=1):
        if not isinstance(record, dict):
            conn.close()
            return jsonify({"error": f"Entry {index} is not valid."}), 400
        kit = str(record.get("kit_part_number", "")).strip()
        if not kit and len(masters) == 1:
            kit = str(masters[0].get("kit_part_number") or "")
        master = master_by_kit.get(normalize_identifier(kit))
        if not master:
            conn.close()
            return jsonify({"error": "Manual entry needs the master record: select the order / kit in step 1 first."
                            if not masters else
                            f"Entry {index}: select a kit part number from this verification's master records."}), 422
        raw_sequences = record.get("box_sequences", "")
        if isinstance(raw_sequences, list):
            tokens = [str(value).strip() for value in raw_sequences]
        else:
            tokens = [token.strip() for token in re.split(r"[,;\n]+", str(raw_sequences))]
        tokens = [token for token in tokens if token]
        if not tokens:
            conn.close()
            return jsonify({"error": f"Entry {index}: enter at least one box sequence (for example 1/3, 2/3)."}), 422
        for token in tokens:
            match = re.fullmatch(r"(\d+)\s*(?:/|of)\s*(\d+)", token, re.I)
            if not match:
                conn.close()
                return jsonify({"error": f"Entry {index}: '{token}' is not a valid box sequence. Use current/total."}), 422
            current, total = int(match.group(1)), int(match.group(2))
            if current < 1 or total < 1 or current > total:
                conn.close()
                return jsonify({"error": f"Entry {index}: '{token}' is outside its declared box sequence."}), 422
            prepared.append((kit, master, current, total, token))

    previous_documents = rows_to_dicts(conn.execute(
        "SELECT id,filepath,page_count FROM uploaded_documents WHERE session_id=? AND document_type=?",
        (session_id, document_type),
    ).fetchall())
    for document in previous_documents:
        conn.execute("DELETE FROM extracted_fields WHERE document_id=?", (document["id"],))
    conn.execute(
        "DELETE FROM uploaded_documents WHERE session_id=? AND document_type=?",
        (session_id, document_type),
    )
    conn.execute(
        "DELETE FROM box_records WHERE session_id=? AND document_type=? AND status='manual'",
        (session_id, document_type),
    )
    conn.executemany(
        """INSERT INTO box_records(session_id,document_type,kit_part_number,order_number,model_number,
current_box,total_boxes,original_identifier,confidence,status)
VALUES(?,?,?,?,?,?,?,?,?,?)""",
        [(session_id, document_type, kit, master.get("order_number", ""),
          master.get("model_number", ""), current, total, original, 1.0, "manual")
         for kit, master, current, total, original in prepared],
    )
    conn.execute(
        """UPDATE verification_sessions SET status='draft',overall_status='REVIEW REQUIRED',
dispatch_status='PENDING',updated_at=CURRENT_TIMESTAMP WHERE id=?""",
        (session_id,),
    )
    conn.execute("DELETE FROM reconciliation_results WHERE session_id=?", (session_id,))
    conn.commit()
    conn.close()
    upload_root = config.UPLOAD_DIR.resolve()
    for document in previous_documents:
        path = Path(document["filepath"]).resolve()
        if path.is_relative_to(upload_root):
            path.unlink(missing_ok=True)
        for page in range(1, document["page_count"] + 1):
            (config.UPLOAD_DIR / f"{document['id']}_p{page}.png").unlink(missing_ok=True)
    return jsonify({"document_type": document_type, "box_count": len(prepared), "source": "manual"})

@app.post("/api/sessions/<int:session_id>/reconcile")
def reconcile_session(session_id):
    session = session_or_404(session_id)
    if not session:
        return jsonify({"error": "Invalid verification session"}), 404
    conn = get_db()
    masters = session_masters(conn, session)
    internal = rows_to_dicts(conn.execute("SELECT * FROM box_records WHERE session_id=? AND document_type='internal'", (session_id,)).fetchall())
    customer = rows_to_dicts(conn.execute("SELECT * FROM box_records WHERE session_id=? AND document_type='customer'", (session_id,)).fetchall())
    if not internal and not customer:
        conn.close()
        return jsonify({"error": "No box numbers yet. Upload both documents and press 'Read both documents' first."}), 409

    # 1) Assigned label document vs customer document.
    doc_fields = rows_to_dicts(conn.execute(
        """SELECT f.field_name,f.original_value,f.normalized_value,d.document_type
FROM extracted_fields f JOIN uploaded_documents d ON d.id=f.document_id
WHERE f.session_id=? AND f.field_name!='ocr_text'""", (session_id,)).fetchall())
    comparison = compare_documents(internal, customer, doc_fields)

    # 2) Both documents vs master data.
    if masters:
        results, overall = reconcile(masters, internal, customer, session["key_mode"])
    else:
        results, overall = [{
            "order_number": "", "kit_part_number": "", "model_number": "", "expected_quantity": None,
            "internal_quantity": len(internal), "customer_quantity": len(customer),
            "missing_boxes": [], "duplicate_boxes": [], "invalid_boxes": [], "status": "REVIEW REQUIRED",
            "details": "No master record found for these documents. Select the order in step 2 "
                       "(or import it on the Master data page) and verify again.",
        }], "REVIEW REQUIRED"
    if not comparison["match"]:
        results.append({
            "order_number": "", "kit_part_number": "Operator vs customer doc", "model_number": "",
            "expected_quantity": None, "internal_quantity": len(internal), "customer_quantity": len(customer),
            "missing_boxes": [], "duplicate_boxes": [], "invalid_boxes": [], "status": "NOT OK",
            "details": "; ".join(comparison["problems"]),
        })
        overall = "NOT OK"

    detected_fields = conn.execute(
        """SELECT f.field_name,f.normalized_value,f.document_id,f.page_number,d.document_type
FROM extracted_fields f
JOIN uploaded_documents d ON d.id=f.document_id
WHERE f.session_id=? AND f.field_name IN
('order_number','kit_part_number','model_number','batch_number','material_number')""",
        (session_id,),
    ).fetchall()
    masters_by_kit = {
        normalize_identifier(master.get("kit_part_number")): master for master in masters
    }
    kits_by_page = {}
    for field in detected_fields:
        if field["field_name"] == "kit_part_number":
            kits_by_page[(field["document_id"], field["page_number"])] = normalize_identifier(field["normalized_value"])
    mismatches_by_kit = {}
    for field in detected_fields:
        kit_key = (
            normalize_identifier(field["normalized_value"])
            if field["field_name"] == "kit_part_number"
            else kits_by_page.get((field["document_id"], field["page_number"]), "")
        )
        expected_master = masters_by_kit.get(kit_key)
        expected = normalize_identifier(expected_master.get(field["field_name"])) if expected_master else ""
        detected = normalize_identifier(field["normalized_value"])
        if expected and detected and expected != detected:
            label = {
                "internal": "Assigned label",
                "customer": "Customer document",
            }.get(field["document_type"], "Document")
            message = f"{label} {field['field_name'].replace('_', ' ')} does not match master data"
            mismatches_by_kit.setdefault(kit_key, set()).add(message)
    if mismatches_by_kit and results:
        for result in results:
            messages = mismatches_by_kit.get(normalize_identifier(result.get("kit_part_number")), set())
            if messages:
                previous = result.get("details") if result.get("status") != "OK" else ""
                result["status"] = "NOT OK"
                result["details"] = "; ".join(filter(None, [previous, *sorted(messages)]))
        overall = "NOT OK"

    conn.execute("DELETE FROM reconciliation_results WHERE session_id=?", (session_id,))
    for result in results:
        conn.execute("""INSERT INTO reconciliation_results(session_id,order_number,kit_part_number,model_number,
expected_quantity,internal_quantity,customer_quantity,missing_boxes,duplicate_boxes,invalid_boxes,status,details)
VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""", (session_id, result.get("order_number", ""), result.get("kit_part_number", ""),
            result.get("model_number", ""), result.get("expected_quantity"), result.get("internal_quantity", 0),
            result.get("customer_quantity", 0), json.dumps(result.get("missing_boxes", [])),
            json.dumps(result.get("duplicate_boxes", [])), json.dumps(result.get("invalid_boxes", [])),
            result["status"], result["details"]))
    conn.execute("""UPDATE verification_sessions SET status='complete',overall_status=?,
dispatch_status='PENDING',comparison_json=?,updated_at=CURRENT_TIMESTAMP WHERE id=?""",
                 (overall, json.dumps(comparison, ensure_ascii=False), session_id))
    conn.commit()
    conn.close()
    return jsonify({"overall_status": overall, "results": results, "comparison": comparison})

@app.get("/api/sessions/<int:session_id>")
def session_detail(session_id):
    conn = get_db()
    session = session_or_404(session_id)
    if not session:
        conn.close()
        return jsonify({"error": "Session not found"}), 404
    session["documents"] = rows_to_dicts(conn.execute("SELECT * FROM uploaded_documents WHERE session_id=?", (session_id,)).fetchall())
    if session.get("master_record_id"):
        master = conn.execute("SELECT * FROM master_records WHERE id=?", (session["master_record_id"],)).fetchone()
        session["master_record"] = dict(master) if master else None
    session["master_records"] = rows_to_dicts(conn.execute(
        """SELECT m.* FROM master_records m
JOIN verification_session_master_records sm ON sm.master_record_id=m.id
WHERE sm.session_id=? ORDER BY m.id""",
        (session_id,),
    ).fetchall())
    if not session["master_records"] and session.get("master_record"):
        session["master_records"] = [session["master_record"]]
    try:
        session["comparison"] = json.loads(session.pop("comparison_json") or "null")
    except ValueError:
        session["comparison"] = None
    session["fields"] = rows_to_dicts(conn.execute("SELECT * FROM extracted_fields WHERE session_id=?", (session_id,)).fetchall())
    session["boxes"] = rows_to_dicts(conn.execute("SELECT * FROM box_records WHERE session_id=?", (session_id,)).fetchall())
    session["results"] = rows_to_dicts(conn.execute("SELECT * FROM reconciliation_results WHERE session_id=?", (session_id,)).fetchall())
    conn.close()
    return jsonify(session)

@app.post("/api/sessions/<int:session_id>/dispatch")
def update_dispatch_status(session_id):
    session = session_or_404(session_id)
    if not session:
        return jsonify({"error": "Verification session not found."}), 404
    body = request.get_json(silent=True) or {}
    action = body.get("action")
    if action not in ("approve", "block"):
        return jsonify({"error": "Choose approve or block for dispatch."}), 400
    if action == "approve" and session.get("overall_status") != "READY TO DISPATCH":
        return jsonify({"error": "Dispatch approval is only allowed after every verification check passes."}), 409
    status = "APPROVED" if action == "approve" else "BLOCKED"
    conn = get_db()
    conn.execute(
        "UPDATE verification_sessions SET dispatch_status=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
        (status, session_id),
    )
    conn.commit()
    conn.close()
    return jsonify({"dispatch_status": status})

@app.post("/api/sessions/<int:session_id>/clear")
def clear_session(session_id):
    if not session_or_404(session_id):
        return jsonify({"error": "Verification session not found."}), 404
    conn = get_db()
    documents = rows_to_dicts(conn.execute(
        "SELECT id,filepath,page_count FROM uploaded_documents WHERE session_id=?",
        (session_id,),
    ).fetchall())
    conn.execute("DELETE FROM extracted_fields WHERE session_id=?", (session_id,))
    conn.execute("DELETE FROM box_records WHERE session_id=?", (session_id,))
    conn.execute("DELETE FROM reconciliation_results WHERE session_id=?", (session_id,))
    conn.execute("DELETE FROM manual_corrections WHERE session_id=?", (session_id,))
    conn.execute("DELETE FROM uploaded_documents WHERE session_id=?", (session_id,))
    conn.execute(
        """UPDATE verification_sessions SET status='draft',overall_status='REVIEW REQUIRED',
dispatch_status='PENDING',updated_at=CURRENT_TIMESTAMP WHERE id=?""",
        (session_id,),
    )
    conn.commit()
    conn.close()
    upload_root = config.UPLOAD_DIR.resolve()
    for document in documents:
        path = Path(document["filepath"]).resolve()
        if path.is_relative_to(upload_root):
            path.unlink(missing_ok=True)
        for page in range(1, document["page_count"] + 1):
            (config.UPLOAD_DIR / f"{document['id']}_p{page}.png").unlink(missing_ok=True)
    return jsonify({"cleared": True})

@app.get("/api/documents/<int:document_id>/preview/<int:page>")
def document_preview(document_id, page):
    conn = get_db()
    row = conn.execute("SELECT * FROM uploaded_documents WHERE id=?", (document_id,)).fetchone()
    conn.close()
    if not row:
        return jsonify({"error": "Document not found"}), 404
    path = Path(row["filepath"])
    preview = config.UPLOAD_DIR / f"{document_id}_p{page}.png"
    if not path.is_file():
        return jsonify({"error": "Document file is missing"}), 404
    if path.suffix.lower() == ".pdf":
        save_page_preview(str(path), page, preview)
    elif path.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".bmp"):
        preview = path
    else:  # TIFF etc. are not shown by browsers: convert once to PNG
        if not preview.is_file():
            cv2.imencode(".png", load_image(path))[1].tofile(str(preview))
    mimetypes = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                 ".webp": "image/webp", ".bmp": "image/bmp"}
    return send_file(preview, mimetype=mimetypes.get(preview.suffix.lower(), "image/png"))

@app.post("/api/corrections")
def correction():
    body = request.get_json(force=True)
    conn = get_db()
    conn.execute("""INSERT INTO manual_corrections(session_id,document_id,field_name,old_value,corrected_value,page_number,bounding_box)
VALUES(?,?,?,?,?,?,?)""", (body["session_id"], body["document_id"], body["field_name"], body.get("old_value", ""),
                           body["corrected_value"], body.get("page_number", 1),
                           json.dumps(body.get("bounding_box", []))))
    conn.commit()
    conn.close()
    return jsonify({"saved": True})

@app.get("/api/reports/<int:session_id>/<format>")
def report(session_id, format):
    if format not in ("csv", "xlsx"):
        return jsonify({"error": "Choose CSV or XLSX."}), 400
    conn = get_db()
    rows = rows_to_dicts(conn.execute("SELECT * FROM reconciliation_results WHERE session_id=?", (session_id,)).fetchall())
    conn.close()
    excel_path, csv_path = export_reconciliation(rows, config.REPORT_DIR, session_id)
    return send_file(excel_path if format == "xlsx" else csv_path,
                     as_attachment=True, download_name=excel_path.name if format == "xlsx" else csv_path.name)

@app.get("/results")
def results_page():
    sessions = fetch_history_rows()
    return render_template("results.html", sessions=sessions)

@app.get("/api/history/export/<format>")
def export_history(format):
    if format not in ("csv", "xlsx"):
        return jsonify({"error": "Choose CSV or XLSX for history export."}), 400
    rows = filter_history_rows(fetch_history_rows(), request.args)
    columns = [
        "id", "name", "created_at", "updated_at", "assigned_by", "shift_name",
        "cm_number", "order_number", "kit_part_number", "model_number",
        "verification_method", "overall_status", "dispatch_status",
    ]
    frame = pd.DataFrame([{column: row.get(column, "") for column in columns} for row in rows])
    if format == "xlsx":
        stream = io.BytesIO()
        frame.to_excel(stream, index=False)
        stream.seek(0)
        return send_file(
            stream, as_attachment=True, download_name="verification_history.xlsx",
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
    stream = io.StringIO(newline="")
    frame.to_csv(stream, index=False, quoting=csv.QUOTE_MINIMAL)
    return send_file(
        io.BytesIO(stream.getvalue().encode("utf-8-sig")), as_attachment=True,
        download_name="verification_history.csv", mimetype="text/csv; charset=utf-8",
    )

@app.get("/ocr")
def ocr_page():
    return jsonify(OCR.health())

@app.get("/system")
def system_page():
    return render_template("system.html", health=OCR.health())

if __name__ == "__main__":
    master_sync.start_scheduler()
    for url in tablet_urls():
        print(f" * iPad / tablet on the same Wi-Fi: open {url}")
    app.run(host=config.HOST, port=config.PORT, debug=False)
