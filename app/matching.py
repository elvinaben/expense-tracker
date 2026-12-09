"""Matching score: how well does a typed item resemble a KB keyword? (no LLM, runs locally in milliseconds)

Token-aligned similarity, so short fragments cannot match inside longer words ('bun' in 'sabun',
'ban' in 'sumbangan'):

  score = 2 * (matched characters) / (key characters + query characters)      range 0..1

* Two tokens match when equal, or when both are 4+ letters and similar enough (typos): >= 0.8 for 6+ letters,
  >= 0.9 for shorter words (so 'bayar' is not 'bayam' and 'wajah' is not 'wajan', but 'rinsoo' is 'rinso').
* Tokens with digits ('770g', '2l', '12k') are quantities, not words: ignored when the query has real words.
* Each token is used once, so extra words in the query lower the score a little instead of being ignored.
* Spacing variants ('pastagigi' ~ 'pasta gigi', 'bengbeng' ~ 'beng beng') are scored on the joined form.
"""
from __future__ import annotations

from dataclasses import dataclass

from rapidfuzz import fuzz

TOKEN_MIN_SIM = 0.8
TOKEN_MIN_SIM_SHORT = 0.9
JOINED_MIN_SIM = 0.85


@dataclass
class Scored:
    score: float
    key: str
    category: str


class Index:
    """Pre-tokenized keywords for fast scoring."""

    def __init__(self, pairs: list[tuple[str, str]]):
        self.items = [(k, c, k.split(" "), k.replace(" ", "")) for k, c in pairs]

    def __len__(self) -> int:
        return len(self.items)


def _tok_sim(a: str, b: str) -> float:
    if a == b:
        return 1.0
    if len(a) < 4 or len(b) < 4:
        return 0.0
    s = fuzz.ratio(a, b) / 100
    return s if s >= (TOKEN_MIN_SIM if min(len(a), len(b)) >= 6 else TOKEN_MIN_SIM_SHORT) else 0.0


def score(key_tokens: list[str], key_joined: str, q_tokens: list[str], q_joined: str) -> float:
    kl = sum(map(len, key_tokens))
    ql = sum(map(len, q_tokens))
    if not kl or not ql:
        return 0.0
    best = 0.0
    if (len(key_tokens) > 1 or len(q_tokens) > 1) and len(key_joined) >= 6 and len(q_joined) >= 6:
        s = fuzz.ratio(key_joined, q_joined) / 100
        if s >= JOINED_MIN_SIM:
            best = s
    cands = []
    for i, kt in enumerate(key_tokens):
        for j, qt in enumerate(q_tokens):
            s = _tok_sim(kt, qt)
            if s:
                cands.append((s, i, j))
    cands.sort(reverse=True)
    used_k: set[int] = set()
    used_q: set[int] = set()
    matched = 0.0
    for s, i, j in cands:
        if i in used_k or j in used_q:
            continue
        used_k.add(i)
        used_q.add(j)
        matched += s * (len(key_tokens[i]) + len(q_tokens[j])) / 2
    return max(best, 2 * matched / (kl + ql))


def top_matches(index: Index, query: str, limit: int = 3, min_score: float = 0.0) -> list[Scored]:
    """Best keywords for an already-normalized query, highest score first."""
    q_tokens = query.split(" ")
    words = [t for t in q_tokens if not any(c.isdigit() for c in t)]
    if words:
        q_tokens = words
    q_joined = "".join(q_tokens)
    initials = {t[:1] for t in q_tokens}
    out: list[Scored] = []
    for key, cat, kt, kj in index.items:
        # cheap pre-filter: share a first letter with some query word, or the joined forms start alike
        if not ({t[:1] for t in kt} & initials) and kj[:1] != q_joined[:1]:
            continue
        s = score(kt, kj, q_tokens, q_joined)
        if s > min_score:
            out.append(Scored(s, key, cat))
    out.sort(key=lambda x: (-x.score, -len(x.key)))
    return out[:limit]
