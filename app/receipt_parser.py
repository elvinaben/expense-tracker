"""Kotak teks hasil OCR -> baris -> item, pajak/diskon, total struk. Murni kode (tanpa AI), mudah dites."""
from __future__ import annotations

import math
import re
import statistics
from dataclasses import dataclass, field
from datetime import date

from .dates import _MONTH_RE, _resolve
from .normalize import prettify_acronyms

TOLERANCE = 500          # selisih wajar akibat pembulatan (Rp)


@dataclass
class OcrBox:
    text: str
    score: float
    points: list[tuple[float, float]]      # 4 titik: kiri-atas, kanan-atas, kanan-bawah, kiri-bawah


@dataclass
class RItem:
    desc: str
    amount: int          # total baris (qty x harga satuan)
    qty: int = 1


@dataclass
class RAdj:
    """Baris pajak/biaya/diskon persis seperti tercetak di struk."""
    label: str
    amount: int
    kind: str                      # "tax" | "discount"
    apply: bool = True             # False = sudah termasuk di harga item (hanya informasi)
    included_text: bool = False    # struk menulis "sudah termasuk"


@dataclass
class ParsedReceipt:
    merchant: str | None = None
    date: date | None = None
    items: list[RItem] = field(default_factory=list)
    adjustments: list[RAdj] = field(default_factory=list)
    printed_total: int | None = None
    rows: list[str] = field(default_factory=list)


# ------------------------------------------------------------------ kotak -> baris

def _skew(boxes: list[OcrBox]) -> float:
    """Kemiringan foto (radian) dari tepi atas kotak teks yang lebar."""
    angles = []
    for b in boxes:
        (x0, y0), (x1, y1) = b.points[0], b.points[1]
        w = math.hypot(x1 - x0, y1 - y0)
        h = math.hypot(b.points[3][0] - x0, b.points[3][1] - y0)
        if h > 0 and w > 2.5 * h and len(b.text.strip()) >= 4:
            angles.append(math.atan2(y1 - y0, x1 - x0))
    if len(angles) < 3:
        return 0.0
    a = statistics.median(angles)
    return a if abs(a) < math.radians(15) else 0.0


def group_rows(boxes: list[OcrBox], min_score: float = 0.3) -> list[str]:
    """Luruskan foto miring, kelompokkan kotak sejajar jadi satu baris, urutkan kiri->kanan."""
    boxes = [b for b in boxes if b.text.strip() and b.score >= min_score and len(b.points) == 4]
    if not boxes:
        return []
    th = _skew(boxes)
    c, s = math.cos(th), math.sin(th)
    info = []
    for b in boxes:
        pts = [(x * c + y * s, -x * s + y * c) for x, y in b.points]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        info.append(((min(ys) + max(ys)) / 2, (min(xs) + max(xs)) / 2, max(ys) - min(ys), b.text.strip()))
    med_h = statistics.median(i[2] for i in info) or 1.0
    info.sort()
    rows = [[info[0]]]
    for it in info[1:]:
        cur = rows[-1]
        if abs(it[0] - sum(i[0] for i in cur) / len(cur)) <= 0.6 * med_h:
            cur.append(it)
        else:
            rows.append([it])
    return [" ".join(i[3] for i in sorted(r, key=lambda i: i[1])) for r in rows]


# ------------------------------------------------------------------ token angka

_FIX = str.maketrans({"O": "0", "o": "0", "I": "1", "l": "1"})
_CONNECTORS = {"x", "×", "*", "@"}


def money_value(tok: str) -> int | None:
    """'25.000' '25,000' 'Rp25.000' '25000' '25.000,-' '(2.000)' '-2.000' -> int. Bukan uang -> None."""
    t = tok.strip("()@").lstrip("-−").strip()
    t = re.sub(r"^(?:rp\.?|idr)", "", t, flags=re.I)
    if re.search(r"[.,]", t):
        t = t.translate(_FIX)                 # "25.OOO" -> "25.000" (hanya untuk token berformat harga)
    t = re.sub(r",-$|\.-$", "", t)
    m = re.fullmatch(r"(\d{1,3}(?:[.,]\d{3})+)(?:[.,]\d{2})?", t)
    if m:
        v = int(re.sub(r"[.,]", "", m.group(1)))
    elif re.fullmatch(r"[1-9]\d{3,7}", t):
        v = int(t)
    else:
        return None
    return v if 0 < v <= 99_999_999 else None


