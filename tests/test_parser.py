from datetime import date

from app.parser import date_label, extract_date, find_amount, parse_message

TODAY = date(2026, 12, 9)  # a Wednesday


def p(text):
    return parse_message(text, TODAY)


def test_amount_formats():
    assert [e.amount for e in p("kfc 25k, rinso 50.2k")] == [25000, 50200]
    assert p("gaji 1,5jt")[0].amount == 1_500_000
    assert p("makan 1.5 juta")[0].amount == 1_500_000
    assert p("kopi rp25.000")[0].amount == 25000
    assert p("kopi 25rb")[0].amount == 25000
    assert p("kopi 25 ribu")[0].amount == 25000
    assert p("bakso 18000")[0].amount == 18000


def test_description_is_what_is_left():
    assert p("kfc 25k")[0].desc == "kfc"
    assert p("rp25.000 kopi susu")[0].desc == "kopi susu"


def test_split_keeps_decimal_commas():
    es = p("gaji 1,5jt, kopi 18k")
    assert [(e.desc, e.amount) for e in es] == [("gaji", 1_500_000), ("kopi", 18000)]


def test_small_plain_numbers_are_ambiguous_not_guessed():
    e = p("bensin 300")[0]
    assert (e.state, e.amount, e.raw) == ("ambig", None, 300)
    e = p("kopi 18")[0]
    assert e.state == "ambig"


def test_missing_amount():
    e = p("nasi goreng")[0]
    assert (e.state, e.amount) == ("missing", None)


def test_quantities_and_units_are_not_amounts():
    e = p("indomie 5 bungkus 15k")[0]
    assert e.amount == 15000 and e.desc == "indomie 5 bungkus"
    assert p("minyak goreng 2l 35k")[0].amount == 35000
    assert p("susu 500 ml 20k")[0].amount == 20000


def test_leading_date_applies_to_all_items():
    es = p("30 nov sedotan 40k, masker 40k, sabun muka 300k")
    assert [e.date for e in es] == [date(2026, 11, 30)] * 3
    assert [e.amount for e in es] == [40000, 40000, 300000]
    assert es[0].desc == "sedotan"


def test_kemarin_leading_vs_inline():
    es = p("kemarin gudeg 30k, kopi 10k")
    assert [e.date for e in es] == [date(2026, 12, 8)] * 2
    es = p("bensin kemarin 35rb, kfc 25k")
    assert es[0].date == date(2026, 12, 8) and es[1].date == TODAY


def test_other_date_forms():
    assert extract_date("makan 12/11", TODAY).date == date(2026, 11, 12)
    assert extract_date("tgl 3 kopi", TODAY).date == date(2026, 12, 3)
    assert extract_date("bensin senin lalu", TODAY).date == date(2026, 12, 7)
    assert extract_date("kopi kemarin lusa", TODAY).date == date(2026, 12, 7)
    assert extract_date("5 jan kopi", TODAY).date == date(2026, 1, 5)
    assert extract_date("25 des kado", TODAY).date == date(2025, 12, 25)  # future -> previous year
    assert extract_date("kopi", TODAY).date is None


def test_labels():
    assert date_label(TODAY, TODAY) is None
    assert date_label(date(2026, 12, 8), TODAY) == "kemarin"
    assert date_label(date(2026, 11, 30), TODAY) == "30 Nov"


def test_find_amount_none():
    assert find_amount("nasi goreng") is None
