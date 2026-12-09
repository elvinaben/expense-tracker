"""Contoh dari spesifikasi produk harus lolos persis."""
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from app import services as svc
from app.config import LOW_CONFIDENCE

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=ZoneInfo("Asia/Jakarta"))


def log(session, text, tg_id=1):
    user = svc.get_or_create_user(session, tg_id)
    return user, svc.process_message(session, user, text, now=NOW)


@pytest.mark.parametrize("text,desc,amount,cat", [
    ("kfc 25k", "KFC", 25_000, "Eating Out"),
    ("ayam goreng 30k", "ayam goreng", 30_000, "Eating Out"),
    ("rinso 50.2k", "Rinso", 50_200, "Toiletry"),
    ("pasta gigi 20k", "pasta gigi", 20_000, "Toiletry"),
    ("nonton 30k", "nonton", 30_000, "Entertainment"),
    ("xxi 30k", "XXI", 30_000, "Entertainment"),
    ("konser 500rb", "konser", 500_000, "Entertainment"),
    ("bumbu masak 15k", "bumbu masak", 15_000, "Groceries"),
    ("telur 28k", "telur", 28_000, "Groceries"),
    ("royco 3k", "Royco", 3_000, "Groceries"),
    ("telur gulung 5k", "telur gulung", 5_000, "Eating Out"),
    ("nasi goreng 25k", "nasi goreng", 25_000, "Eating Out"),
    # kasus ambigu: default yang ditetapkan di spesifikasi
    ("indomie 3k", "Indomie", 3_000, "Groceries"),
    ("indomie telur 15k", "Indomie telur", 15_000, "Eating Out"),
    ("roti 15k", "roti", 15_000, "Groceries"),
    ("roti bakar 15k", "roti bakar", 15_000, "Eating Out"),
    ("ayam 30k", "ayam", 30_000, "Groceries"),
    ("ayam geprek 20k", "ayam geprek", 20_000, "Eating Out"),
    ("kopi 18k", "kopi", 18_000, "Eating Out"),
    ("kopi sachet 5k", "kopi sachet", 5_000, "Groceries"),
    ("kopi 1 renceng 12k", "kopi 1 renceng", 12_000, "Groceries"),
    ("susu 20k", "susu", 20_000, "Groceries"),
    ("es susu 8k", "es susu", 8_000, "Eating Out"),
    ("susu jahe 8k", "susu jahe", 8_000, "Eating Out"),
])
def test_spec_examples(session, text, desc, amount, cat):
    _, res = log(session, text)
    assert len(res.txs) == 1
    tx = res.txs[0]
    assert (tx.amount, tx.category) == (amount, cat), tx.category
    assert tx.description.lower() == desc.lower()
    assert tx.confidence >= LOW_CONFIDENCE


def test_split_items(session):
    _, res = log(session, "kfc 25k, rinso 50.2k")
    assert [(t.description, t.category) for t in res.txs] == [("KFC", "Eating Out"), ("Rinso", "Toiletry")]


def test_combined_groceries(session):
    _, res = log(session, "sayur + tahu tempe 20k")
    assert res.txs[0].category == "Groceries" and res.txs[0].amount == 20_000


def test_income(session):
    _, res = log(session, "gaji 5jt")
    assert res.txs[0].type == "income" and res.txs[0].category == "Income"


def test_typo_and_spacing_still_match(session):
    _, res = log(session, "nasigoreng 25k, baksoo 20k")
    assert [t.category for t in res.txs] == ["Eating Out", "Eating Out"]


def test_very_short_typos_are_not_guessed(session):
    # "kfcc" (4 huruf) terlalu berisiko ditebak -> Other + ❓, user tinggal koreksi sekali
    _, res = log(session, "kfcc 20k")
    assert res.txs[0].category == "Other" and res.txs[0].confidence == 0


def test_longest_phrase_with_extra_words(session):
    _, res = log(session, "ayam goreng pak budi 30k")
    assert res.txs[0].category == "Eating Out"


def test_unknown_item_is_other_and_flagged(session):
    _, res = log(session, "zzqxv 10k")
    tx = res.txs[0]
    assert tx.category == "Other" and tx.confidence < LOW_CONFIDENCE


def test_only_ask_when_amount_unclear(session):
    _, res = log(session, "kopi")           # item dikenal, nominal tidak ada -> tanya nominal
    assert not res.txs and len(res.clarify) == 1
    _, res = log(session, "halo")           # bukan pengeluaran -> abaikan
    assert res.unknown


def test_partial_message_saves_valid_and_asks_rest(session):
    _, res = log(session, "kfc 25k, kopi 18")
    assert len(res.txs) == 1 and len(res.clarify) == 1


def test_duplicate_telegram_delivery_ignored(session):
    user = svc.get_or_create_user(session, 1)
    svc.process_message(session, user, "kfc 25k", tg_message_id=77, now=NOW)
    again = svc.process_message(session, user, "kfc 25k", tg_message_id=77, now=NOW)
    assert again.duplicate and not again.txs


def test_unknown_item_description_kept_as_typed(session):
    _, res = log(session, "zzqxv 10k")
    assert res.txs[0].description == "zzqxv"
