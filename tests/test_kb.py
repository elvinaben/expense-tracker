import asyncio

from app.categorizer import categorize_many
from tests.conftest import FakeLlm


def look(deps, text, uid=1):
    h = deps.kb.lookup(uid, text)
    return h.category if h else None


def test_seed_loaded(deps):
    assert deps.conn.execute("SELECT COUNT(*) FROM kb_entries WHERE user_id=0").fetchone()[0] > 1500


def test_known_items(deps):
    cases = {
        "makan siang": "Eating Out", "lotion": "Toiletry", "hokben": "Eating Out", "kopi kenangan": "Eating Out",
        "indomie goreng": "Groceries", "indomie telur": "Eating Out", "telur gulung": "Eating Out", "telur": "Groceries",
        "rinso": "Toiletry", "tolak angin": "Health", "token listrik": "Bills & Utilities", "kopi sachet": "Groceries",
    }
    for text, cat in cases.items():
        assert look(deps, text) == cat, text


def test_fuzzy_typos_and_spacing(deps):
    assert look(deps, "bengbeng") == "Groceries"
    assert look(deps, "tumblr") == "Shopping"


def test_unknown_returns_none(deps):
    assert look(deps, "zorblax") is None


def test_user_correction_beats_global_and_stays_private(deps):
    deps.kb.learn(1, "rinso", "Shopping", "Toiletry", 3)
    assert look(deps, "rinso", uid=1) == "Shopping"
    assert look(deps, "rinso 770g", uid=1) == "Shopping"
    assert look(deps, "rinso", uid=2) == "Toiletry"


def test_promotion_needs_three_distinct_users(deps):
    assert deps.kb.learn(1, "gadget zorb", "Shopping", "Other", 3) is False
    assert deps.kb.learn(1, "gadget zorb", "Shopping", "Other", 3) is False  # same user again does not count twice
    assert deps.kb.learn(2, "gadget zorb", "Shopping", "Other", 3) is False
    assert look(deps, "gadget zorb", uid=9) is None
    assert deps.kb.learn(3, "gadget zorb", "Shopping", "Other", 3) is True
    assert look(deps, "gadget zorb", uid=9) == "Shopping"
    row = deps.conn.execute("SELECT * FROM kb_entries WHERE user_id=0 AND keyword='gadget zorb'").fetchone()
    assert row["source"] == "promoted" and row["needs_review"] == 1
    assert [r["keyword"] for r in deps.kb.pending_review()] == ["gadget zorb"]


def test_user_flipping_back_and_forth_counts_latest_only(deps):
    deps.kb.learn(1, "gadget x", "Shopping", None, 2)
    deps.kb.learn(1, "gadget x", "Other", None, 2)
    assert deps.kb.learn(2, "gadget x", "Shopping", None, 2) is False  # user 1's latest is 'Other'


def test_admin_entry_is_never_overridden_by_promotion_or_seed_reload(deps, settings):
    deps.kb.add_admin("sedotan", "Groceries")
    for u in (1, 2, 3):
        deps.kb.learn(u, "sedotan", "Shopping", None, 3)
    assert look(deps, "sedotan", uid=9) == "Groceries"
    deps.kb.load_seed(settings.kb_seed_path)
    assert look(deps, "sedotan", uid=9) == "Groceries"


def test_seed_reload_updates_seed_rows_only(deps, settings):
    deps.conn.execute("UPDATE kb_entries SET category='Other' WHERE keyword='rinso' AND user_id=0")
    deps.conn.commit()
    deps.kb.load_seed(settings.kb_seed_path)
    assert look(deps, "rinso", uid=9) == "Toiletry"


def test_export_roundtrip(deps, tmp_path):
    deps.kb.add_admin("zorblax", "Shopping")
    n = deps.kb.export_csv(tmp_path / "kb.csv")
    text = (tmp_path / "kb.csv").read_text(encoding="utf-8")
    assert n > 1500 and "zorblax,Shopping,,admin" in text


def test_llm_only_called_for_misses(deps):
    deps.llm = FakeLlm(deps.settings, {"zorblax": "Shopping"})
    cats = ["Shopping", "Other"]
    res = asyncio.run(categorize_many(deps.kb, deps.llm, 1, ["kfc", "zorblax"], cats))
    assert [(r.category, r.source) for r in res] == [("Eating Out", "global_kb"), ("Shopping", "ai_inference")]
    assert deps.llm.calls == [["zorblax"]]


def test_without_api_key_misses_become_low_confidence_other(deps):
    res = asyncio.run(categorize_many(deps.kb, deps.llm, 1, ["zorblax"], ["Other"]))
    assert res[0].category == "Other" and res[0].confidence < 0.6
