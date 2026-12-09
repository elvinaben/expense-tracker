"""Parser tanggal ID + EN. Default 'hari ini' ditangani pemanggil; di sini hanya mencari frasa tanggal."""
from __future__ import annotations

import re
from datetime import date, timedelta

_MONTHS = {
    "jan": 1, "januari": 1, "january": 1, "feb": 2, "februari": 2, "february": 2,
    "mar": 3, "maret": 3, "march": 3, "apr": 4, "april": 4, "mei": 5, "may": 5,
    "jun": 6, "juni": 6, "june": 6, "jul": 7, "juli": 7, "july": 7,
    "agu": 8, "agt": 8, "agustus": 8, "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9, "okt": 10, "oktober": 10, "oct": 10, "october": 10,
    "nov": 11, "november": 11, "des": 12, "desember": 12, "dec": 12, "december": 12,
}
_MONTH_RE = "|".join(sorted(_MONTHS, key=len, reverse=True))

_WEEKDAYS = {
    "senin": 0, "monday": 0, "selasa": 1, "tuesday": 1, "rabu": 2, "wednesday": 2,
    "kamis": 3, "thursday": 3, "jumat": 4, "jum'at": 4, "friday": 4,
    "sabtu": 5, "saturday": 5, "minggu": 6, "sunday": 6,
}
_WD_RE = "senin|selasa|rabu|kamis|jum'?at|sabtu|monday|tuesday|wednesday|thursday|friday|saturday|sunday"
_NOT_UNIT = r"(?!\s*(?:kg|gr|gram|g|ons|ml|ltr|liter|l|pcs|pc|buah|porsi|gelas|botol|potong)\b)"


def _resolve(d: int, m: int, y: int | None, today: date) -> date | None:
    try:
        if y is None:
            cand = date(today.year, m, d)
            if cand > today:                       # pengeluaran tidak mungkin di masa depan
                cand = date(today.year - 1, m, d)
            return cand
        return date(y + 2000 if y < 100 else y, m, d)
    except ValueError:
        return None


def _weekday(name: str, lalu: bool, today: date) -> date:
    wd = _WEEKDAYS[name.lower().replace("'", "")]
    delta = (today.weekday() - wd) % 7
    if lalu and delta == 0:
        delta = 7
    return today - timedelta(days=delta)


# (regex, resolver(match, today) -> date | None)
_PATTERNS: list[tuple[re.Pattern, callable]] = [
    (re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b"),
     lambda m, t: _resolve(int(m[3]), int(m[2]), int(m[1]), t)),
    (re.compile(r"\b(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{4}|\d{2})\b"),
     lambda m, t: _resolve(int(m[1]), int(m[2]), int(m[3]), t)),
    (re.compile(rf"(?<![\d/.\-])(\d{{1,2}})[/\-](\d{{1,2}})(?![\d/.\-]){_NOT_UNIT}"),
     lambda m, t: _resolve(int(m[1]), int(m[2]), None, t)),
    (re.compile(rf"\b(?:(?:tgl|tanggal)\.?\s*)?(\d{{1,2}})\s+({_MONTH_RE})\b(?:\s+(\d{{4}}))?", re.I),
     lambda m, t: _resolve(int(m[1]), _MONTHS[m[2].lower()], int(m[3]) if m[3] else None, t)),
    (re.compile(r"\b(?:tgl|tanggal)\.?\s*(\d{1,2})\b", re.I),
     lambda m, t: _resolve_day_only(int(m[1]), t)),
    (re.compile(r"\b(?:kemarin\s+lusa|lusa\s+kemarin)\b", re.I), lambda m, t: t - timedelta(days=2)),
    (re.compile(r"\b(\d{1,2})\s*(?:hari\s*(?:yang\s*)?lalu|hr\s*lalu|days?\s+ago)\b", re.I),
     lambda m, t: t - timedelta(days=int(m[1]))),
    (re.compile(r"\b(?:kemarin|kemaren|kmrn|yesterday)\b", re.I), lambda m, t: t - timedelta(days=1)),
    (re.compile(r"\b(?:hari\s*ini|today|(?:pagi|siang|sore|malam)\s+ini|tadi(?:\s+(?:pagi|siang|sore|malam))?|barusan)\b", re.I),
     lambda m, t: t),
    (re.compile(rf"\b(?:(last)\s+)?({_WD_RE})\b(?:\s+(lalu|kemarin|kmrn))?", re.I),
     lambda m, t: _weekday(m[2], bool(m[1] or m[3]), t)),
    (re.compile(r"\bhari\s+minggu\b(?:\s+(lalu|kemarin))?", re.I),
     lambda m, t: _weekday("minggu", bool(m[1]), t)),
]


def _resolve_day_only(d: int, today: date) -> date | None:
    try:
        cand = date(today.year, today.month, d)
    except ValueError:
        cand = None
    if cand is None or cand > today:
        y, mth = (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
        try:
            return date(y, mth, d)
        except ValueError:
            return None
    return cand


def find_date(text: str, today: date) -> tuple[date, int, int] | None:
    """Cari frasa tanggal PERTAMA di teks. -> (tanggal, start, end) atau None."""
    best: tuple[date, int, int] | None = None
    for pattern, resolver in _PATTERNS:
        for m in pattern.finditer(text):
            d = resolver(m, today)
            if d is None:
                continue
            cand = (d, m.start(), m.end())
            if best is None or cand[1] < best[1] or (cand[1] == best[1] and cand[2] > best[2]):
                best = cand
            break   # cukup kemunculan valid pertama per pola
    return best
