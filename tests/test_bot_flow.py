"""Simulasi percakapan end-to-end (tanpa jaringan Telegram): teks -> tombol Ubah -> kategori baru -> hapus."""
from datetime import datetime, timezone

from app import bot, reports, services as svc
from app.db import ReportSetting, Transaction

REF = (111, 222)   # chat_id, message_id pesan bot


def send(s, user, text, ud, mid=1):
    return bot.handle_text(s, user, text, mid, ud)


def buttons(markup):
    return [(b.text, b.callback_data) for row in markup.inline_keyboard for b in row]


def test_full_conversation(session):
    s, ud = session, {}
    user = svc.get_or_create_user(s, 1)

    out = send(s, user, "kfc 25k, rinso 50.2k", ud)
    r = out.replies[0]
    assert r.text.splitlines()[0] == "✅ Dicatat:"
    assert "1. KFC: Rp25.000 → Eating Out" in r.text and "2. Rinso: Rp50.200 → Toiletry" in r.text
    labels = [t for t, _ in buttons(r.markup)]
    assert labels == ["✏️ Ubah #1", "✏️ Ubah #2"]      # tidak ada tombol "Sudah benar"

    # Ubah #2 -> daftar kategori
    ed_data = buttons(r.markup)[1][1]
    cb = bot.handle_callback(s, user, ed_data, ud, REF)
    assert "Pilih kategori untuk Rinso" in cb.edit_text
    cat_buttons = dict(buttons(cb.edit_markup))
    assert "➕ Kategori baru" in cat_buttons and "🗑 Hapus" in cat_buttons

    # pilih Shopping
    shopping = next(d for t, d in buttons(cb.edit_markup) if t.endswith("Shopping"))
    cb = bot.handle_callback(s, user, shopping, ud, REF)
    assert "2. Rinso: Rp50.200 → Shopping" in cb.edit_text
    assert cb.replies[0].text == "Oke, Rinso sekarang masuk Shopping. Aku ingat untuk berikutnya 👍"

    # input berikutnya memakai koreksi
    assert "→ Shopping" in send(s, user, "rinso 55k", ud, mid=2).replies[0].text


def test_new_category_flow(session):
    s, ud = session, {}
    user = svc.get_or_create_user(s, 1)
    r = send(s, user, "zzqxv 10k", ud).replies[0]
    assert "❓" in r.text                                   # belum yakin -> ditandai
    cb = bot.handle_callback(s, user, buttons(r.markup)[0][1], ud, REF)
    nc = next(d for t, d in buttons(cb.edit_markup) if "Kategori baru" in t)
    cb = bot.handle_callback(s, user, nc, ud, REF)
    assert "Ketik nama kategori" in cb.edit_text and ud["new_cat"]
    out = send(s, user, "Hobi", ud, mid=3)
    assert "sekarang masuk Hobi" in out.replies[0].text
    assert "→ Hobi" in out.edit.text and out.edit.message_id == REF[1] and "new_cat" not in ud
    assert "→ Hobi" in send(s, user, "zzqxv 12k", ud, mid=4).replies[0].text


def test_expense_while_waiting_for_category_name_is_not_swallowed(session):
    s, ud = session, {}
    user = svc.get_or_create_user(s, 1)
    r = send(s, user, "zzqxv 10k", ud).replies[0]
    cb = bot.handle_callback(s, user, buttons(r.markup)[0][1], ud, REF)
    bot.handle_callback(s, user, next(d for t, d in buttons(cb.edit_markup) if "Kategori baru" in t), ud, REF)
    out = send(s, user, "kfc 25k", ud, mid=5)
    assert "KFC: Rp25.000" in out.replies[0].text and "new_cat" not in ud


def test_clarify_amount_flow(session):
    s, ud = session, {}
    user = svc.get_or_create_user(s, 1)
    out = send(s, user, "kopi", ud)
    assert out.replies[0].text == 'Berapa nominal untuk "kopi"?'
    out = send(s, user, "18rb aja", ud, mid=2)
    assert "kopi: Rp18.000 → Eating Out" in out.replies[0].text and "clarify" not in ud


def test_clarify_abandoned_when_user_sends_new_expense(session):
    s, ud = session, {}
    user = svc.get_or_create_user(s, 1)
    send(s, user, "kopi", ud)
    out = send(s, user, "kfc 25k", ud, mid=2)
    assert "KFC" in out.replies[0].text and "clarify" not in ud


