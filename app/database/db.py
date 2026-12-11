"""SQLite storage for the kit box verification system."""
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import config  # noqa: E402

SCHEMA = """
CREATE TABLE IF NOT EXISTS master_records(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_number TEXT NOT NULL DEFAULT '',
    kit_part_number TEXT NOT NULL DEFAULT '',
    model_number TEXT NOT NULL DEFAULT '',
    expected_box_quantity INTEGER NOT NULL DEFAULT 1,
    batch_number TEXT DEFAULT '',
    material_number TEXT DEFAULT '',
    description TEXT DEFAULT '',
    demo INTEGER DEFAULT 0,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS master_import_history(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    filename TEXT,
    record_count INTEGER DEFAULT 0,
    mapping_json TEXT,
    duplicate_count INTEGER DEFAULT 0,
    status TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS verification_sessions(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT,
    status TEXT DEFAULT 'draft',
    overall_status TEXT DEFAULT 'REVIEW REQUIRED',
    dispatch_status TEXT DEFAULT 'PENDING',
    key_mode TEXT DEFAULT 'order_kit',
    master_record_id INTEGER,
    assigned_by TEXT DEFAULT '',
    shift_name TEXT DEFAULT '',
    cm_number TEXT DEFAULT '',
    shift_email TEXT DEFAULT '',
    comparison_json TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS verification_session_master_records(
    session_id INTEGER NOT NULL,
    master_record_id INTEGER NOT NULL,
    PRIMARY KEY(session_id, master_record_id)
);
CREATE TABLE IF NOT EXISTS uploaded_documents(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL,
    document_type TEXT NOT NULL,
    filename TEXT,
    filepath TEXT,
    page_count INTEGER DEFAULT 1,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS extracted_fields(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER,
    document_id INTEGER,
    field_name TEXT,
    original_value TEXT,
    normalized_value TEXT,
    source_document TEXT,
    page_number INTEGER,
    bounding_box TEXT,
    extraction_method TEXT,
    confidence REAL,
    ambiguity TEXT,
    verification_status TEXT
);
CREATE TABLE IF NOT EXISTS box_records(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER,
    document_id INTEGER,
    document_type TEXT,
    kit_part_number TEXT,
    order_number TEXT,
    model_number TEXT,
    current_box INTEGER,
    total_boxes INTEGER,
    original_identifier TEXT,
    page_number INTEGER,
    bounding_box TEXT,
    confidence REAL,
    status TEXT
);
CREATE TABLE IF NOT EXISTS reconciliation_results(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER,
    order_number TEXT,
    kit_part_number TEXT,
    model_number TEXT,
    expected_quantity INTEGER,
    internal_quantity INTEGER,
    customer_quantity INTEGER,
    missing_boxes TEXT,
    duplicate_boxes TEXT,
    invalid_boxes TEXT,
    status TEXT,
    details TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS manual_corrections(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER,
    document_id INTEGER,
    field_name TEXT,
    old_value TEXT,
    corrected_value TEXT,
    page_number INTEGER,
    bounding_box TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS kit_label_workbooks(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    filename TEXT,
    filepath TEXT,
    sheet_count INTEGER,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS kit_label_sheets(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workbook_id INTEGER,
    sheet_name TEXT,
    visibility TEXT,
    raw_rows_json TEXT,
    preview_rows_json TEXT,
    header_row INTEGER,
    detected_columns_json TEXT
);
CREATE TABLE IF NOT EXISTS kit_label_records(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workbook_id INTEGER,
    sheet_id INTEGER,
    source_rows_json TEXT,
    source_cells_json TEXT,
    fields_json TEXT,
    review_flags_json TEXT,
    selected INTEGER DEFAULT 0,
    master_record_id INTEGER
);
CREATE TABLE IF NOT EXISTS app_settings(
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE INDEX IF NOT EXISTS idx_master_keys ON master_records(order_number, kit_part_number);
CREATE INDEX IF NOT EXISTS idx_boxes_session ON box_records(session_id, document_type);
CREATE INDEX IF NOT EXISTS idx_fields_session ON extracted_fields(session_id);
"""


def get_db():
    conn = sqlite3.connect(config.DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db():
    conn = get_db()
    conn.executescript(SCHEMA)
    # Migrations for databases created by older versions.
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(verification_sessions)")}
    if "comparison_json" not in columns:
        conn.execute("ALTER TABLE verification_sessions ADD COLUMN comparison_json TEXT")
    conn.commit()
    conn.close()
