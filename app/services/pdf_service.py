"""Render PDF pages to images (for OCR) and PNG previews (for the browser)."""
from pathlib import Path

import fitz
import numpy as np


def _pixmap_to_bgr(pix):
    arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
    if pix.n == 4:
        arr = arr[:, :, :3]
    return np.ascontiguousarray(arr[:, :, ::-1])  # RGB -> BGR for OpenCV


def pdf_page_images(path, dpi=150):
    pages = []
    with fitz.open(path) as doc:
        for index, page in enumerate(doc, start=1):
            pix = page.get_pixmap(dpi=dpi, alpha=False)
            pages.append({
                "page": index,
                "image": _pixmap_to_bgr(pix),
                "width": pix.width,
                "height": pix.height,
                "text": page.get_text("text") or "",
            })
    return pages


def save_page_preview(path, page_number, output, dpi=150):
    output = Path(output)
    if output.is_file():
        return output
    with fitz.open(path) as doc:
        page_number = max(1, min(int(page_number), doc.page_count))
        doc[page_number - 1].get_pixmap(dpi=dpi, alpha=False).save(str(output))
    return output
