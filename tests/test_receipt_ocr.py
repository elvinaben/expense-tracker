"""Uji OCR sungguhan (RapidOCR) dengan gambar struk buatan. Otomatis dilewati kalau OCR/font belum tersedia."""
import io
import os
from datetime import date

import pytest

pytest.importorskip("rapidocr")
pytest.importorskip("onnxruntime")
PIL = pytest.importorskip("PIL.Image")
from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from app import receipt_ocr  # noqa: E402
from app.receipt_parser import group_rows, parse_receipt  # noqa: E402

FONTS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
    r"C:\Windows\Fonts\consola.ttf", r"C:\Windows\Fonts\cour.ttf", "/System/Library/Fonts/Menlo.ttc",
]
FONT = next((f for f in FONTS if os.path.exists(f)), None)
pytestmark = pytest.mark.skipif(FONT is None, reason="tidak ada font monospace untuk membuat gambar uji")

ROWS = ["WARUNG BU TINI", "Jl. Melati No. 12, Jakarta", "09/12/2026 12:41   Kasir: Ani", "-" * 30,
        ("Nasi Goreng Spesial", "25.000"), ("2 x Es Teh Manis", "10.000"), ("Ayam Geprek", "22.000"), ("Aqua 600ml", "5.000"),
        "-" * 30, ("Subtotal", "62.000"), ("PB1 10%", "6.200"), ("Total", "68.200"), ("Tunai", "100.000"), ("Kembali", "31.800")]


def render(rows, skew=0.0, size=26, width=620) -> bytes:
    font = ImageFont.truetype(FONT, size)
    lh = int(size * 1.6)
    img = Image.new("RGB", (width, lh * (len(rows) + 2)), (250, 250, 246))
    d = ImageDraw.Draw(img)
    chars = int((width - 40) / font.getlength("M")) - 1
    y = lh // 2
    for row in rows:
        if isinstance(row, tuple):
            row = row[0] + " " * max(1, chars - len(row[0]) - len(row[1])) + row[1]
        d.text((20, y), row, font=font, fill=(20, 20, 20))
        y += lh
    if skew:
        img = img.rotate(skew, expand=True, fillcolor=(250, 250, 246))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=80)
    return buf.getvalue()


@pytest.mark.parametrize("skew", [0.0, 2.5])
def test_real_ocr_reads_a_receipt(skew):
    boxes = receipt_ocr.read_boxes(render(ROWS, skew))
    r = parse_receipt(group_rows(boxes), date(2026, 12, 9))
    amounts = [i.amount for i in r.items]
    assert len(set(amounts) & {25_000, 10_000, 22_000, 5_000}) >= 3, (amounts, r.rows)
    assert r.printed_total == 68_200 or any(a.amount == 6_200 for a in r.adjustments), r.rows


def test_garbage_image_does_not_crash():
    buf = io.BytesIO()
    Image.new("RGB", (200, 200), (255, 255, 255)).save(buf, "PNG")
    assert receipt_ocr.read_boxes(buf.getvalue()) == []
