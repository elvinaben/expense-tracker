"""Coba OCR struk pada file gambar TANPA Telegram:  python -m app.receipt_cli foto_struk.jpg
Menampilkan: baris hasil OCR -> hasil parsing -> tampilan draf seperti di Telegram."""
from __future__ import annotations

import sys
from datetime import date

from . import db, kbstore, receipt_ocr, receipts as rcp, services as svc
from .bot_receipt import render_draft
from .receipt_parser import group_rows, parse_receipt


def main() -> None:
    if len(sys.argv) < 2:
        sys.exit("Pakai: python -m app.receipt_cli <file gambar>")
    with open(sys.argv[1], "rb") as f:
        data = f.read()
    try:
        boxes = receipt_ocr.read_boxes(data)
    except receipt_ocr.OCRUnavailable as e:
        sys.exit(str(e))
    rows = group_rows(boxes)
    print("=== Baris hasil OCR ===")
    for r in rows:
        print("  ", r)
    parsed = parse_receipt(rows, date.today())
    db.init_engine("sqlite://")
    with db.session_scope() as s:
        kbstore.bootstrap(s)
        user = svc.get_or_create_user(s, 1)
        draft = rcp.create_draft(s, user, parsed)
    print("\n=== Tampilan di Telegram ===")
    print(render_draft(draft, date.today()))
    if not parsed.items:
        print("\n(Tidak ada item terbaca. Lihat 'Baris hasil OCR' di atas untuk tahu OCR membaca apa.)")


if __name__ == "__main__":
    main()
