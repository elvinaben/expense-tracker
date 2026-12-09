"""Regression set for KB coverage and matching rules. Add a line here whenever a real miscategorization is fixed."""
import pytest

CASES = {
    # --- ambiguous food defaults from the project spec
    "indomie": "Groceries", "indomie telur": "Eating Out", "roti": "Groceries", "roti bakar": "Eating Out",
    "ayam": "Groceries", "ayam goreng": "Eating Out", "ayam geprek": "Eating Out", "kopi": "Eating Out",
    "kopi sachet": "Groceries", "kopi 1 renceng": "Groceries", "susu": "Groceries", "es susu": "Eating Out",
    "susu jahe": "Eating Out", "telur": "Groceries", "telur gulung": "Eating Out", "nasi goreng": "Eating Out",
    "bumbu masak": "Groceries", "royco": "Groceries", "sayur": "Groceries", "konser": "Entertainment",
    "xxi": "Entertainment", "kfc": "Eating Out", "rinso": "Toiletry", "pasta gigi": "Toiletry",
    # --- raw ingredient + dish marker => cooked dish
    "ayam woku": "Eating Out", "mie kangkung": "Eating Out", "tumis kangkung": "Eating Out",
    "telur dadar": "Eating Out", "tahu bakso": "Eating Out", "minyak goreng": "Groceries", "minyak goreng 2l": "Groceries",
    # --- generic words must not beat the specific item
    "langganan disney": "Entertainment", "tiket coldplay": "Entertainment", "bayar listrik": "Bills & Utilities",
    "bayar air": "Bills & Utilities", "bayar kos": "Bills & Utilities", "tiket bus": "Transport",
    # --- previously wrong
    "pembersih wajah": "Toiletry", "sedotan": "Shopping", "lakban 2 inch": "Shopping", "gelas plastik": "Shopping",
    # --- regional food / drinks / chains
    "gudeg komplit": "Eating Out", "sate taichan": "Eating Out", "mixue ice cream": "Eating Out",
    "es campur durian": "Eating Out", "nasi ayam hainan": "Eating Out", "bubur manado": "Eating Out",
    "kopi gula aren": "Eating Out", "kopi kenangan": "Eating Out", "mie gacoan": "Eating Out", "hokben": "Eating Out",
    "makan siang": "Eating Out", "boba": "Eating Out", "teh pucuk": "Eating Out",
    # --- groceries / FMCG
    "beras 5kg": "Groceries", "kecap bango": "Groceries", "sosis so nice": "Groceries", "susu ultra": "Groceries",
    "kopi kapal api": "Groceries", "alfamart": "Groceries", "pasar pagi": "Groceries", "chitato": "Groceries",
    "bengbeng": "Groceries", "sayur bayam": "Groceries", "cabe keriting": "Groceries", "tepung roti": "Groceries",
    # --- toiletry / home
    "lotion": "Toiletry", "sabun colek": "Toiletry", "cairan pel": "Toiletry", "sampo anak": "Toiletry",
    "pembalut laurier": "Toiletry", "sunscreen wardah": "Toiletry", "skintific": "Toiletry", "sabun cuci piring": "Toiletry",
    # --- transport / bills / entertainment / health / shopping / education / income
    "gocar ke kantor": "Transport", "parkir bandara": "Transport", "tol cipularang": "Transport", "krl": "Transport",
    "token listrik": "Bills & Utilities", "tagihan indihome": "Bills & Utilities", "pulsa 50k": "Bills & Utilities",
    "laundry": "Bills & Utilities", "cicilan motor": "Bills & Utilities",
    "netflix": "Entertainment", "top up genshin": "Entertainment", "main billiard": "Entertainment",
    "obat flu": "Health", "vitamin d3": "Health", "dokter gigi": "Health", "tolak angin": "Health", "gym": "Health",
    "kaos polos": "Shopping", "case iphone": "Shopping", "mouse logitech": "Shopping", "tumblr": "Shopping",
    "hiasan meja": "Shopping", "casing hp": "Shopping", "shopee": "Shopping",
    "buku latihan soal": "Education", "uang kuliah": "Education", "coursera": "Education", "fotokopi": "Education",
    "gaji": "Income", "thr": "Income", "bonus": "Income",
}


@pytest.mark.parametrize("text,expected", sorted(CASES.items()))
def test_category(deps, text, expected):
    hit = deps.kb.lookup(1, text)
    assert hit is not None, f"{text!r} not in KB"
    assert hit.category == expected, f"{text!r} -> {hit.category}"


def test_typos_do_not_cross_to_unrelated_words(deps):
    # 'bayar' must not turn into 'bayam' (Groceries), 'wajah' not into 'wajan' (Shopping).
    # Weak resemblance to the right family is allowed, but must be flagged as uncertain.
    for text, wrong in (("bayar", "Groceries"), ("wajah", "Shopping")):
        hit = deps.kb.lookup(1, text)
        assert hit is None or (hit.category != wrong and hit.confidence < 0.6), (text, hit)


def test_rules_file_is_hot_reloadable(deps, tmp_path):
    rules = tmp_path / "rules.yaml"
    rules.write_text("weak_keywords: []\ningredients: [ayam]\ndish_markers: [zzz]\n", encoding="utf-8")
    deps.kb.rules_path = rules
    deps.kb.reload()
    assert deps.kb.lookup(1, "ayam zzz").category == "Eating Out"
    assert deps.kb.lookup(1, "ayam yyy").category == "Groceries"  # no marker -> stays raw ingredient
