"""OCR struk, 100% lokal (RapidOCR + ONNX Runtime, tanpa API). Foto hanya diproses di memori, tidak disimpan."""
from __future__ import annotations

import io
import threading

from .receipt_parser import OcrBox

MAX_SIDE = 2400          # perkecil foto yang terlalu besar supaya OCR tetap cepat
_engine = None
_lock = threading.Lock()


class OCRUnavailable(RuntimeError):
    """Library OCR belum terpasang."""


def _get_engine():
    global _engine
    with _lock:
        if _engine is None:
            try:
                from rapidocr import RapidOCR
            except ImportError as e:
                raise OCRUnavailable(
                    "OCR belum terpasang. Jalankan: pip install -r requirements-ocr.txt, lalu restart bot."
                ) from e
            try:
                _engine = RapidOCR(params={"Global.log_level": "warning"})
            except Exception:           # versi lain tidak mengenal parameter ini
                _engine = RapidOCR()
    return _engine


def _decode(data: bytes):
    import numpy as np
    from PIL import Image, ImageOps

    img = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
    if max(img.size) > MAX_SIDE:
        scale = MAX_SIDE / max(img.size)
        img = img.resize((round(img.width * scale), round(img.height * scale)))
    return np.ascontiguousarray(np.asarray(img)[:, :, ::-1])      # RGB -> BGR


def read_boxes(data: bytes) -> list[OcrBox]:
    """Blocking (1-3 detik di CPU). Panggil lewat asyncio.to_thread agar bot tidak membeku."""
    result = _get_engine()(_decode(data))
    if result is None or result.boxes is None or result.txts is None:
        return []
    return [
        OcrBox(str(t), float(s), [(float(x), float(y)) for x, y in b])
        for b, t, s in zip(result.boxes, result.txts, result.scores)
    ]
