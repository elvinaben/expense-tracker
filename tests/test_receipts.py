"""Draf struk: kategori, edit, prorate pajak, simpan final, dan alur tombol/teks."""
import asyncio
import math
from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app import bot, bot_receipt as rc, receipt_ocr, receipts as rcp, services as svc
from app.db import KBEntry, Transaction
from app.receipt_parser import OcrBox, RAdj, RItem, ParsedReceipt, group_rows, parse_receipt

TODAY = date(2026, 12, 9)
REF = (111, 222)


def parsed(items, adjs=(), total=None, merchant="Warung Bu Tini", d=date(2026, 12, 9)):
    return ParsedReceipt(merchant=merchant, date=d, items=[RItem(n, a) for n, a in items],
                         adjustments=list(adjs), printed_total=total)


RESTO = parsed([("Nasi Goreng Spesial", 25_000), ("Es Teh Manis", 10_000), ("Ayam Geprek", 22_000), ("Aqua 600ml", 5_000)],
               [RAdj("PB1 10%", 6_200, "tax")], 68_200)


def start(session, user_id=1, p=RESTO):
    user = svc.get_or_create_user(session, user_id)
    ud = {}
    d = rcp.create_draft(session, user, p, today=TODAY, msg_id=500)
    rcp.store_draft(ud, d)
    return user, ud, d


def btns(markup):
    return {b.text: b.callback_data for row in markup.inline_keyboard for b in row}


def test_prorate_is_exact():
    assert rcp.prorate([25_000, 10_000, 22_000, 5_000], 6_200) == [2_500, 1_000, 2_200, 500]
    for extra in (6_199, 1, -10_000, 12_345):
        out = rcp.prorate([33_333, 11_111, 7_000], extra)
        assert sum(out) == extra
    assert rcp.prorate([], 100) == [] and rcp.prorate([0, 0], 100) == [0, 0]


def test_draft_categorizes_items_with_same_kb_as_text_chat(session):
    _, _, d = start(session)
    assert [i["category"] for i in d["items"]][:3] == ["Eating Out", "Eating Out", "Eating Out"]
    assert d["date"] == "2026-12-09" and d["merchant"] == "Warung Bu Tini"


def test_draft_view_lists_tax_as_printed_at_the_bottom(session):
    _, _, d = start(session)
    text = rc.render_draft(d, TODAY)
    lines = text.splitlines()
    assert lines[0] == "🧾 Warung Bu Tini · 9 Des"
    assert "1. Nasi Goreng Spesial: Rp25.000 → Eating Out" in lines
    assert lines.index("PB1 10%: Rp6.200") > lines.index("4. Aqua 600ml: Rp5.000 → " + d["items"][3]["category"] + (" ❓" if d["items"][3]["confidence"] < 0.75 else ""))
    assert "Total struk: Rp68.200 ✓" in lines


def test_tax_is_prorated_only_after_ok(session):
    user, ud, d = start(session)
    assert session.query(Transaction).filter_by(user_id=user.id).count() == 0          # draf belum tercatat
    cb = bot.handle_callback(session, user, f"rc:ok:{d['id']}", ud, REF)
    txs = session.query(Transaction).filter_by(user_id=user.id).order_by(Transaction.id).all()
    assert [t.amount for t in txs] == [27_500, 11_000, 24_200, 5_500]
    assert sum(t.amount for t in txs) == 68_200 and all(t.tx_date == date(2026, 12, 9) for t in txs)
    assert "Pajak/diskon Rp6.200 dibagi proporsional" in cb.edit_text
    assert btns(cb.edit_markup)["✏️ Ubah #1"].startswith("ed:")             # setelah OK tetap bisa ubah kategori
    again = bot.handle_callback(session, user, f"rc:ok:{d['id']}", ud, REF)  # tekan OK dua kali: tidak dobel
    assert again.toast == rc.EXPIRED and session.query(Transaction).filter_by(user_id=user.id).count() == 4


