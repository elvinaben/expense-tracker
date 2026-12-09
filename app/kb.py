"""Knowledge base: pencocokan exact -> compact -> fuzzy -> n-gram (frasa terpanjang). Tanpa LLM."""
from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from rapidfuzz import fuzz, process

from .config import OTHER
from .normalize import normalize_text

KIND_CONF = {"chain": 0.97, "brand": 0.97, "item": 0.95, "generic": 0.90}
KIND_RANK = {"chain": 3, "brand": 3, "item": 2, "generic": 1}


@dataclass(frozen=True)
class Entry:
    keyword: str
    category: str
    kind: str | None     # chain/brand/item/generic (hanya KB global)
    source: str          # "user_kb" | "global_kb"


@dataclass
class CatResult:
    category: str
    confidence: float
    source: str                  # "user_kb" | "global_kb" | "fallback"
    keyword: str | None = None
    kind: str | None = None
    layer: str = "miss"


class KBIndex:
    def __init__(self, entries: Iterable[Entry] = ()):
        self.by_key: dict[str, Entry] = {e.keyword: e for e in entries}
        self.by_compact: dict[str, Entry] = {}
        for k, e in self.by_key.items():
            self.by_compact.setdefault(k.replace(" ", ""), e)
        self._choices = list(self.by_key)

    def __len__(self) -> int:
        return len(self.by_key)

    def exact(self, key: str) -> Entry | None:
        return self.by_key.get(key)

    def compact(self, key: str) -> Entry | None:
        return self.by_compact.get(key.replace(" ", ""))

    def fuzzy(self, key: str, cutoff: float) -> tuple[Entry, float] | None:
        if len(key) < 5 or not self._choices:
            return None
        r = process.extractOne(key, self._choices, scorer=fuzz.ratio, score_cutoff=cutoff)
        return (self.by_key[r[0]], r[1]) if r else None


def read_seed_csv(path: Path) -> dict[str, tuple[str, str]]:
    """keyword (ternormalisasi) -> (category, kind)"""
    out: dict[str, tuple[str, str]] = {}
    with open(path, newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            kw = normalize_text(row["keyword"])
            if kw:
                out[kw] = (row["category"].strip(), (row.get("kind") or "").strip())
    return out


# ---------------------------------------------------------------- categorize

def _conf_for(e: Entry, base: float | None = None) -> float:
    return base if base is not None else KIND_CONF.get(e.kind or "", 0.9)


def _ngram_hits(tokens: list[str], idx: KBIndex, fuzzy: bool) -> tuple[int, list[tuple[Entry, float]]]:
    """Frasa terpanjang yang cocok. -> (n, [(entry, skor)])"""
    for n in range(min(len(tokens), 4), 0, -1):
        hits = []
        for i in range(len(tokens) - n + 1):
            phrase = " ".join(tokens[i : i + n])
            e, score = idx.exact(phrase), 1.0
            if e is None and fuzzy:
                f = idx.fuzzy(phrase, 92)
                if f:
                    e, score = f[0], f[1] / 100
            if e:
                hits.append((e, score))
        if hits:
            return n, hits
    return 0, []


def _pick(hits: list[tuple[Entry, float]]) -> tuple[Entry, float, bool]:
    """Pilih entry terbaik. -> (entry, skor, konflik_kategori)"""
    cats = {e.category for e, _ in hits}
    best = max(hits, key=lambda h: (KIND_RANK.get(h[0].kind or "", 0), h[1]))
    return best[0], best[1], len(cats) > 1


def categorize(key: str, user_idx: KBIndex | None, global_idx: KBIndex) -> CatResult:
    """Urutan (berhenti di yang pertama cocok):
    1 user exact -> 2 user fuzzy -> 3 global exact/compact/fuzzy -> 4 frasa terpanjang -> 5 Other (❓)"""
    if not key:
        return CatResult(OTHER, 0.0, "fallback")
    tokens = key.split()

    if user_idx:
        e = user_idx.exact(key)
        if e:
            return CatResult(e.category, 1.0, "user_kb", e.keyword, None, "user_exact")
        e = user_idx.compact(key)
        if e and len(key) >= 4:
            return CatResult(e.category, 0.98, "user_kb", e.keyword, None, "user_compact")
        f = user_idx.fuzzy(key, 90)
        if f:
            return CatResult(f[0].category, round(min(0.95, f[1] / 100), 2), "user_kb", f[0].keyword, None, "user_fuzzy")

    e = global_idx.exact(key)
    if e:
        return CatResult(e.category, _conf_for(e), "global_kb", e.keyword, e.kind, "global_exact")
    e = global_idx.compact(key)
    if e and len(key) >= 4:
        return CatResult(e.category, round(_conf_for(e) - 0.02, 2), "global_kb", e.keyword, e.kind, "global_compact")
    f = global_idx.fuzzy(key, 90)
    if f:
        return CatResult(f[0].category, round(min(_conf_for(f[0]), f[1] / 100), 2), "global_kb", f[0].keyword, f[0].kind, "global_fuzzy")

    # 4. frasa terpanjang (user dulu kalau panjangnya sama)
    un, uh = _ngram_hits(tokens, user_idx, False) if user_idx else (0, [])
    gn, gh = _ngram_hits(tokens, global_idx, False)
    if un == 0 and gn == 0:
        un, uh = _ngram_hits(tokens, user_idx, True) if user_idx else (0, [])
        gn, gh = _ngram_hits(tokens, global_idx, True)
    if un == 0 and gn == 0:
        return CatResult(OTHER, 0.0, "fallback")

    use_user = un >= gn and un > 0
    n, hits = (un, uh) if use_user else (gn, gh)
    entry, score, conflict = _pick(hits)
    conf = (0.85 if n >= 2 else 0.80) - (0.05 if entry.kind == "generic" else 0.0)
    conf = round(conf * score, 2)
    if conflict:
        conf = min(conf, 0.70)    # beberapa kategori bersaing -> tandai ❓
    return CatResult(
        entry.category, conf, "user_kb" if use_user else "global_kb",
        entry.keyword, entry.kind, "ngram",
    )