def _qty_token(tok: str) -> int | None:
    m = re.fullmatch(r"(\d{1,2})|(\d{1,2})[xX×]|[xX×](\d{1,2})", tok)
    if not m:
        return None
    q = int(next(g for g in m.groups() if g))
    return q if q > 0 else None


def _is_tail(tok: str) -> bool:
    return tok.lower() in _CONNECTORS or money_value(tok) is not None or _qty_token(tok) is not None


def _analyze(text: str) -> tuple[str, int | None, int, bool]:
    """-> (nama, total baris, qty, ada_uang). Total baris = angka uang paling kanan."""
    toks = [t for t in text.split() if t.lower().strip(".") not in ("rp", "idr")]
    s = " ".join(toks)
    qty = None
    lead = re.match(r"^(\d{1,2})\s*[xX×]\s*(?=\D)(.+)$", s)      # "2 x Es Teh 10.000"
    if lead:
        qty, s = int(lead[1]), lead[2]
    toks = s.split()
    i = len(toks)
    while i > 0 and _is_tail(toks[i - 1]):
        i -= 1
    name_toks, tail = toks[:i], toks[i:]
    while name_toks and re.fullmatch(r"\d{5,}", name_toks[0]):     # kode produk di depan nama
        name_toks.pop(0)
    money = [v for v in map(money_value, tail) if v is not None]
    weak = [q for t in tail if money_value(t) is None and (q := _qty_token(t))]
    if money and qty is None and len(name_toks) >= 2 and re.fullmatch(r"\d{1,2}", name_toks[0]) \
            and len(re.findall(r"[A-Za-z]", " ".join(name_toks[1:]))) >= 3:
        qty = int(name_toks.pop(0))                                 # "1 GO-Burrito 73,458"
    name = re.sub(r"\s+", " ", " ".join(name_toks)).strip(" .:-*@|")
    if not money:
        return name or text.strip(), None, 1, False
    total = money[-1]
    if qty is None:
        qty = weak[0] if weak else 1
        if len(money) >= 2 and total % money[-2] == 0 and 1 < total // money[-2] <= 99:
            qty = total // money[-2]
    return name, total, qty, True


# ------------------------------------------------------------------ klasifikasi baris

_SUBTOTAL = re.compile(r"\bsub\s*-?\s*total\b|\bharga\s*jual\b|\bjumlah\b(?!\s+(?:bayar|total))", re.I)
_TOTAL = re.compile(
    r"\bgrand\s*total\b|\btotal\b(?!\s*(?:item|qty|disc\w*|diskon|hemat|potongan|ppn|pajak|tax|pb\s?[1il]|serv\w*))"
    r"|\bjumlah\s+(?:bayar|total)\b|\bamount\s+due\b|\bnetto\b", re.I)
_TAX = re.compile(r"\b(?:ppn|pb\s?[1il]|pajak|tax|service|serv|svc|pph)\b", re.I)
_DISC = re.compile(r"\b(?:diskon|discount|disc|potongan|promo|voucher|hemat|cashback)\b", re.I)
_PAY = re.compile(
    r"\b(?:tunai|cash|kembali|kembalian|change|bayar|pembayaran|debit|kredit|credit|kartu|card|qris|gopay|ovo|dana|"
    r"shopeepay|linkaja|e[- ]?money|flazz|brizzi|edc|transfer)\b", re.I)
_NON_ITEM = re.compile(
    r"\b(?:struk|invoice|receipt|nota|bill|order|kasir|cashier|tanggal|date|jam|time|meja|table|telp|tlp|phone|npwp|"
    r"ref|trx|member|poin|point|pelanggan|customer|guest|pax|antrian|queue|shift|nomor|nmr|approval|batch|mid|tid|"
    r"dpp|pembulatan|rounding|round)\b|\bno[.:]?\s*\d", re.I)
_INCLUDED = re.compile(r"termasuk|include|incl\b|inc\b|sudah", re.I)
_ADDR = re.compile(r"\b(?:jl|jln|jalan|telp|tel|tlp|hp|wa|npwp|www|http\w*|email|kec|kel|kab|kota|blok|lt)\b|@|\d{5,}", re.I)


def _classify(name: str, has_money: bool, has_name: bool) -> str:
    if not has_money:
        return "text"
    if not has_name:
        return "noise"
    if _SUBTOTAL.search(name):
        return "subtotal"
    if _TOTAL.search(name):
        return "total"
    if _TAX.search(name):
        return "tax"
    if _DISC.search(name):
        return "discount"
    if _PAY.search(name) or _NON_ITEM.search(name):
        return "payment"
    return "item"