def test_edited_category_and_amount_are_used_when_prorating(session):
    user, ud, d = start(session)
    shopping = next(c.id for c in svc.user_categories(session, user) if c.name == "Shopping")
    bot.handle_callback(session, user, f"rc:c:{d['id']}:3:{shopping}", ud, REF)     # Aqua -> Shopping
    out = rc.handle_text(session, user, "x", ud)                                    # tidak menunggu apa pun
    assert out is None
    bot.handle_callback(session, user, f"rc:a:{d['id']}:0", ud, REF)               # ubah nominal #1
    out = bot.handle_text(session, user, "30k", 1, ud)
    assert out.edit and "1. Nasi Goreng Spesial: Rp30.000" in out.edit.text and "⚠️" in out.edit.text
    bot.handle_callback(session, user, f"rc:ok:{d['id']}", ud, REF)
    txs = session.query(Transaction).filter_by(user_id=user.id).order_by(Transaction.id).all()
    assert txs[3].category == "Shopping" and txs[3].matched_source == "user_kb"
    assert sum(t.amount for t in txs) == 30_000 + 10_000 + 22_000 + 5_000 + 6_200


def test_category_edit_is_learned_immediately(session):
    user, ud, d = start(session)
    health = next(c.id for c in svc.user_categories(session, user) if c.name == "Health")
    bot.handle_callback(session, user, f"rc:c:{d['id']}:3:{health}", ud, REF)
    assert session.query(KBEntry).filter_by(source="user", user_id=user.id, keyword="aqua").one().category == "Health"
    assert svc.process_message(session, user, "aqua 5k").txs[0].category == "Health"      # chat teks ikut belajar
    other = svc.get_or_create_user(session, 2)
    assert svc.process_message(session, other, "aqua 5k").txs[0].category != "Health"     # user lain tidak terpengaruh


def test_included_tax_is_shown_but_not_prorated(session):
    p = parsed([("Telur Ayam 1kg", 28_000), ("Rinso 800g", 24_500)], [RAdj("PPN 11% (sudah termasuk)", 5_200, "tax", apply=False)], 52_500)
    user, ud, d = start(session, p=p)
    assert "PPN 11% (sudah termasuk): Rp5.200 (sudah termasuk, tidak dibagi)" in rc.render_draft(d, TODAY)
    bot.handle_callback(session, user, f"rc:ok:{d['id']}", ud, REF)
    assert [t.amount for t in session.query(Transaction).filter_by(user_id=user.id).order_by(Transaction.id)] == [28_000, 24_500]


def test_discount_is_prorated_as_negative(session):
    p = parsed([("Latte", 40_000), ("Croissant", 60_000)],
               [RAdj("Diskon", 10_000, "discount"), RAdj("PB1 10%", 9_000, "tax")], 99_000)
    user, ud, d = start(session, p=p)
    assert "Diskon: -Rp10.000" in rc.render_draft(d, TODAY)
    bot.handle_callback(session, user, f"rc:ok:{d['id']}", ud, REF)
    txs = session.query(Transaction).filter_by(user_id=user.id).order_by(Transaction.id).all()
    assert [t.amount for t in txs] == [39_600, 59_400]


def test_tax_menu_toggle_edit_and_delete(session):
    user, ud, d = start(session)
    cb = bot.handle_callback(session, user, f"rc:t:{d['id']}", ud, REF)
    assert "PB1 10% Rp6.200" in btns(cb.edit_markup)
    cb = bot.handle_callback(session, user, f"rc:tt:{d['id']}:0", ud, REF)          # tandai sudah termasuk
    assert d["adj"][0]["apply"] is False
    cb = bot.handle_callback(session, user, f"rc:te:{d['id']}:0", ud, REF)
    assert "Ketik nominal" in cb.edit_text
    out = bot.handle_text(session, user, "7000", 1, ud)
    assert d["adj"][0]["amount"] == 7_000 and out.edit
    cb = bot.handle_callback(session, user, f"rc:td:{d['id']}:0", ud, REF)
    assert d["adj"] == [] and "PB1" not in cb.edit_text


def test_delete_item_and_cancel(session):
    user, ud, d = start(session)
    cb = bot.handle_callback(session, user, f"rc:d:{d['id']}:0", ud, REF)
    assert len(d["items"]) == 3 and "Nasi Goreng Spesial" not in cb.edit_text and "⚠️" in cb.edit_text
    cb = bot.handle_callback(session, user, f"rc:x:{d['id']}", ud, REF)
    assert cb.edit_text == "Struk dibatalkan." and rcp.drafts_of(ud) == {}
    assert session.query(Transaction).filter_by(user_id=user.id).count() == 0


