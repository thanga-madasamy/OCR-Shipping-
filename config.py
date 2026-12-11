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
HOST = "127.0.0.1"
PORT = 5000
MAX_UPLOAD_MB = 100
RENDER_DPI = 150

for directory in (DATA_DIR, UPLOAD_DIR, REPORT_DIR, LOG_DIR, PADDLE_DET_MODEL_DIR, PADDLE_REC_MODEL_DIR):
    directory.mkdir(parents=True, exist_ok=True)