def test_unknown_chat_gets_hint_not_a_question(session):
    out = send(session, svc.get_or_create_user(session, 1), "halo kak", {})
    assert out.replies[0].text.startswith("Aku belum nemu nominalnya")


def test_yesterday_header_and_delete_flow(session):
    s, ud = session, {}
    user = svc.get_or_create_user(session, 1)
    r = send(s, user, "kemarin kfc 25k, rinso 50k", ud).replies[0]
    assert r.text.startswith("✅ Dicatat (kemarin):")
    ed = buttons(r.markup)[0][1]
    cb = bot.handle_callback(s, user, ed, ud, REF)
    dl = next(d for t, d in buttons(cb.edit_markup) if "Hapus" in t)
    cb = bot.handle_callback(s, user, dl, ud, REF)
    assert cb.edit_text.startswith("Hapus KFC Rp25.000?")
    dy = next(d for t, d in buttons(cb.edit_markup) if t == "Ya, hapus")
    cb = bot.handle_callback(s, user, dy, ud, REF)
    assert "KFC" not in cb.edit_text and "Rinso" in cb.edit_text
    assert s.query(Transaction).filter_by(user_id=user.id).count() == 1


def test_other_users_buttons_do_not_work(session):
    s, ud = session, {}
    a, b = svc.get_or_create_user(s, 1), svc.get_or_create_user(s, 2)
    r = send(s, a, "kfc 25k", ud).replies[0]
    cb = bot.handle_callback(s, b, buttons(r.markup)[0][1], {}, REF)
    assert cb.toast == "Transaksi itu sudah tidak ada."


def test_english_user_gets_english_replies(session):
    out = send(session, svc.get_or_create_user(session, 1), "yesterday lunch 50k", {})
    assert out.replies[0].text.startswith("✅ Logged (yesterday):")


def test_commands(session):
    s, ud = session, {}
    user = svc.get_or_create_user(s, 1)
    send(s, user, "kfc 25k, grab 30k, gaji 5jt", ud)
    assert "Hari ini" in bot.cmd_hariini(s, user, [])[0].text
    assert "Eating Out: Rp25.000" in bot.cmd_minggu(s, user, [])[0].text
    assert "Pemasukan: Rp5.000.000" in bot.cmd_bulan(s, user, [])[0].text
    assert "Hobi" in bot.cmd_kategori(s, user, ["tambah", "Hobi"])[0].text
    assert bot.cmd_budget(s, user, [])[0].text.startswith("Fitur budget belum")
    assert "aktif" in bot.cmd_laporan(s, user, ["jumat", "07:30"])[0].text
    assert "mati" in bot.cmd_laporan(s, user, ["off"])[0].text
    assert bot.cmd_kbreview(s, user, []) == []             # bukan admin -> diam


def test_scheduler_sends_once_per_week_at_user_time(session):
    s = session
    user = svc.get_or_create_user(s, 1)                      # WIB, default Senin 08:00
    svc.process_message(s, user, "kfc 25k", now=datetime(2026, 12, 3, 12, tzinfo=timezone.utc))

    def due(utc):
        return reports.collect_due_reports(s, utc)

    assert due(datetime(2026, 12, 7, 0, 59, tzinfo=timezone.utc)) == []      # Senin 07:59 WIB: belum
    got = due(datetime(2026, 12, 7, 1, 0, tzinfo=timezone.utc))              # Senin 08:00 WIB
    assert len(got) == 1 and got[0].telegram_id == 1 and got[0].has_data
    assert got[0].week_start.isoformat() == "2026-11-30"
    reports.mark_report_sent(s, user.id, got[0].local_day)
    assert due(datetime(2026, 12, 7, 5, 0, tzinfo=timezone.utc)) == []       # sudah terkirim
    assert due(datetime(2026, 12, 8, 1, 0, tzinfo=timezone.utc)) == []       # bukan Senin
    assert len(due(datetime(2026, 12, 14, 1, 0, tzinfo=timezone.utc))) == 1  # Senin berikutnya
    s.get(ReportSetting, user.id).enabled = False
    assert due(datetime(2026, 12, 21, 1, 0, tzinfo=timezone.utc)) == []      # dimatikan via /laporan off