def test_new_category_for_item(session):
    user, ud, d = start(session)
    bot.handle_callback(session, user, f"rc:n:{d['id']}:1", ud, REF)
    out = bot.handle_text(session, user, "Minuman", 1, ud)
    assert d["items"][1]["category"] == "Minuman" and "sekarang masuk Minuman" in out.replies[0].text
    assert "rc_wait" not in ud


def test_waiting_state_does_not_swallow_a_new_expense(session):
    user, ud, d = start(session)
    bot.handle_callback(session, user, f"rc:a:{d['id']}:0", ud, REF)
    out = bot.handle_text(session, user, "kfc 25k", 7, ud)
    assert "KFC: Rp25.000" in out.replies[0].text and "rc_wait" not in ud
    assert d["items"][0]["amount"] == 25_000          # nominal item #1 memang 25.000 (tidak berubah)


def test_bad_amount_and_cancel_while_waiting(session):
    user, ud, d = start(session)
    bot.handle_callback(session, user, f"rc:a:{d['id']}:0", ud, REF)
    assert "Ketik nominalnya saja" in bot.handle_text(session, user, "hmm entahlah", 1, ud).replies[0].text
    assert "rc_wait" in ud
    out = bot.handle_text(session, user, "batal", 2, ud)
    assert out.replies[0].text == "Oke, batal." and "rc_wait" not in ud


def test_old_buttons_after_restart_are_handled(session):
    user = svc.get_or_create_user(session, 1)
    cb = bot.handle_callback(session, user, "rc:i:abcdef:0", {}, REF)
    assert cb.toast == rc.EXPIRED


def test_draft_limit(session):
    user, ud, _ = start(session)
    for _ in range(5):
        rcp.store_draft(ud, rcp.create_draft(session, user, RESTO, today=TODAY))
    assert len(rcp.drafts_of(ud)) == rcp.MAX_DRAFTS


# ---------------------------------------------------------------- foto (glue Telegram, OCR di-mock)

def fake_update_context(photo=True, caption=None, message_id=900):
    notice = SimpleNamespace(edit_text=AsyncMock())
    msg = SimpleNamespace(
        photo=[SimpleNamespace(file_id="f1", file_size=1000)] if photo else [], document=None, caption=caption,
        message_id=message_id, reply_text=AsyncMock(return_value=notice))
    update = SimpleNamespace(effective_message=msg, effective_user=SimpleNamespace(id=1))
    tg_file = SimpleNamespace(download_as_bytearray=AsyncMock(return_value=bytearray(b"img")))
    ctx = SimpleNamespace(bot=SimpleNamespace(get_file=AsyncMock(return_value=tg_file)), user_data={})
    return update, ctx, notice, msg


def boxes_for(rows):
    from test_receipt_parser import mk_boxes
    return mk_boxes(rows)


def test_photo_flow_creates_draft(session, monkeypatch):
    from test_receipt_parser import RESTO as ROWS
    monkeypatch.setattr(receipt_ocr, "read_boxes", lambda data: boxes_for(ROWS))
    update, ctx, notice, _ = fake_update_context(caption="kemarin")
    asyncio.run(rc.on_photo(update, ctx))
    text = notice.edit_text.call_args.args[0]
    assert text.startswith("🧾 Warung Bu Tini · ") and "PB1 10%: Rp6.200" in text
    (d,) = rcp.drafts_of(ctx.user_data).values()
    yesterday = date.fromordinal(svc.user_today(svc.get_or_create_user(session, 1)).toordinal() - 1)
    assert d["date"] == yesterday.isoformat() and d["msg_id"] == 900       # caption "kemarin" mengalahkan tanggal di struk


def test_photo_unreadable_gives_hint(session, monkeypatch):
    monkeypatch.setattr(receipt_ocr, "read_boxes", lambda data: [])
    update, ctx, notice, _ = fake_update_context()
    asyncio.run(rc.on_photo(update, ctx))
    assert "kirim sebagai File" in notice.edit_text.call_args.args[0] and rcp.drafts_of(ctx.user_data) == {}


def test_photo_when_ocr_not_installed(session, monkeypatch):
    def boom(data):
        raise receipt_ocr.OCRUnavailable("OCR belum terpasang. Jalankan: pip install -r requirements-ocr.txt")
    monkeypatch.setattr(receipt_ocr, "read_boxes", boom)
    update, ctx, notice, _ = fake_update_context()
    asyncio.run(rc.on_photo(update, ctx))
    assert "requirements-ocr.txt" in notice.edit_text.call_args.args[0]


