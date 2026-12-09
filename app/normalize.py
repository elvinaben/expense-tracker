"""Normalisasi teks untuk pencocokan KB (harus konsisten dengan cara KB seed ditulis)."""
from __future__ import annotations

import re

# kata pengisi yang dibuang dari deskripsi yang ditampilkan
DISPLAY_FILLER = {"beli", "bli", "bayar", "byr", "tadi", "barusan"}

# kata pengisi tambahan yang dibuang dari KEY (kunci KB)
KEY_FILLER = DISPLAY_FILLER | {
    "buat", "utk", "untuk", "di", "ke", "dari", "sama", "dgn", "dengan", "yg", "yang",
    "aku", "saya", "gw", "gue", "udah", "sudah", "lagi", "nih", "dong", "ya", "deh",
}

# satuan murni yang tidak membawa makna kategori ("bungkus", "renceng", "sachet" SENGAJA dipertahankan)
PURE_UNITS = {
    "kg", "g", "gr", "gram", "ons", "ml", "l", "ltr", "liter", "pcs", "pc",
    "buah", "biji", "porsi", "gelas", "botol", "bks", "pak", "butir", "x",
}
_NUM_UNIT = re.compile(r"^\d+(?:kg|g|gr|gram|ml|l|ltr|liter|pcs|pc|buah|biji|porsi|gelas|botol|bks|pak|butir|x)?$")


def normalize_text(text: str) -> str:
    """huruf kecil, semua non-alfanumerik jadi spasi, spasi dirapikan."""
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def make_key(text: str) -> str:
    """Kunci KB: normalisasi + buang angka, satuan murni, dan kata pengisi."""
    tokens = []
    for tok in normalize_text(text).split():
        if tok in KEY_FILLER or tok in PURE_UNITS or _NUM_UNIT.match(tok):
            continue
        tokens.append(tok)
    return " ".join(tokens)


def make_description(text: str) -> str:
    """Deskripsi untuk ditampilkan: rapikan spasi/tanda baca di tepi, buang kata pengisi."""
    text = re.sub(r"\s+", " ", text).strip(" ,;:.-+&/")
    words = [w for w in text.split(" ") if w.lower().strip(".,") not in DISPLAY_FILLER]
    cleaned = " ".join(words).strip(" ,;:.-+&/")
    return cleaned or text


_UPPER_STOP = {"kg", "gr", "ml", "ltr", "yg", "dgn", "tdk", "krn", "utk", "jgn", "sdh", "blm",
               "hrg", "pcs", "bks", "brp", "bsk", "lgs", "trs", "sbg", "tgl", "hr", "jt", "rb"}
_CONSONANT_ONLY = re.compile(r"^[bcdfghjklmnpqrstvwxyz]{2,5}$")


def prettify_acronyms(description: str) -> str:
    """kfc -> KFC, xxi -> XXI, cgv -> CGV, pln -> PLN. Kata biasa dibiarkan."""
    out = []
    for w in description.split(" "):
        lw = w.lower()
        if lw not in _UPPER_STOP and (_CONSONANT_ONLY.match(lw) or re.fullmatch(r"xx[iv]+", lw)):
            out.append(w.upper())
        else:
            out.append(w)
    return " ".join(out)


def title_span(description: str, keyword: str) -> str:
    """Beri huruf kapital awal pada bagian deskripsi yang cocok dengan keyword brand."""
    words = keyword.split()
    if not words:
        return description
    pattern = re.compile(r"[\W_]*".join(re.escape(w) for w in words), re.I)
    return pattern.sub(lambda m: " ".join(p.capitalize() for p in re.split(r"(\s+)", m.group(0)) if p.strip()), description, count=1)
