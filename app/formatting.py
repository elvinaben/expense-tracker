from __future__ import annotations

from datetime import date

MONTHS_ID = ["Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des"]
DAYS_ID = ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"]


def rupiah(n: int) -> str:
    """35000 -> 'Rp35.000'"""
    sign = "-" if n < 0 else ""
    return f"{sign}Rp{abs(int(n)):,}".replace(",", ".")


def short_date(d: date, with_year: bool = False) -> str:
    s = f"{d.day} {MONTHS_ID[d.month - 1]}"
    return f"{s} {d.year}" if with_year else s


def date_label(d: date, today: date, lang: str = "id") -> str | None:
    """None kalau hari ini; 'kemarin' / '5 Des' untuk tanggal lain."""
    delta = (today - d).days
    if delta == 0:
        return None
    if delta == 1:
        return "yesterday" if lang == "en" else "kemarin"
    return short_date(d, with_year=d.year != today.year)


def pct(part: int, total: int) -> int:
    return round(part * 100 / total) if total else 0


def range_label(start: date, end: date) -> str:
    if start == end:
        return short_date(start)
    if start.month == end.month:
        return f"{start.day}–{short_date(end)}"
    return f"{short_date(start)} – {short_date(end)}"
