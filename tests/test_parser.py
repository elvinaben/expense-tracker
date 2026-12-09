from datetime import date
from app.parser import parse_message

TODAY = date(2026, 12, 9)


def p(text):
    return [(i.description, i.amount, i.status) for i in parse_message(text, TODAY)]


def test_multi_items_comma():
    assert p("kfc 25k, rinso 50.2k") == [("kfc", 25_000, "ok"), ("rinso", 50_200, "ok")]


def test_decimal_comma_not_split():
    assert p("laptop 1,5jt") == [("laptop", 1_500_000, "ok")]


def test_newlines():
    assert p("kfc 25k\nrinso 50k") == [("kfc", 25_000, "ok"), ("rinso", 50_000, "ok")]


def test_plus_separate_amounts_split():
    assert p("sayur 10k + tahu 10k") == [("sayur", 10_000, "ok"), ("tahu", 10_000, "ok")]


def test_plus_single_amount_combined():
    assert p("sayur + tahu tempe 20k") == [("sayur + tahu tempe", 20_000, "ok")]


def test_missing_and_ambiguous():
    assert p("kopi") == [("kopi", None, "no_amount")]
    assert p("kopi 18") == [("kopi 18", None, "ambiguous")]


def test_filler_removed_from_description():
    assert p("beli telur 28k") == [("telur", 28_000, "ok")]