def test_same_photo_delivered_twice_is_ignored(session, monkeypatch):
    from test_receipt_parser import RESTO as ROWS
    monkeypatch.setattr(receipt_ocr, "read_boxes", lambda data: boxes_for(ROWS))
    update, ctx, notice, msg = fake_update_context()
    asyncio.run(rc.on_photo(update, ctx))
    asyncio.run(rc.on_photo(update, ctx))
    assert len(rcp.drafts_of(ctx.user_data)) == 1 and msg.reply_text.await_count == 1


def test_missing_tax_line_can_be_added_from_the_gap(session):
    p = parsed([("Nasi Goreng Spesial", 25_000), ("Es Teh Manis", 10_000)], [], 38_500)    # baris pajak tidak terbaca OCR
    user, ud, d = start(session, p=p)
    text = rc.render_draft(d, TODAY)
    assert "⚠️ Total struk Rp38.500, hitunganku Rp35.000" in text
    label = "➕ Tambah selisih Rp3.500 sebagai pajak"
    assert label in btns(rc.draft_keyboard(d))
    cb = bot.handle_callback(session, user, f"rc:g:{d['id']}", ud, REF)
    assert "Pajak/biaya (selisih dari total struk): Rp3.500" in cb.edit_text and "Total struk: Rp38.500 ✓" in cb.edit_text
    assert not any(t.startswith("➕ Tambah selisih") for t in btns(cb.edit_markup))
    bot.handle_callback(session, user, f"rc:ok:{d['id']}", ud, REF)
    assert sum(t.amount for t in session.query(Transaction).filter_by(user_id=user.id)) == 38_500


def test_no_gap_button_when_total_matches_or_is_missing(session):
    _, _, d = start(session)
    assert not any("selisih" in t for t in btns(rc.draft_keyboard(d)))
    d["printed_total"] = None
    assert rcp.gap(d) == 0 and rcp.add_gap_as_tax(d) == 0


def test_leading_bare_quantity_is_not_part_of_the_name():
    r = parse_receipt(["CAFE Z", "1 GO-Burrito Barbacoa 73,458", "2 Es Teh 10.000", "7 Up 8.000", "Total 91.458"], TODAY)
    assert [(i.desc, i.qty) for i in r.items] == [("GO-Burrito Barbacoa", 1), ("2x Es Teh", 2), ("7 Up", 1)]


def test_unknown_items_fall_back_to_the_merchant_category(session):
    p = parsed([("zzqxv paket", 10_000), ("Rinso", 5_000)], merchant="KFC Sudirman")
    _, _, d = start(session, p=p)
    assert (d["items"][0]["category"], d["items"][0]["confidence"], d["items"][0]["source"]) == ("Eating Out", 0.6, "merchant")
    assert d["items"][1]["category"] == "Toiletry"                       # item yang dikenal tidak ditimpa konteks merchant
    assert "❓" in rc.render_draft(d, TODAY).splitlines()[1]               # tetap ditandai untuk dicek
    _, _, d2 = start(session, p=parsed([("zzqxv paket", 10_000)], merchant="Zzqx Place"))
    assert d2["items"][0]["category"] == "Other"                          # merchant tak dikenal: tetap Other


def test_final_amounts_match_printed_total_when_cashier_rounded(session):
    p = parsed([("A", 73_458), ("B", 73_458), ("C", 79_580), ("D", 67_337)], [RAdj("PB1", 29_383, "tax")], 323_200)
    user, ud, d = start(session, p=p)
    assert rcp.settle(d) == (29_367, -16)
    cb = bot.handle_callback(session, user, f"rc:ok:{d['id']}", ud, REF)
    txs = session.query(Transaction).filter_by(user_id=user.id).all()
    assert sum(t.amount for t in txs) == 323_200
    assert "Pajak/diskon Rp29.383 dibagi proporsional" in cb.edit_text and "Dibulatkan -Rp16 agar pas dengan total struk" in cb.edit_text


def test_no_rounding_note_when_totals_agree(session):
    user, ud, d = start(session)
    assert rcp.settle(d) == (6_200, 0)
    assert "Dibulatkan" not in bot.handle_callback(session, user, f"rc:ok:{d['id']}", ud, REF).edit_text
