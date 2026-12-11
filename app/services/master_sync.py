"""Master data freshness and automatic refresh.

- freshness(): how old the last master import is; stale when older than the limit
  (default 24 h, editable). Operators see an alert while the data is stale.
- sync_master_file(): re-imports the configured master Excel (for example the daily
  SAP VL02N export on a shared folder) when that file has changed since the last
  automatic import. A background thread calls it every few minutes.
"""
import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import config
from db import get_db
from excel_service import REQUIRED_FIELDS, guess_mapping, import_mapped_excel, read_excel_columns

IMPORTED_STATUSES = ("imported", "auto-imported")
_sync_lock = threading.Lock()


# ---------- settings ----------
def get_setting(conn, key, default=None):
    row = conn.execute("SELECT value FROM app_settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row and row["value"] is not None else default


def set_setting(conn, key, value):
    conn.execute(
        "INSERT INTO app_settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, None if value is None else str(value)),
    )


def max_age_hours(conn):
    try:
        return float(get_setting(conn, "master_max_age_hours", config.MASTER_MAX_AGE_HOURS))
    except (TypeError, ValueError):
        return config.MASTER_MAX_AGE_HOURS


# ---------- records ----------
def save_master_records(conn, records):
    """Insert new order+kit rows, update existing ones. Returns how many existed."""
    duplicates = 0
    for record in records:
        existing = conn.execute(
            """SELECT id FROM master_records
WHERE UPPER(TRIM(order_number))=UPPER(TRIM(?)) AND UPPER(TRIM(kit_part_number))=UPPER(TRIM(?))""",
            (record["order_number"], record["kit_part_number"]),
        ).fetchone()
        values = (record["model_number"], record["expected_box_quantity"], record["batch_number"],
                  record["material_number"], record["description"], record.get("demo", 0))
        if existing:
            duplicates += 1
            conn.execute("""UPDATE master_records SET model_number=?,expected_box_quantity=?,batch_number=?,
material_number=?,description=?,demo=? WHERE id=?""", (*values, existing["id"]))
        else:
            conn.execute("""INSERT INTO master_records(model_number,expected_box_quantity,batch_number,
material_number,description,demo,order_number,kit_part_number) VALUES(?,?,?,?,?,?,?,?)""",
                         (*values, record["order_number"], record["kit_part_number"]))
    return duplicates


# ---------- freshness ----------
def _parse_utc(text):
    return datetime.strptime(text[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)


def freshness(conn=None):
    own = conn is None
    conn = conn or get_db()
    try:
        limit = max_age_hours(conn)
        count = conn.execute("SELECT COUNT(*) FROM master_records").fetchone()[0]
        placeholders = ",".join("?" for _ in IMPORTED_STATUSES)
        row = conn.execute(
            f"SELECT MAX(created_at) FROM master_import_history WHERE status IN ({placeholders})",
            IMPORTED_STATUSES,
        ).fetchone()
        last = row[0] if row else None
        age = None
        last_local = None
        if last:
            last_dt = _parse_utc(last)
            age = (datetime.now(timezone.utc) - last_dt).total_seconds() / 3600
            last_local = last_dt.astimezone().strftime("%d %b %Y %H:%M")
        auto_file = get_setting(conn, "master_auto_file", "") or ""
        stale = count > 0 and (age is None or age >= limit)
        if count == 0:
            message = "No master data. Import the master Excel before verifying shipments."
        elif stale:
            message = (f"Master data is {age:.0f} hours old (last import {last_local}). "
                       f"It must be refreshed every {limit:g} hours. Import today's master Excel before verifying."
                       if age is not None else "Master data has no import date. Import today's master Excel.")
        else:
            message = f"Master data imported {last_local} ({age:.1f} h ago)."
        return {
            "has_data": count > 0,
            "record_count": count,
            "last_import": last,
            "last_import_local": last_local,
            "age_hours": None if age is None else round(age, 2),
            "max_age_hours": limit,
            "stale": stale,
            "ok": count > 0 and not stale,
            "message": message,
            "auto_file": auto_file,
            "auto_enabled": bool(auto_file),
            "last_sync": get_setting(conn, "master_last_sync", ""),
            "last_sync_result": get_setting(conn, "master_last_sync_result", ""),
        }
    finally:
        if own:
            conn.close()


# ---------- automatic refresh ----------
def _last_manual_mapping(conn):
    rows = conn.execute(
        "SELECT mapping_json FROM master_import_history WHERE status IN ('imported','auto-imported') ORDER BY id DESC LIMIT 20"
    ).fetchall()
    for row in rows:
        try:
            mapping = json.loads(row["mapping_json"] or "{}")
        except ValueError:
            continue
        if isinstance(mapping, dict) and all(mapping.get(f) for f in REQUIRED_FIELDS):
            return mapping
    return None


def sync_master_file(force=False):
    """Import the configured master file if it changed since the last automatic import.
    Returns a dict describing what happened. Never raises."""
    with _sync_lock:
        conn = get_db()
        now_local = datetime.now().strftime("%d %b %Y %H:%M")
        try:
            path_text = get_setting(conn, "master_auto_file", "")
            if not path_text:
                return {"status": "disabled", "message": "Automatic refresh is off (no master file set)."}
            path = Path(path_text)
            if not path.is_file():
                result = {"status": "error", "message": f"Master file not found: {path}"}
            else:
                mtime = str(os.path.getmtime(path))
                if not force and get_setting(conn, "master_auto_mtime") == mtime:
                    return {"status": "unchanged", "message": "Master file has not changed since the last import."}
                columns, _ = read_excel_columns(path)
                mapping = _last_manual_mapping(conn)
                if not mapping or any(c not in columns for c in mapping.values() if c):
                    mapping = guess_mapping(columns)
                records = import_mapped_excel(path, mapping)
                duplicates = save_master_records(conn, records)
                conn.execute(
                    "INSERT INTO master_import_history(filename,record_count,mapping_json,duplicate_count,status) VALUES(?,?,?,?,?)",
                    (path.name, len(records), json.dumps(mapping), duplicates, "auto-imported"),
                )
                set_setting(conn, "master_auto_mtime", mtime)
                result = {"status": "imported", "imported": len(records), "updated": duplicates,
                          "message": f"Imported {len(records)} rows from {path.name} ({duplicates} updated)."}
        except Exception as exc:  # keep the scheduler alive; show the reason on the Master page
            result = {"status": "error", "message": f"Automatic import failed: {exc}"}
        set_setting(conn, "master_last_sync", now_local)
        set_setting(conn, "master_last_sync_result", result["message"])
        conn.commit()
        conn.close()
        return result


def start_scheduler():
    """Check the master file every MASTER_CHECK_INTERVAL_MINUTES in a daemon thread."""
    def loop():
        while True:
            try:
                sync_master_file()
            except Exception:
                pass
            time.sleep(max(60, config.MASTER_CHECK_INTERVAL_MINUTES * 60))

    thread = threading.Thread(target=loop, name="master-sync", daemon=True)
    thread.start()
    return thread
