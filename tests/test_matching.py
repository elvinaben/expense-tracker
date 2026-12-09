"""Matching score: typo/spacing tolerance without an LLM, and no false confidence on unrelated text."""
import random

import pytest

from app.kb import norm
from app.matching import Index, top_matches

TYPOS = {
    "nasi gorng": "Eating Out", "indomie gorengg": "Groceries", "kopi kenangann": "Eating Out",
    "sabun lifeboy": "Toiletry", "pastagigi": "Toiletry", "rinsoo": "Toiletry", "starbuck": "Eating Out",
    "alfamrt": "Groceries", "ayam gorengg": "Eating Out", "es tehh manis": "Eating Out", "teh pucukk": "Eating Out",
    "pecel lelee": "Eating Out", "gojeek": "Transport", "tokopedya": "Shopping", "netflik": "Entertainment",
    "spotifi": "Entertainment", "sabunmandi": "Toiletry", "bengbeng": "Groceries", "indomi goreng": "Groceries",
    "rinsoo 770g": "Toiletry",
}


@pytest.mark.parametrize("text,expected", sorted(TYPOS.items()))
def test_typo_and_spacing_variants(deps, text, expected):
    hit = deps.kb.lookup(1, text)
    assert hit is not None and hit.category == expected, (text, hit)


@pytest.mark.parametrize("text", ["zorblax", "asdf", "patungan", "sumbangan", "tips"])
def test_unrelated_text_gets_no_match(deps, text):
    assert deps.kb.lookup(1, text) is None


def test_short_fragments_do_not_match_inside_words(deps):
    idx = deps.kb._index
    for q, bad in (("sumbangan", "ban"), ("spotifi", "pot"), ("sabun lifeboy", "bun")):
        assert all(t.key != bad for t in top_matches(idx, norm(q), 5, 0.5))


def test_uncertain_band_is_flagged_below_the_question_mark_threshold(deps):
    hit = deps.kb.lookup(1, "kondangan")          # resembles 'kenangan' (0.82): a weak guess, never confident
    assert hit is None or hit.confidence < deps.settings.low_confidence


def test_score_and_accept_thresholds_are_configurable(deps):
    deps.kb.accept = 0.99
    assert deps.kb.lookup(1, "starbuck").confidence < deps.settings.low_confidence
    deps.kb.accept, deps.kb.suggest = 0.85, 0.99
    assert deps.kb.lookup(1, "starbuck") is None


def test_synthetic_typos_keep_their_category(deps):
    """Take real keywords, damage them, and check we still land in the same category (seeded, deterministic)."""
    rnd = random.Random(7)
    pairs = [(k, c) for k, c in deps.kb._pairs if len(k) >= 7 and k.count(" ") <= 2]
    cat = dict(pairs)
    ok = total = 0
    for k, _ in rnd.sample(pairs, 300):
        i = rnd.randrange(1, len(k) - 2)
        if k[i] == " " or k[i + 1] == " ":
            continue
        q = rnd.choice([k[:i] + k[i + 1:], k[:i] + k[i] + k[i:], k[:i] + k[i + 1] + k[i] + k[i + 2:]])
        if q == k:
            continue
        hit = deps.kb.lookup(1, q)
        total += 1
        ok += bool(hit and hit.category == cat[k])
    assert total > 200 and ok / total >= 0.95, (ok, total)


def test_speed(deps):
    import time
    t = time.time()
    for _ in range(50):
        top_matches(deps.kb._index, "indomie gorengg", 3, 0.7)
    assert (time.time() - t) / 50 < 0.05      # well under 50 ms per item