def _merge_split_rows(rows: list[str]) -> list[str]:
    """Nama di satu baris, angka di baris berikutnya ('Nasi Goreng' / '2 x 12.500 25.000') -> gabung."""
    out, i = [], 0
    while i < len(rows):
        if i + 1 < len(rows):
            n1, _, _, m1 = _analyze(rows[i])
            n2, _, _, m2 = _analyze(rows[i + 1])
            if not m1 and n1 and len(re.findall(r"[A-Za-z]", n1)) >= 3 and m2 and not n2:
                out.append(f"{rows[i]} {rows[i + 1]}")
                i += 2
                continue
        out.append(rows[i])
        i += 1
    return out


def _pretty(name: str) -> str:
    if not re.search(r"[a-z]", name):      # SEMUA HURUF BESAR -> Huruf Awal Besar
        name = " ".join(w.capitalize() if w.isalpha() else w.lower() for w in name.split())
    return prettify_acronyms(name)


_DATE_PATTERNS = [
    (re.compile(r"(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)"), lambda m: (int(m[3]), int(m[2]), int(m[1]))),
    (re.compile(r"(?<!\d)(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{4}|\d{2})(?!\d)"), lambda m: (int(m[1]), int(m[2]), int(m[3]))),
]
_DATE_TEXT = re.compile(rf"(?<!\d)(\d{{1,2}})[\s\-]({_MONTH_RE})[a-z]*[\s\-,]*(\d{{4}})", re.I)


def _find_date(rows: list[str], today: date) -> date | None:
    from .dates import _MONTHS
    for row in rows:
        cands = [fn(m) for rx, fn in _DATE_PATTERNS for m in [rx.search(row)] if m]
        m = _DATE_TEXT.search(row)
        if m:
            cands.append((int(m[1]), _MONTHS[m[2].lower()], int(m[3])))
        for d, mo, y in cands:
            res = _resolve(d, mo, y, today)
            if res and res <= today:
                return res
    return None


def _reconcile(items_sum: int, adjs: list[RAdj], printed: int | None) -> None:
    """Tentukan pajak/diskon mana yang BELUM termasuk di harga item, dengan mencocokkan total struk."""
    for a in adjs:
        a.apply = not a.included_text
    if printed is None or items_sum <= 0:
        return
    taxes = [a for a in adjs if a.kind == "tax" and not a.included_text]
    discs = [a for a in adjs if a.kind == "discount"]
    t, d = sum(a.amount for a in taxes), sum(a.amount for a in discs)
    for use_t, use_d in [(True, True), (True, False), (False, True), (False, False)]:
        if abs(items_sum + (t if use_t else 0) - (d if use_d else 0) - printed) <= TOLERANCE:
            for a in taxes:
                a.apply = use_t
            for a in discs:
                a.apply = use_d
            return


def parse_receipt(rows: list[str], today: date) -> ParsedReceipt:
    rec = ParsedReceipt(rows=list(rows))
    rows = _merge_split_rows(rows)
    seen_stop, first_item_idx = False, None
    for idx, text in enumerate(rows):
        name, total, qty, has_money = _analyze(text)
        kind = _classify(name, has_money, bool(name))
        if kind in ("subtotal", "total"):
            seen_stop = True
            if kind == "total":
                rec.printed_total = total
        elif kind == "item" and not seen_stop and len(re.findall(r"[A-Za-z]", name)) >= 2:
            rec.items.append(RItem(_pretty(name) if qty == 1 else f"{qty}x {_pretty(name)}", total, qty))
            first_item_idx = idx if first_item_idx is None else first_item_idx
        elif kind in ("tax", "discount"):
            rec.adjustments.append(RAdj(name, total, kind, included_text=bool(_INCLUDED.search(text))))
    # kalau ada baris "Total Disc", pakai itu saja (hindari menghitung diskon per item dua kali)
    totals_disc = [a for a in rec.adjustments if a.kind == "discount" and re.search(r"total", a.label, re.I)]
    if totals_disc:
        rec.adjustments = [a for a in rec.adjustments if a.kind != "discount" or a in totals_disc]

    head = rows[: first_item_idx if first_item_idx is not None else len(rows)]
    for text in head:
        name, _, _, has_money = _analyze(text)
        letters = len(re.findall(r"[A-Za-z]", text))
        if not has_money and letters >= 3 and not _ADDR.search(text) and not _NON_ITEM.search(text) \
                and not _find_date([text], date.max):
            rec.merchant = _pretty(text.strip())[:40]
            break
    rec.date = _find_date(rows, today)
    _reconcile(sum(i.amount for i in rec.items), rec.adjustments, rec.printed_total)
    return rec
