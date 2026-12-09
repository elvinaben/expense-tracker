import math
from datetime import date

import pytest

from app.receipt_parser import OcrBox, group_rows, money_value, parse_receipt

TODAY = date(2026, 12, 9)


def mk_boxes(rows, skew_deg=0.0):
    """Buat kotak OCR sintetis: teks kiri di x=20, teks kanan (harga) di x=520, tiap baris 40px."""
    th = math.radians(skew_deg)
    rot = lambda x, y: (x * math.cos(th) - y * math.sin(th), x * math.sin(th) + y * math.cos(th))
    boxes = []
    for i, row in enumerate(rows):
        y = 40 + i * 40
        left, right = row if isinstance(row, tuple) else (row, None)
        for text, x in ((left, 20), (right, 520)):
            if text:
                w = len(text) * 12
                boxes.append(OcrBox(text, 0.99, [rot(x, y), rot(x + w, y), rot(x + w, y + 24), rot(x, y + 24)]))
    return boxes


RESTO = ["WARUNG BU TINI", "Jl. Melati No. 12, Jakarta", "Tel 021-5551234", ("09/12/2026 12:41", "Kasir: Ani"),
         "-----------------", ("Nasi Goreng Spesial", "25.000"), ("2 x Es Teh Manis", "10.000"),
         ("Ayam Geprek", "22.000"), ("Aqua 600ml", "5.000"), "-----------------", ("Subtotal", "62.000"),
         ("PB1 10%", "6.200"), ("Total", "68.200"), ("Tunai", "100.000"), ("Kembali", "31.800"), "Terima kasih"]


def parse(rows, skew=0.0):
    return parse_receipt(group_rows(mk_boxes(rows, skew)), TODAY)


def test_restaurant_receipt():
    r = parse(RESTO)
    assert r.merchant == "Warung Bu Tini" and r.date == date(2026, 12, 9) and r.printed_total == 68_200
    assert [(i.desc, i.amount) for i in r.items] == [
        ("Nasi Goreng Spesial", 25_000), ("2x Es Teh Manis", 10_000), ("Ayam Geprek", 22_000), ("Aqua 600ml", 5_000)]
    assert [(a.label, a.amount, a.apply) for a in r.adjustments] == [("PB1 10%", 6_200, True)]


@pytest.mark.parametrize("skew", [-3.0, 2.5, 4.0])
def test_skewed_photo_is_straightened(skew):
    r = parse(RESTO, skew)
    assert [i.amount for i in r.items] == [25_000, 10_000, 22_000, 5_000] and r.printed_total == 68_200


def test_tax_already_included_by_text():
    r = parse(["INDOMARET", "08/12/2026 18:03", ("INDOMIE GORENG 85G 3 x 3.500", "10.500"), ("TELUR AYAM 1KG", "28.000"),
               ("RINSO 800G", "24.500"), ("ROYCO AYAM 9G", "1.500"), ("Total Belanja", "64.500"),
               ("PPN 11% (sudah termasuk)", "6.395"), ("Tunai", "70.000"), ("Kembali", "5.500")])
    assert r.merchant == "Indomaret" and r.date == date(2026, 12, 8)
    assert [(i.desc, i.amount, i.qty) for i in r.items][0] == ("3x Indomie Goreng 85g", 10_500, 3)
    assert sum(i.amount for i in r.items) == 64_500
    assert [(a.label, a.apply) for a in r.adjustments] == [("PPN 11% (sudah termasuk)", False)]


def test_tax_included_detected_from_total_even_without_wording():
    r = parse(["TOKO A", ("SABUN LIFEBUOY", "5.000"), ("SHAMPO SUNSILK", "20.000"), ("Total", "25.000"), ("PPN 11%", "2.477")])
    assert r.adjustments[0].apply is False


def test_service_charge_and_ppn_both_added():
    r = parse(["RESTO X", ("Steak Sirloin", "70.000"), ("Es Jeruk", "30.000"), ("Sub Total", "100.000"),
               ("Service Charge 5%", "5.000"), ("PPN 11%", "11.550"), ("Grand Total", "116.550")])
    assert r.printed_total == 116_550
    assert [(a.label, a.amount, a.apply) for a in r.adjustments] == [("Service Charge 5%", 5_000, True), ("PPN 11%", 11_550, True)]


def test_discount_line():
    r = parse(["CAFE Y", ("Latte", "40.000"), ("Croissant", "60.000"), ("Subtotal", "100.000"),
               ("Diskon -10.000", ""), ("PB1 10%", "9.000"), ("Total", "99.000")])
    # baris diskon tanpa kolom kanan: angka ada di nama -> tetap terbaca
    assert {a.kind: (a.amount, a.apply) for a in r.adjustments} == {"discount": (10_000, True), "tax": (9_000, True)}


def test_two_line_item_is_merged():
    r = parse(["CAFE Z", "Nasi Goreng Spesial", ("2 x 12.500", "25.000"), ("Es Teh", "5.000"), ("Total", "30.000")])
    assert [(i.desc, i.amount) for i in r.items] == [("2x Nasi Goreng Spesial", 25_000), ("Es Teh", 5_000)]


def test_ocr_digit_confusion_in_prices():
    r = parse(["CAFE Z", ("Nasi Goreng", "25.OOO"), ("Es Teh", "l0.000"), ("Total", "35.000")])
    assert [i.amount for i in r.items] == [25_000, 10_000]


def test_header_footer_and_ids_are_not_items():
    r = parse(["CAFE Z", ("Kasir: Ani", "1"), ("Meja", "12"), "No. 000123", ("Struk No 123456", ""),
               ("Order #88", ""), ("NPWP 01.234.567.8-901.000", ""), ("Kopi Susu", "18.000"), ("Total", "18.000"),
               ("Pembulatan", "0"), ("Debit BCA", "18.000")])
    assert [i.desc for i in r.items] == ["Kopi Susu"]


def test_nothing_readable():
    r = parse(["abc", "def"])
    assert r.items == [] and r.printed_total is None and group_rows([]) == []


def test_future_date_is_ignored():
    r = parse(["CAFE Z", "01/01/2030 10:00", ("Kopi", "18.000")])
    assert r.date is None


@pytest.mark.parametrize("tok,val", [("25.000", 25_000), ("25,000", 25_000), ("Rp25.000", 25_000), ("25000", 25_000),
                                     ("25.000,-", 25_000), ("(2.000)", 2_000), ("-2.000", 2_000), ("1.250.000", 1_250_000),
                                     ("25.000,00", 25_000), ("25.OOO", 25_000)])
def test_money_value_ok(tok, val):
    assert money_value(tok) == val


@pytest.mark.parametrize("tok", ["12", "0001", "1.5", "abc", "2x", "12.41.05", "123456789012"])
def test_money_value_rejects_non_money(tok):
    assert money_value(tok) is None
