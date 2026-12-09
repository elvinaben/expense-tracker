"""Parse casual Indonesian expense messages: amounts (25k, 50.2k, 1,5jt, rp25.000), dates and splitting.

Rules:
- Never guess amounts. A plain number below 1.000 without k/rb ("bensin 300") is ambiguous -> state "ambig".
- No amount at all -> state "missing".
- A date at the very start of a multi-item message applies to all items; elsewhere only to its own item.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta

MON = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "mei": 5, "jun": 6, "jul": 7, "agu": 8, "agt": 8, "aug": 8,
       "sep": 9, "okt": 10, "oct": 10, "nov": 11, "des": 12, "dec": 12}
MNAME = ["Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des"]
DOW = {"senin": 0, "selasa": 1, "rabu": 2, "kamis": 3, "jumat": 4, "sabtu": 5}  # Monday = 0

_MONTHS = ("januari|jan|februari|feb|maret|mar|april|apr|mei|juni|jun|juli|jul|agustus|agu|agt|aug|"
           "september|sep|oktober|okt|oct|november|nov|desember|des|dec")
RE_DMY_NAME = re.compile(rf"\b(\d{{1,2}})\s+({_MONTHS})\b\.?(?:\s+(\d{{4}}))?", re.I)
RE_DMY_NUM = re.compile(r"\b(\d{1,2})[/-](\d{1,2})(?:[/-](\d{2,4}))?\b")
RE_TGL = re.compile(r"\b(?:tgl|tanggal)\.?\s*(\d{1,2})\b", re.I)
RE_DOW = re.compile(r"\b(senin|selasa|rabu|kamis|jumat|sabtu)\s+(?:lalu|kemarin|kmrn)\b", re.I)
RE_LUSA = re.compile(r"\b(?:kemarin lusa|lusa)\b", re.I)
RE_KEMARIN = re.compile(r"\b(?:kemarin|kmrn|semalam)\b", re.I)
RE_TODAY = re.compile(r"\b(?:hari ini|tadi pagi|tadi siang|tadi sore|tadi malam|barusan|tadi)\b", re.I)

RE_AMOUNT = re.compile(r"(?:rp\.?\s*)?(\d[\d.,]*)\s*(k|rb|ribu|jt|juta)?(?![a-z0-9])", re.I)
RE_UNIT = re.compile(r"\s*(ml|gr?|kg|l|liter|pcs|bks|bungkus|biji|buah|porsi|potong|botol|dus|pack|x)\b", re.I)
RE_THOUSANDS = re.compile(r"\d{1,3}([.,]\d{3})+")


@dataclass
class DateHit:
    date: date | None
    rest: str
    idx: int


@dataclass
class AmountHit:
    value: int
    score: int
    ambig: bool
    start: int
    end: int


@dataclass
class Entry:
    desc: str
    amount: int | None
    raw: int | None
    state: str  # ok | ambig | missing
    date: date


def date_label(d: date, today: date) -> str | None:
    diff = (d - today).days
    if diff == 0:
        return None
    if diff == -1:
        return "kemarin"
    return f"{d.day} {MNAME[d.month - 1]}"


def _fix(today: date, day: int, month: int, year: str | None) -> date | None:
    y = today.year if not year else (2000 + int(year) if int(year) < 100 else int(year))
    try:
        x = date(y, month, day)
        if not year and x > today:
            x = date(y - 1, month, day)
        return x
    except ValueError:
        return None


def extract_date(s: str, today: date) -> DateHit:
    d, m = None, None
    if (m := RE_DMY_NAME.search(s)):
        d = _fix(today, int(m[1]), MON[m[2][:3].lower()], m[3])
    elif (m := RE_DMY_NUM.search(s)) and 1 <= int(m[1]) <= 31 and 1 <= int(m[2]) <= 12:
        d = _fix(today, int(m[1]), int(m[2]), m[3])
    elif (m := RE_TGL.search(s)):
        day = int(m[1])
        try:
            d = date(today.year, today.month, day)
            if d > today:
                first = today.replace(day=1) - timedelta(days=1)
                d = date(first.year, first.month, day)
        except ValueError:
            d = None
    elif (m := RE_DOW.search(s)):
        back = (today.weekday() - DOW[m[1].lower()]) % 7 or 7
        d = today - timedelta(days=back)
    elif (m := RE_LUSA.search(s)):
        d = today - timedelta(days=2)
    elif (m := RE_KEMARIN.search(s)):
        d = today - timedelta(days=1)
    elif (m := RE_TODAY.search(s)):
        d = today
    if d is None or m is None:
        return DateHit(None, s, -1)
    rest = re.sub(r"\s+", " ", s.replace(m[0], " ", 1)).strip()
    return DateHit(d, rest, m.start())


def find_amount(part: str) -> AmountHit | None:
    best: AmountHit | None = None
    for mm in RE_AMOUNT.finditer(part):
        s = mm[1].rstrip(".,")
        suf = (mm[2] or "").lower()
        has_rp = mm[0].lower().startswith("rp")
        if not suf and RE_UNIT.match(part[mm.end():]):
            continue  # "500 ml", "5 bungkus"
        if not suf and part[:mm.start()].lower().endswith("x"):
            continue  # "x5"
        ambig = False
        try:
            if suf:
                value = float(s.replace(",", ".")) * (1_000_000 if suf in ("jt", "juta") else 1_000)
                score = 3
            elif RE_THOUSANDS.fullmatch(s):
                value = int(re.sub(r"[.,]", "", s))
                score = 3 if has_rp else 2
            elif s.isdigit():
                value = int(s)
                score = 3 if has_rp else (2 if value >= 1000 else 1)
                ambig = not has_rp and value < 1000
            else:
                continue
        except ValueError:
            continue
        if value <= 0:
            continue
        hit = AmountHit(round(value), score, ambig, mm.start(), mm.end())
        if best is None or hit.score >= best.score:
            best = hit
    return best


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip(" :–-")


def parse_message(text: str, today: date) -> list[Entry]:
    raw = [p.strip() for p in re.split(r",(?!\d)|\n", text) if p.strip()]
    if not raw:
        return []
    first = extract_date(raw[0], today)
    shared = first.date if (len(raw) > 1 and first.date and first.idx == 0) else None
    entries: list[Entry] = []
    for p in raw:
        e = extract_date(p, today)
        d = e.date or shared or today
        a = find_amount(e.rest)
        desc = _clean(e.rest[:a.start] + " " + e.rest[a.end:]) if a else _clean(e.rest)
        state = "missing" if not a else ("ambig" if a.ambig else "ok")
        entries.append(Entry(desc, None if (not a or a.ambig) else a.value, a.value if a else None, state, d))
    return entries
