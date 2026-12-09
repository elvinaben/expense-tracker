from datetime import date, datetime
from zoneinfo import ZoneInfo

from app import bot, services as svc
from app.render import period_title, render_complete, render_period

TZ = ZoneInfo("Asia/Jakarta")
NOW = datetime(2026, 12, 9, 12, tzinfo=TZ)     # Rabu


def seed_day(session):
    u = svc.get_or_create_user(session, 1)
    svc.process_message(session, u, "kfc 25k, nasi padang 50k, rinso 50.2k", now=NOW)
    return u


def test_complete_is_grouped_per_category(session):
    u = seed_day(session)
    sm = svc.summarize(session, u, date(2026, 12, 9), date(2026, 12, 9))
    [text] = render_complete("Hari ini (9 Des)", sm)
    assert text.split("\n\n") == [
        "Hari ini (9 Des): Rp125.200",
        "Eating Out: Rp75.000\n• KFC: Rp25.000\n• nasi padang: Rp50.000",
        "Toiletry: Rp50.200\n• Rinso: Rp50.200",
    ]


def test_simple_is_totals_only(session):
    u = seed_day(session)
    sm = svc.summarize(session, u, date(2026, 12, 9), date(2026, 12, 9))
    text = render_period("Hari ini (9 Des)", sm)
    assert "• Eating Out: Rp75.000 (60%)" in text and "KFC" not in text


def test_multi_day_items_show_their_date(session):
    u = seed_day(session)
    svc.process_message(session, u, "8 des kfc 30k", now=NOW)
    a, b = svc.week_bounds(date(2026, 12, 9))
    [text] = render_complete("Minggu ini", svc.summarize(session, u, a, b))
    assert "• KFC: Rp30.000 (8 Des)" in text and "• KFC: Rp25.000 (9 Des)" in text


def test_long_complete_is_split_below_telegram_limit(session):
    u = svc.get_or_create_user(session, 1)
    for i in range(60):
        svc.process_message(session, u, ", ".join(f"kfc ayam crispy paket nomor {chr(65 + j)}{i} 25k" for j in range(5)), now=NOW)
    a, b = svc.month_bounds(date(2026, 12, 9))
    chunks = render_complete("Bulan ini", svc.summarize(session, u, a, b))
    assert len(chunks) > 1 and all(len(c) <= 3800 for c in chunks)
    assert sum(c.count("• KFC") + c.count("• kfc") for c in chunks) == 300     # tidak ada item hilang


def test_period_titles():
    today = date(2026, 12, 9)
    assert period_title(today, today, today) == "Hari ini (9 Des)"
    assert period_title(*svc.week_bounds(today), today) == "Minggu ini"
    assert period_title(*svc.month_bounds(today), today) == "Bulan ini"
    assert period_title(date(2026, 11, 30), date(2026, 12, 6), today) == "30 Nov – 6 Des"


def test_command_simple_by_default_complete_on_request_and_button(session):
    u = seed_day(session)
    [simple] = bot.cmd_hariini(session, u, [])
    assert "KFC" not in simple.text
    data = simple.markup.inline_keyboard[0][0]
    assert data.text == "📋 Lihat lengkap" and data.callback_data == "fl:2026-12-09:2026-12-09"
    [full] = bot.cmd_hariini(session, u, ["lengkap"])
    assert "• KFC: Rp25.000" in full.text and full.markup is None
    cb = bot.handle_callback(session, u, data.callback_data, {}, (1, 2))
    assert cb.replies[0].text == full.text


def test_empty_period_has_no_button(session):
    u = svc.get_or_create_user(session, 1)
    [r] = bot.cmd_hariini(session, u, [])
    assert r.markup is None and "belum ada catatan" in r.text


def test_weekly_report_button_opens_complete_view(session):
    u = svc.get_or_create_user(session, 1)
    svc.process_message(session, u, "kfc 25k", now=datetime(2026, 12, 3, 12, tzinfo=TZ))
    [r] = bot.cmd_laporan(session, u, ["sekarang"])
    cb = bot.handle_callback(session, u, r.markup.inline_keyboard[0][0].callback_data, {}, (1, 2))
    assert "Eating Out: Rp25.000\n• KFC: Rp25.000 (3 Des)" in cb.replies[0].text


def test_no_confirm_button_anywhere(session):
    u = svc.get_or_create_user(session, 1)
    out = bot.handle_text(session, u, "kfc 25k, rinso 50k", 1, {})
    assert "Sudah benar" not in str(out.replies[0].markup)
