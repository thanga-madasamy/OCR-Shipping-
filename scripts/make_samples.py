"""Generate sample data in sample_data/:
  sample_master.xlsx            master data with SAP-style headers
  assigned_labels_scan.pdf      3 scanned box labels (images only -> OCR path)
  customer_packing_list.pdf     customer document with real text, matching
  customer_packing_list_BAD.pdf customer document missing box 3/3 (should fail)
"""
from pathlib import Path

import cv2
import numpy as np
import pandas as pd
import pymupdf

OUT = Path(__file__).resolve().parents[1] / "sample_data"
OUT.mkdir(exist_ok=True)

ORDER, KIT, MODEL, BATCH, MATERIAL, BOXES = "4500012345", "ZF-8HP-7731", "8HP70", "B240917", "0501216543", 3


def master():
    pd.DataFrame([
        {"Delivery": "80012345", "Sales Document": ORDER, "Kit Part No": KIT, "Model": MODEL,
         "No. of Boxes": BOXES, "Batch": BATCH, "Material": MATERIAL, "Description": "8HP gearbox kit"},
        {"Delivery": "80012346", "Sales Document": "4500012399", "Kit Part No": "ZF-6HP-1102", "Model": "6HP26",
         "No. of Boxes": 2, "Batch": "B240918", "Material": "0501216999", "Description": "6HP service kit"},
    ]).to_excel(OUT / "sample_master.xlsx", index=False, startrow=2)  # header not on row 1, like SAP exports


def label_image(box):
    img = np.full((1100, 1600, 3), 250, np.uint8)
    cv2.rectangle(img, (40, 40), (1560, 1060), (20, 20, 20), 4)
    lines = [(f"ORDER NO: {ORDER}", 1.6), (f"KIT PART NO: {KIT}", 1.8), (f"MODEL: {MODEL}", 1.6),
             (f"BATCH: {BATCH}", 1.4), ("DATE: 12/05/2026", 1.2), (f"BOX {box} / {BOXES}", 2.6)]
    y = 160
    for text, size in lines:
        cv2.putText(img, text, (100, y), cv2.FONT_HERSHEY_SIMPLEX, size, (15, 15, 15), 4 if size > 2 else 3)
        y += 165
    # Make it look scanned: slight rotation, blur and noise.
    m = cv2.getRotationMatrix2D((800, 550), 1.2, 1.0)
    img = cv2.warpAffine(img, m, (1600, 1100), borderValue=(250, 250, 250))
    img = cv2.GaussianBlur(img, (3, 3), 0)
    noise = np.random.default_rng(box).normal(0, 6, img.shape)
    return np.clip(img + noise, 0, 255).astype(np.uint8)


def scanned_labels():
    doc = pymupdf.open()
    for box in range(1, BOXES + 1):
        ok, jpg = cv2.imencode(".jpg", label_image(box), [cv2.IMWRITE_JPEG_QUALITY, 85])
        page = doc.new_page(width=842, height=595)
        page.insert_image(page.rect, stream=jpg.tobytes())
    doc.save(OUT / "assigned_labels_scan.pdf")


def customer(boxes, name):
    doc = pymupdf.open()
    page = doc.new_page()
    text = ["CUSTOMER PACKING LIST", "", f"Purchase Order: {ORDER}", f"Kit Part No: {KIT}",
            f"Model: {MODEL}", "Shipping date 12/05/2026", "", "Packages:"]
    text += [f"   Box {b} of {BOXES}" for b in boxes]
    page.insert_text((60, 80), "\n".join(text), fontsize=13, lineheight=1.6)
    doc.save(OUT / name)


if __name__ == "__main__":
    master()
    scanned_labels()
    customer(range(1, BOXES + 1), "customer_packing_list.pdf")
    customer([1, 2], "customer_packing_list_BAD.pdf")
    print("Samples written to", OUT)
