"""Camera scans: turn phone / iPad photos into clean document pages.

- normalize_photo(): applies the EXIF rotation (iPad photos are often stored sideways),
  converts to RGB and shrinks very large photos so OCR stays fast.
- build_scan_pdf(): joins several photos (and/or PDFs) into one multi-page PDF, so a
  document photographed page by page is stored and read as a single document.
"""
import io
from datetime import datetime
from pathlib import Path

import pymupdf as fitz
from PIL import Image, ImageOps

MAX_SIDE = 2600   # pixels; enough for label text, keeps OCR around 3 s per page
PAGE_DPI = 150    # must match config.RENDER_DPI so a photo page renders at its own size
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".webp")


def normalize_photo(data: bytes) -> tuple[bytes, int, int]:
    """Return (jpeg_bytes, width, height) upright and at most MAX_SIDE on the long side."""
    with Image.open(io.BytesIO(data)) as img:
        img = ImageOps.exif_transpose(img)
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        img.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)
        out = io.BytesIO()
        img.save(out, "JPEG", quality=90, optimize=True)
        return out.getvalue(), img.width, img.height


def needs_normalizing(data: bytes) -> bool:
    """True when a photo is rotated by EXIF or larger than MAX_SIDE."""
    try:
        with Image.open(io.BytesIO(data)) as img:
            orientation = img.getexif().get(0x0112, 1)
            return orientation not in (0, 1) or max(img.size) > MAX_SIDE
    except Exception:
        return False


def build_scan_pdf(parts: list[tuple[str, bytes]], target: Path) -> int:
    """Write parts [(filename, bytes)] into one PDF at target. Returns the page count."""
    doc = fitz.open()
    try:
        for name, data in parts:
            ext = Path(name).suffix.lower()
            if ext == ".pdf":
                with fitz.open(stream=data, filetype="pdf") as src:
                    doc.insert_pdf(src)
            elif ext in IMAGE_EXTS:
                try:
                    jpeg, width, height = normalize_photo(data)
                except Exception:
                    raise ValueError(f"{name} is not a readable photo. Take that page again.") from None
                page = doc.new_page(width=width * 72 / PAGE_DPI, height=height * 72 / PAGE_DPI)
                page.insert_image(page.rect, stream=jpeg)
            else:
                raise ValueError(f"{name}: unsupported file type")
        if doc.page_count == 0:
            raise ValueError("no pages")
        doc.save(target, garbage=3, deflate=True)
        return doc.page_count
    finally:
        doc.close()


def scan_filename(count: int) -> str:
    return f"camera_scan_{datetime.now():%Y%m%d_%H%M%S}_{count}p.pdf"
