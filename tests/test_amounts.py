import pytest
from app.amounts import extract_amount, parse_bare_amount


@pytest.mark.parametrize("text,expected", [
    ("25k", 25_000), ("25rb", 25_000), ("25 ribu", 25_000), ("50.2k", 50_200), ("1,5jt", 1_500_000),
    ("1.5 juta", 1_500_000), ("rp25.000", 25_000), ("Rp 25.000,-", 25_000), ("25000", 25_000),
    ("25.000", 25_000), ("1.250.000", 1_250_000), ("2 x 5k", 10_000), ("telur 2 kg 28k", 28_000),
    ("jam 10.30 makan 20k", 20_000), ("kfc25k", 25_000),
])
def test_ok(text, expected):
    r = extract_amount(text)
    assert r.status == "ok" and r.amount == expected


@pytest.mark.parametrize("text", ["kopi 18", "25.5", "1.500k", "kfc 25k 30k", "token 123456789012345"])
def test_never_guess(text):
    r = extract_amount(text)
    assert r.status == "ambiguous" and r.amount is None


def test_none():
    assert extract_amount("halo apa kabar").status == "none"


def test_bare_amount():
    assert parse_bare_amount("18rb aja") == 18_000
    assert parse_bare_amount("rp 18.000") == 18_000
    assert parse_bare_amount("kfc 18k") is None
