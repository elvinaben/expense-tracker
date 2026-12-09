"""Pecah pesan bebas jadi item transaksi. Murni kode (tanpa AI): cepat, gratis, tidak menebak nominal."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from .amounts import extract_amount
from .dates import find_date
from .normalize import make_description, make_key

_PART_SPLIT = re.compile(r"\s*\+\s*|\s+dan\s+|\s*&\s*", re.I)


@dataclass
class ParsedItem:
    description: str
    key: str
    amount: int | None
    tx_date: date
    status: str                 # "ok" | "no_amount" | "ambiguous"
    reason: str | None = None   # alasan kalau ambiguous


def split_segments(text: str) -> list[str]:
    """Pisah per baris, ';' dan koma (kecuali koma desimal/ribuan di antara dua angka)."""
    segs = []
    for line in re.split(r"[\n\r;]+", text):
        for part in re.split(r"(?<!\d),|,(?!\d)", line):
            part = part.strip()
            if part:
                segs.append(part)
    return segs


def _item(remainder: str, amount: int | None, d: date, status: str, reason: str | None = None) -> ParsedItem:
    return ParsedItem(make_description(remainder), make_key(remainder), amount, d, status, reason)


def _parse_segment(seg: str, d: date) -> list[ParsedItem]:
    parts = [p for p in _PART_SPLIT.split(seg) if p and p.strip()]
    if len(parts) > 1:
        results = [extract_amount(p) for p in parts]
        if all(r.status == "ok" for r in results):      # "kfc 25k + rinso 50k" -> 2 item terpisah
            return [_item(r.remainder, r.amount, d, "ok") for r in results]
    r = extract_amount(seg)                              # "sayur + tahu tempe 20k" -> 1 item gabungan
    if r.status == "ok":
        return [_item(r.remainder, r.amount, d, "ok")]
    status = "ambiguous" if r.status == "ambiguous" else "no_amount"
    return [_item(r.remainder, None, d, status, r.reason)]


def parse_message(text: str, today: date) -> list[ParsedItem]:
    """Aturan tanggal:
    - default = today
    - frasa tanggal di AWAL segmen (mis. 'kemarin kfc 25k, rinso 50k') berlaku untuk segmen itu
      dan semua segmen sesudahnya, sampai ada tanggal lain
    - frasa tanggal di tengah/akhir segmen hanya berlaku untuk segmen itu
    - baris yang hanya berisi tanggal ('kemarin') jadi header untuk baris berikutnya
    """
    items: list[ParsedItem] = []
    current = today
    for seg in split_segments(text):
        seg_date = current
        found = find_date(seg, today)
        if found:
            d, s, e = found
            leading = seg[:s].strip(" ,:;-.") == ""
            seg = f"{seg[:s]} {seg[e:]}"
            seg_date = d
            if leading:
                current = d
        seg = re.sub(r"\s+", " ", seg).strip(" ,:;-.")
        if not seg:
            continue
        items.extend(_parse_segment(seg, seg_date))
    return items
