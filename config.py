from pathlib import Path
import os

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
UPLOAD_DIR = BASE_DIR / "uploads"
REPORT_DIR = BASE_DIR / "reports"
LOG_DIR = BASE_DIR / "logs"
MODELS_DIR = BASE_DIR / "models"
PADDLE_MODELS_DIR = MODELS_DIR / "paddleocr"
PADDLE_DET_MODEL_DIR = PADDLE_MODELS_DIR / "PP-OCRv5_server_det"
PADDLE_REC_MODEL_DIR = PADDLE_MODELS_DIR / "PP-OCRv5_server_rec"
DB_PATH = Path(os.environ.get("KBV_DB_PATH") or DATA_DIR / "zf_kit_verification.sqlite3")
KIT_LABEL_WORKBOOK_PATH = BASE_DIR / "sample_data" / "Kit label.xlsx"
OFFLINE_MODE = True
OCR_ENGINE = "auto"
LOCALDOC_MODELS = str(MODELS_DIR)
LOCALDOC_FONT_FILE = os.environ.get("ZF_FONT_FILE")
# 0.0.0.0 = reachable from iPads / phones on the same Wi-Fi network.
# Set KBV_HOST=127.0.0.1 to allow this PC only.
HOST = os.environ.get("KBV_HOST", "0.0.0.0")
PORT = int(os.environ.get("KBV_PORT", 5000))
MAX_UPLOAD_MB = 100
# Master data freshness: operators are alerted when the last master import is older
# than this (editable on the Master data page; this is the default).
MASTER_MAX_AGE_HOURS = float(os.environ.get("KBV_MASTER_MAX_AGE_HOURS", 24))
# Automatic master refresh: how often the configured master file is checked for changes.
MASTER_CHECK_INTERVAL_MINUTES = float(os.environ.get("KBV_MASTER_CHECK_MINUTES", 15))
RENDER_DPI = 150

for directory in (DATA_DIR, UPLOAD_DIR, REPORT_DIR, LOG_DIR, PADDLE_DET_MODEL_DIR, PADDLE_REC_MODEL_DIR):
    directory.mkdir(parents=True, exist_ok=True)
