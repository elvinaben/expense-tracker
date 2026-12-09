from datetime import date
from app.parser import parse_message

TODAY = date(2026, 12, 9)   # Rabu


def d(text):
    return [i.tx_date for i in parse_message(text, TODAY)]


def test_default_today():
    assert d("kfc 25k") == [TODAY]


def test_kemarin_leading_applies_to_all():
    assert d("kemarin kfc 25k, rinso 50k") == [date(2026, 12, 8)] * 2


def test_trailing_only_that_segment():
    assert d("kfc 25k kemarin, rinso 50k") == [date(2026, 12, 8), TODAY]


def test_date_header_line():
    assert d("kemarin\nkfc 25k\nrinso 50k") == [date(2026, 12, 8)] * 2


def test_english_and_variants():
    assert d("yesterday lunch 50k") == [date(2026, 12, 8)]
    assert d("kmrn bakso 15k") == [date(2026, 12, 8)]
    assert d("kemarin lusa grab 20k") == [date(2026, 12, 7)]
    assert d("2 hari lalu grab 20k") == [date(2026, 12, 7)]
    assert d("3 days ago parkir 5k") == [date(2026, 12, 6)]


def test_weekday():
    assert d("senin lalu bensin 30k") == [date(2026, 12, 7)]
    assert d("rabu lalu bensin 30k") == [date(2026, 12, 2)]   # hari ini Rabu -> minggu lalu


def test_explicit_dates():
    assert d("5 des nonton 30k") == [date(2026, 12, 5)]
    assert d("5 desember 2025 nonton 30k") == [date(2025, 12, 5)]
    assert d("tgl 3 listrik 200rb") == [date(2026, 12, 3)]
    assert d("12/11 kfc 25k") == [date(2026, 11, 12)]
    assert d("2026-12-01 kfc 25k") == [date(2026, 12, 1)]


def test_future_date_rolls_back_a_year():
    assert d("25/12 kfc 25k") == [date(2025, 12, 25)]


def test_fraction_is_not_a_date():
    assert d("1/2 kg ayam 30k") == [TODAY]
