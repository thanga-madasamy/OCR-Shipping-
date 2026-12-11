"""Local OCR using RapidOCR (PP-OCR models running on ONNX Runtime, fully offline)."""
import threading
import time

import numpy as np


class OCRService:
    def __init__(self):
        self._engine = None
        self._error = ""
        self._lock = threading.Lock()
        self._load_seconds = None

    def _load(self):
        if self._engine is not None or self._error:
            return self._engine
        with self._lock:
            if self._engine is None and not self._error:
                started = time.time()
                try:
                    from rapidocr import RapidOCR
                    self._engine = RapidOCR()
                    self._load_seconds = round(time.time() - started, 2)
                except Exception as exc:  # report in health instead of crashing the app
                    self._error = f"{type(exc).__name__}: {exc}"
        return self._engine

    def health(self):
        engine = self._load()
        return {
            "engine": "RapidOCR (PP-OCR, ONNX Runtime)",
            "ready": engine is not None,
            "status": "LOCAL OCR READY" if engine is not None else "OCR UNAVAILABLE",
            "error": self._error,
            "load_seconds": self._load_seconds,
        }

    @staticmethod
    def _prepare(image):
        """Upscale small images; OCR accuracy drops sharply below ~1000px."""
        import cv2
        if image is None:
            return None, 1.0
        if image.ndim == 2:
            image = cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
        elif image.shape[2] == 4:
            image = cv2.cvtColor(image, cv2.COLOR_BGRA2BGR)
        longest = max(image.shape[:2])
        scale = 1.0
        if longest < 1200:
            scale = 1200 / longest
            image = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        return image, scale

    def ocr_page(self, image):
        """Return [{"text", "box": [x1,y1,x2,y2] in original pixels, "conf"}] in reading order."""
        engine = self._load()
        if engine is None:
            return []
        prepared, scale = self._prepare(image)
        if prepared is None:
            return []
        with self._lock:  # onnxruntime sessions are not guaranteed re-entrant here
            result = engine(prepared)
        boxes = getattr(result, "boxes", None)
        texts = getattr(result, "txts", None)
        scores = getattr(result, "scores", None)
        if boxes is None or texts is None:
            return []
        segments = []
        for box, text, score in zip(boxes, texts, scores):
            pts = np.asarray(box, dtype=float) / scale
            x1, y1 = pts[:, 0].min(), pts[:, 1].min()
            x2, y2 = pts[:, 0].max(), pts[:, 1].max()
            segments.append({
                "text": str(text),
                "box": [round(x1), round(y1), round(x2), round(y2)],
                "conf": round(float(score), 4),
            })
        # Sort top-to-bottom, then left-to-right within a line.
        segments.sort(key=lambda s: (round(s["box"][1] / 15), s["box"][0]))
        return segments
