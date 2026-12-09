"""Parser nominal rupiah. Prinsip: TIDAK PERNAH menebak. Kalau ragu -> status 'ambiguous'."""
from __future__ import annotations

import re
from dataclasses import dataclass

SUFFIX_MULT = {"k": 1_000, "rb": 1_000, "ribu": 1_000, "jt": 1_000_000, "juta": 1_000_000}
MAX_AMOUNT = 99_999_999_999

_UNITS = r"(?:kg|gr|gram|g|ons|ml|ltr|liter|l|pcs|pc|buah|biji|porsi|gelas|botol|bks|pak|butir|x)"
UNIT_AFTER = re.compile(rf"\s*{_UNITS}\b", re.I)

AMOUNT_RE = re.compile(
    r"(?<![\d.,])(?P<rp>rp\.?\s*)?(?P<num>\d+(?:[.,]\d+)*)\s*(?P<suf>juta|jt|ribu|rb|k)?(?![A-Za-z0-9])(?:\s*[,.]-)?",
    re.I,
)
# jam "10.30", "jam 10", "10:30" bukan nominal
_TIME_NOISE = re.compile(r"\b(?:jam|pukul)\s*\d{1,2}(?:[.:]\d{2})?\b|\b\d{1,2}:\d{2}\b", re.I)
_MULTIPLIER = re.compile(r"(\d{1,3})\s*[x×]\s*$", re.I)


@dataclass
class AmountResult:
    status: str                 # "ok" | "none" | "ambiguous"
    amount: int | None = None
    remainder: str = ""         # teks tanpa token nominal
    reason: str | None = None   # "bad_format" | "multiple" | "bare_number"


def _parse_number(num: str, suf: str | None, has_rp: bool) -> tuple[int | None, bool]:
    """-> (nilai atau None kalau tidak valid, strong). strong = jelas dimaksudkan sebagai uang."""
    seps = re.findall(r"[.,]", num)
    if suf:
        mult = SUFFIX_MULT[suf.lower()]
        if not seps:
            return int(num) * mult, True
        if len(seps) == 1:
            frac = re.split(r"[.,]", num)[1]
            if len(frac) == 3:          # "1.500k" -> ribuan atau desimal? tidak jelas
                return None, True
            return round(float(num.replace(",", ".")) * mult), True
        return None, True
    if not seps:
        v = int(num)
        return v, (has_rp or v >= 1000)
    if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", num):      # 25.000 / 1.250.000 / 25,000
        return int(re.sub(r"[.,]", "", num)), True
    m = re.fullmatch(r"(\d{1,3}(?:[.,]\d{3})+)[.,]\d{1,2}", num)   # 25.000,50
    if m:
        return int(re.sub(r"[.,]", "", m.group(1))), True
    return None, has_rp                                   # "25.5" tanpa satuan -> tidak jelas


def extract_amount(text: str) -> AmountResult:
    text = _TIME_NOISE.sub(" ", text)
    strong, bad, weak = [], [], []
    for m in AMOUNT_RE.finditer(text):
        if UNIT_AFTER.match(text[m.end():]):     # "2 kg", "1.5 liter" = kuantitas
            continue
        value, is_strong = _parse_number(m.group("num"), m.group("suf"), bool(m.group("rp")))
        if value is not None and (value <= 0 or value > MAX_AMOUNT):
            value = None
        if value is not None and is_strong:
            strong.append((m, value))
        elif is_strong or m.group("suf") or m.group("rp"):
            bad.append(m)
        else:
            weak.append(m)

    if bad:
        return AmountResult("ambiguous", reason="bad_format", remainder=_tidy(text))
    if len(strong) > 1:
        return AmountResult("ambiguous", reason="multiple", remainder=_tidy(text))
    if not strong:
        if weak:
            return AmountResult("ambiguous", reason="bare_number", remainder=_tidy(text))
        return AmountResult("none", remainder=_tidy(text))

    m, value = strong[0]
    before = text[: m.start()]
    mult = _MULTIPLIER.search(before)            # "2 x 5k" = 10.000
    if mult:
        value *= int(mult.group(1))
        before = before[: mult.start()]
    return AmountResult("ok", amount=value, remainder=_tidy(before + " " + text[m.end():]))


def _tidy(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


_BARE_OK_WORDS = {"aja", "doang", "sekitar", "kira", "harganya", "harga", "ya", "deh", "tadi", "nih", "rp", "kok"}


def parse_bare_amount(text: str) -> int | None:
    """Untuk balasan klarifikasi: '18k', '18rb aja', 'rp 18.000'. None kalau bukan sekadar nominal."""
    r = extract_amount(text)
    if r.status != "ok":
        return None
    words = re.sub(r"[^a-z ]+", " ", r.remainder.lower()).split()
    if all(w in _BARE_OK_WORDS for w in words):
        return r.amount
    return None
