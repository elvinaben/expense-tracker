"""Telegram handlers (aiogram 3). Long polling, runs locally.

Interaction model: every logged batch gets one "✏️ Ubah #N" button per item. No confirm button:
an item you do not edit is assumed correct. Only explicit edits teach the KB.
"""
from __future__ import annotations

import io
import logging
from datetime import date, datetime
from zoneinfo import ZoneInfo

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.types import BufferedInputFile, CallbackQuery, Message

from . import db
from .categorizer import categorize_many
from .deps import Deps
from .llm import QuotaError
from .formatting import btn, display_desc, kb, picker_keyboard, picker_text, render_batch, rp
from .parser import Entry, find_amount, parse_message
from .reports import build_report, month_period, week_period

log = logging.getLogger(__name__)
router = Router()

# per-user in-memory conversation state (lost on restart, which is fine)
PENDING: dict[int, dict] = {}

START_TEXT = (
    "Halo! 👋 Aku bantu catat pengeluaranmu. Ketik santai aja, contoh:\n"
    "kfc 25k, rinso 50.2k\n"
    "Bisa juga kirim foto struk. Salah kategori? Tap ✏️ Ubah, aku ingat untuk berikutnya.\n\n"
    "🔒 Privasi: datamu hanya dipakai untuk mencatat dan merangkum pengeluaranmu. Koreksi kategorimu dipakai "
    "untuk memperbaiki hasil (anonim, dan hanya jika cukup banyak pengguna mengoreksi hal yang sama). "
    "Aku memberi insight pencatatan, bukan saran keuangan atau investasi.\n"
    "Hapus semua datamu kapan saja: /hapusdata\n\n"
    "Perintah: /hariini /minggu /bulan /hapus /kategori /kamus"
)

HELP_TEXT = ("Perintah: /hariini /minggu /bulan /hapus /kategori /kamus /hapusdata\n"
             "Atau langsung ketik: kfc 25k")


# ------------------------------------------------------------------ helpers
def _uid(m: Message | CallbackQuery) -> int:
    return m.from_user.id


def _setup(deps: Deps, m: Message | CallbackQuery) -> date:
    uid = _uid(m)
    db.ensure_user(deps.conn, uid, m.from_user.full_name, deps.settings.default_timezone)
    tz = db.get_timezone(deps.conn, uid, deps.settings.default_timezone)
    try:
        return datetime.now(ZoneInfo(tz)).date()
    except Exception:
        return datetime.utcnow().date()


def _is_admin(deps: Deps, uid: int) -> bool:
    return uid in deps.settings.admin_ids


async def _edit(bot, chat_id: int, message_id: int, text: str, markup=None) -> None:
    try:
        await bot.edit_message_text(text, chat_id=chat_id, message_id=message_id, reply_markup=markup)
    except TelegramBadRequest as e:  # "message is not modified" is harmless
        if "not modified" not in str(e):
            raise


async def _refresh_batch(bot, deps: Deps, uid: int, batch_id: str, chat_id: int, message_id: int, today: date) -> None:
    batch, rows = db.get_batch(deps.conn, uid, batch_id)
    if not batch or not rows:
        await _edit(bot, chat_id, message_id, "Catatan ini sudah dihapus.")
        return
    text, markup = render_batch(batch, rows, today, deps.settings.low_confidence, deps.settings.max_item_buttons)
    await _edit(bot, chat_id, message_id, text, markup)


async def _send_batch(msg: Message, deps: Deps, uid: int, batch_id: str, today: date) -> None:
    batch, rows = db.get_batch(deps.conn, uid, batch_id)
    text, markup = render_batch(batch, rows, today, deps.settings.low_confidence, deps.settings.max_item_buttons)
    await msg.answer(text, reply_markup=markup)


async def _learn(deps: Deps, bot, uid: int, tx, category: str) -> None:
    promoted = deps.kb.learn(uid, tx["description"], category, tx["category"], deps.settings.promotion_threshold)
    if promoted:
        for admin in deps.settings.admin_ids:
            try:
                await bot.send_message(admin, f"🧠 KB baru dipromosikan: \"{tx['description']}\" → {category}. "
                                              "Cek lewat /admin_review.")
            except Exception:
                log.warning("could not notify admin %s", admin)


# ------------------------------------------------------------------ recording flow
async def resolve(msg: Message, deps: Deps, uid: int, entries: list[Entry], today: date) -> None:
    """Ask about the first unclear amount; when everything is clear, record the batch."""
    for i, e in enumerate(entries):
        if e.state == "ambig":
            PENDING[uid] = {"kind": "ambig", "entries": entries, "i": i}
            nm = e.desc or "Item"
            await msg.answer(f"\"{nm} {e.raw}\" itu berapa?",
                             reply_markup=kb([[btn(rp(e.raw), "amb:1"), btn(rp(e.raw * 1000), "amb:1000")]]))
            return
        if e.state == "missing":
            PENDING[uid] = {"kind": "amount", "entries": entries, "i": i}
            await msg.answer(f"Nominalnya berapa untuk \"{e.desc}\"? 🙏")
            return
    PENDING.pop(uid, None)
    await finalize(msg, deps, uid, entries, today)


async def finalize(msg: Message, deps: Deps, uid: int, entries: list[Entry], today: date) -> None:
    cats = db.category_names(deps.conn, uid)
    results = await categorize_many(deps.kb, deps.llm, uid, [e.desc or "x" for e in entries], cats,
                                    deps.settings.low_confidence)
    batch_id = db.new_batch(deps.conn, uid, "text")
    for e, r in zip(entries, results):
        db.insert_tx(deps.conn, uid, batch_id, amount=e.amount, category=r.category,
                     description=display_desc(e.desc), tx_date=e.date,
                     type_="income" if r.category == "Income" else "expense",
                     confidence=r.confidence, matched_source=r.source, source="text")
    await _send_batch(msg, deps, uid, batch_id, today)


async def apply_category(bot, deps: Deps, uid: int, tx_id: int, category: str, chat_id: int, message_id: int,
                         today: date) -> str | None:
    tx = db.get_tx(deps.conn, uid, tx_id)
    if not tx:
        return None
    await _learn(deps, bot, uid, tx, category)
    db.set_tx_category(deps.conn, uid, tx_id, category)
    await _refresh_batch(bot, deps, uid, tx["batch_id"], chat_id, message_id, today)
    return f"Oke, {tx['description']} sekarang masuk {category}. Aku ingat untuk berikutnya 👍"


# ------------------------------------------------------------------ commands
def start_text(deps: Deps) -> str:
    text = START_TEXT
    if deps.llm.receipt_available:
        who = {"gemini": "Google Gemini", "anthropic": "Anthropic Claude"}[deps.settings.llm_receipt]
        text = text.replace("Hapus semua datamu", f"Foto struk yang kamu kirim diproses oleh {who}.\nHapus semua datamu", 1)
    return text


@router.message(CommandStart())
async def cmd_start(msg: Message, deps: Deps):
    _setup(deps, msg)
    await msg.answer(start_text(deps))


@router.message(Command("hariini"))
async def cmd_today(msg: Message, deps: Deps):
    today = _setup(deps, msg)
    rows = db.day_tx(deps.conn, _uid(msg), today)
    if not rows:
        return await msg.answer("Belum ada catatan hari ini.")
    total = sum(r["amount"] for r in rows if r["type"] == "expense")
    lines = ["📅 Hari ini"] + [
        f"{i}. {r['description']} {'+' if r['type'] == 'income' else ''}{rp(r['amount'])} · {r['category']}"
        for i, r in enumerate(rows, 1)
    ] + [f"Pengeluaran: {rp(total)}"]
    await msg.answer("\n".join(lines))


@router.message(Command("minggu", "laporan"))
async def cmd_week(msg: Message, deps: Deps):
    today = _setup(deps, msg)
    await msg.answer(build_report(deps.conn, _uid(msg), week_period(today)),
                     reply_markup=kb([[btn("📊 Lihat detail", "rd:w")]]))


@router.message(Command("bulan"))
async def cmd_month(msg: Message, deps: Deps):
    today = _setup(deps, msg)
    await msg.answer(build_report(deps.conn, _uid(msg), month_period(today)),
                     reply_markup=kb([[btn("📊 Lihat detail", "rd:b")]]))


@router.message(Command("hapus"))
async def cmd_delete(msg: Message, deps: Deps):
    _setup(deps, msg)
    rows = db.recent_tx(deps.conn, _uid(msg), 8)
    if not rows:
        return await msg.answer("Belum ada catatan.")
    text = "Pilih catatan yang mau dihapus:\n" + "\n".join(
        f"• {r['description']} {rp(r['amount'])} ({r['tx_date']})" for r in rows)
    await msg.answer(text, reply_markup=kb([[btn(f"🗑 {r['description'][:20]} {rp(r['amount'])}", f"del:{r['id']}")]
                                            for r in rows]))


@router.message(Command("kategori"))
async def cmd_category(msg: Message, deps: Deps):
    _setup(deps, msg)
    uid = _uid(msg)
    parts = (msg.text or "").split(maxsplit=2)
    if len(parts) >= 3 and parts[1].lower() == "tambah":
        name = db.add_category(deps.conn, uid, parts[2])
        return await msg.answer(f"Kategori \"{name}\" siap dipakai.")
    if len(parts) >= 3 and parts[1].lower() == "hapus":
        ok = db.remove_category(deps.conn, uid, parts[2])
        return await msg.answer("Kategori dihapus (catatan lama tetap aman)." if ok
                                else "Hanya kategori buatanmu yang bisa dihapus.")
    names = db.category_names(deps.conn, uid)
    await msg.answer("Kategori: " + ", ".join(names) + "\nTambah: /kategori tambah Nama\nHapus: /kategori hapus Nama")


@router.message(Command("kamus"))
async def cmd_dictionary(msg: Message, deps: Deps):
    _setup(deps, msg)
    entries = deps.kb.user_entries(_uid(msg))
    if not entries:
        return await msg.answer("Belum ada yang kuingat. Koreksi kategori dan aku akan belajar.")
    text = "🧠 Yang kuingat dari koreksimu:\n" + "\n".join(f"• {e['keyword']} → {e['category']}" for e in entries)
    await msg.answer(text, reply_markup=kb([[btn(f"🗑 {e['keyword'][:28]}", f"kd:{e['id']}")] for e in entries[:20]]))


@router.message(Command("hapusdata"))
async def cmd_wipe(msg: Message, deps: Deps):
    _setup(deps, msg)
    await msg.answer("Hapus SEMUA datamu (catatan, kamus, kategori)? Ini tidak bisa dibatalkan.",
                     reply_markup=kb([[btn("Ya, hapus semua", "wipe:yes"), btn("Batal", "wipe:no")]]))


@router.message(Command("budget"))
async def cmd_budget(msg: Message):
    await msg.answer("Fitur /budget belum tersedia di versi ini.")


# ---- admin
@router.message(Command("admin_kb"))
async def admin_kb(msg: Message, deps: Deps):
    if not _is_admin(deps, _uid(msg)):
        return
    body = (msg.text or "").split(maxsplit=1)
    if len(body) < 2 or "=" not in body[1]:
        return await msg.answer("Format: /admin_kb kata kunci = Kategori")
    kw, cat = (s.strip() for s in body[1].split("=", 1))
    valid = {c.lower(): c for c in deps.settings.default_categories}
    if cat.lower() not in valid:
        return await msg.answer("Kategori harus salah satu dari: " + ", ".join(deps.settings.default_categories))
    k = deps.kb.add_admin(kw, valid[cat.lower()])
    await msg.answer(f"OK: \"{k}\" → {valid[cat.lower()]} (global, source=admin)")


@router.message(Command("admin_reload"))
async def admin_reload(msg: Message, deps: Deps):
    if not _is_admin(deps, _uid(msg)):
        return
    n = deps.kb.load_seed(deps.settings.kb_seed_path)
    await msg.answer(f"Seed di-reload: {n} entri dibaca. KB global aktif: {deps.kb.reload()} entri.")


@router.message(Command("admin_export"))
async def admin_export(msg: Message, deps: Deps):
    if not _is_admin(deps, _uid(msg)):
        return
    path = deps.settings.data_dir / "kb_export.csv"
    n = deps.kb.export_csv(path)
    await msg.answer_document(BufferedInputFile(path.read_bytes(), filename="kb_export.csv"),
                              caption=f"{n} entri KB global (juga tersimpan di {path.name} folder data).")


@router.message(Command("admin_review"))
async def admin_review(msg: Message, deps: Deps):
    if not _is_admin(deps, _uid(msg)):
        return
    rows = deps.kb.pending_review()
    if not rows:
        return await msg.answer("Tidak ada entri promosi yang menunggu review.")
    text = "Entri promosi (butuh review):\n" + "\n".join(
        f"• {r['keyword']} → {r['category']} ({r['count']} user)" for r in rows)
    await msg.answer(text, reply_markup=kb([[btn(f"✅ {r['keyword'][:18]}", f"ar:ok:{r['id']}"),
                                             btn("❌ Tolak", f"ar:no:{r['id']}")] for r in rows]))


# ------------------------------------------------------------------ free text
@router.message(F.text & ~F.text.startswith("/"))
async def on_text(msg: Message, deps: Deps):
    today = _setup(deps, msg)
    uid = _uid(msg)
    text = msg.text.strip()
    p = PENDING.get(uid)

    if p and p["kind"] == "newcat":
        PENDING.pop(uid)
        name = db.add_category(deps.conn, uid, text)
        reply = await apply_category(msg.bot, deps, uid, p["tx_id"], name, p["chat_id"], p["message_id"], today)
        return await msg.answer(reply or "Catatan tidak ditemukan.")

    if p and p["kind"] == "amount":
        a = find_amount(text)
        PENDING.pop(uid)
        if a:
            e = p["entries"][p["i"]]
            if a.ambig:
                e.raw, e.state = a.value, "ambig"
            else:
                e.amount, e.state = a.value, "ok"
            return await resolve(msg, deps, uid, p["entries"], today)
    elif p:
        PENDING.pop(uid)  # a new message abandons any pending question

    entries = parse_message(text, today)
    if not entries:
        return
    if (len(entries) == 1 and entries[0].state == "missing"
            and deps.kb.lookup(uid, entries[0].desc or "x") is None):
        return await msg.answer("Aku belum nangkep. Ketik pengeluaranmu, mis. \"kopi 18k\".")
    await resolve(msg, deps, uid, entries, today)


@router.message(F.photo)
async def on_photo(msg: Message, deps: Deps):
    today = _setup(deps, msg)
    uid = _uid(msg)
    if not deps.llm.receipt_available:
        key = {"gemini": "GEMINI_API_KEY", "anthropic": "ANTHROPIC_API_KEY"}.get(deps.settings.llm_receipt)
        return await msg.answer(f"Fitur foto struk belum aktif: isi {key} di file .env." if key else
                                "Fitur foto struk belum aktif: atur llm.receipt di config.yaml.")
    await msg.bot.send_chat_action(msg.chat.id, "typing")
    buf = io.BytesIO()
    await msg.bot.download(msg.photo[-1], destination=buf)
    try:
        data = await deps.llm.parse_receipt(buf.getvalue(), "image/jpeg")
    except QuotaError:
        log.warning("receipt provider quota exhausted")
        return await msg.answer("Kuota gratis pembaca struk sedang habis. Coba lagi nanti, atau ketik manual: "
                                "\"indomie 17k, rinso 28.9k\".")
    except Exception:
        log.exception("receipt parsing failed")
        return await msg.answer("Gagal baca struknya. Coba foto yang lebih jelas dan lurus ya.")
    items = [i for i in data.get("items", []) if isinstance(i, dict) and isinstance(i.get("amount"), (int, float))
             and i["amount"] > 0 and str(i.get("description", "")).strip()]
    if not data.get("is_receipt", True) or not items:
        return await msg.answer("Aku nggak nemu item belanja di foto ini. Coba foto struk yang lebih jelas.")

    tx_date = today
    try:
        d = date.fromisoformat(str(data.get("date")))
        if d <= today:
            tx_date = d
    except (TypeError, ValueError):
        pass
    total = data.get("total")
    cats = db.category_names(deps.conn, uid)
    descs = [str(i["description"]).strip() for i in items]
    # the model only reads the receipt; categories come from the same KB + matching score as typed messages
    results = await categorize_many(deps.kb, deps.llm, uid, descs, cats, deps.settings.low_confidence)
    batch_id = db.new_batch(deps.conn, uid, "receipt", (data.get("merchant") or None),
                            int(total) if isinstance(total, (int, float)) else None)
    for it, desc, r in zip(items, descs, results):
        db.insert_tx(deps.conn, uid, batch_id, amount=int(round(it["amount"])), category=r.category,
                     description=display_desc(desc), tx_date=tx_date,
                     type_="income" if r.category == "Income" else "expense",
                     confidence=r.confidence, matched_source=r.source, source="receipt")
    await _send_batch(msg, deps, uid, batch_id, today)


@router.message(F.text.startswith("/"))
async def on_unknown_command(msg: Message):
    await msg.answer(HELP_TEXT)


# ------------------------------------------------------------------ callbacks
@router.callback_query(F.data.startswith("ed:"))
async def cb_edit(cb: CallbackQuery, deps: Deps):
    uid = _uid(cb)
    _setup(deps, cb)
    tx = db.get_tx(deps.conn, uid, int(cb.data[3:]))
    if not tx:
        return await cb.answer("Catatan tidak ditemukan.", show_alert=True)
    cats = db.list_categories(deps.conn, uid)
    await _edit(cb.bot, cb.message.chat.id, cb.message.message_id, picker_text(tx),
                picker_keyboard(tx["id"], tx["batch_id"], cats))
    await cb.answer()


@router.callback_query(F.data.startswith("c:"))
async def cb_pick(cb: CallbackQuery, deps: Deps):
    uid = _uid(cb)
    today = _setup(deps, cb)
    _, tx_id, cat_id = cb.data.split(":")
    category = db.category_by_id(deps.conn, uid, int(cat_id))
    if not category:
        return await cb.answer("Kategori tidak ditemukan.", show_alert=True)
    reply = await apply_category(cb.bot, deps, uid, int(tx_id), category, cb.message.chat.id,
                                 cb.message.message_id, today)
    await cb.answer()
    if reply:
        await cb.message.answer(reply)


@router.callback_query(F.data.startswith("nc:"))
async def cb_new_category(cb: CallbackQuery, deps: Deps):
    uid = _uid(cb)
    _setup(deps, cb)
    tx = db.get_tx(deps.conn, uid, int(cb.data[3:]))
    if not tx:
        return await cb.answer("Catatan tidak ditemukan.", show_alert=True)
    PENDING[uid] = {"kind": "newcat", "tx_id": tx["id"], "chat_id": cb.message.chat.id,
                    "message_id": cb.message.message_id}
    await cb.answer()
    await cb.message.answer("Ketik nama kategori barunya:")


@router.callback_query(F.data.startswith("bk:"))
async def cb_back(cb: CallbackQuery, deps: Deps):
    today = _setup(deps, cb)
    await _refresh_batch(cb.bot, deps, _uid(cb), cb.data[3:], cb.message.chat.id, cb.message.message_id, today)
    await cb.answer()


@router.callback_query(F.data.startswith("amb:"))
async def cb_ambiguous(cb: CallbackQuery, deps: Deps):
    uid = _uid(cb)
    today = _setup(deps, cb)
    p = PENDING.get(uid)
    if not p or p["kind"] != "ambig":
        return await cb.answer("Sesi kedaluwarsa. Ketik ulang pesannya ya.", show_alert=True)
    e = p["entries"][p["i"]]
    e.amount, e.state = e.raw * int(cb.data[4:]), "ok"
    await _edit(cb.bot, cb.message.chat.id, cb.message.message_id, f"{e.desc or 'Item'}: {rp(e.amount)} ✓")
    await cb.answer()
    await resolve(cb.message, deps, uid, p["entries"], today)


@router.callback_query(F.data.startswith("del:"))
async def cb_delete(cb: CallbackQuery, deps: Deps):
    uid = _uid(cb)
    _setup(deps, cb)
    ok = db.delete_tx(deps.conn, uid, int(cb.data[4:]))
    await cb.answer("Dihapus ✓" if ok else "Sudah tidak ada.")
    rows = db.recent_tx(deps.conn, uid, 8)
    if not rows:
        return await _edit(cb.bot, cb.message.chat.id, cb.message.message_id, "Tidak ada catatan lagi.")
    text = "Pilih catatan yang mau dihapus:\n" + "\n".join(
        f"• {r['description']} {rp(r['amount'])} ({r['tx_date']})" for r in rows)
    await _edit(cb.bot, cb.message.chat.id, cb.message.message_id, text,
                kb([[btn(f"🗑 {r['description'][:20]} {rp(r['amount'])}", f"del:{r['id']}")] for r in rows]))


@router.callback_query(F.data.startswith("kd:"))
async def cb_kb_delete(cb: CallbackQuery, deps: Deps):
    uid = _uid(cb)
    _setup(deps, cb)
    deps.kb.delete_user_entry(uid, int(cb.data[3:]))
    await cb.answer("Dihapus dari kamus ✓")
    entries = deps.kb.user_entries(uid)
    if not entries:
        return await _edit(cb.bot, cb.message.chat.id, cb.message.message_id, "Kamusmu sekarang kosong.")
    text = "🧠 Yang kuingat dari koreksimu:\n" + "\n".join(f"• {e['keyword']} → {e['category']}" for e in entries)
    await _edit(cb.bot, cb.message.chat.id, cb.message.message_id, text,
                kb([[btn(f"🗑 {e['keyword'][:28]}", f"kd:{e['id']}")] for e in entries[:20]]))


@router.callback_query(F.data.startswith("wipe:"))
async def cb_wipe(cb: CallbackQuery, deps: Deps):
    uid = _uid(cb)
    if cb.data == "wipe:yes":
        db.delete_all_user_data(deps.conn, uid)
        PENDING.pop(uid, None)
        await _edit(cb.bot, cb.message.chat.id, cb.message.message_id, "Semua datamu sudah dihapus.")
    else:
        await _edit(cb.bot, cb.message.chat.id, cb.message.message_id, "Oke, dibatalkan.")
    await cb.answer()


@router.callback_query(F.data.startswith("rd:"))
async def cb_report_detail(cb: CallbackQuery, deps: Deps):
    today = _setup(deps, cb)
    period = week_period(today) if cb.data == "rd:w" else month_period(today)
    await _edit(cb.bot, cb.message.chat.id, cb.message.message_id,
                build_report(deps.conn, _uid(cb), period, detail=True))
    await cb.answer()


@router.callback_query(F.data.startswith("ar:"))
async def cb_admin_review(cb: CallbackQuery, deps: Deps):
    if not _is_admin(deps, _uid(cb)):
        return await cb.answer("Khusus admin.", show_alert=True)
    _, action, entry_id = cb.data.split(":")
    (deps.kb.approve if action == "ok" else deps.kb.reject)(int(entry_id))
    await cb.answer("Disetujui ✓" if action == "ok" else "Ditolak ✓")
    rows = deps.kb.pending_review()
    if not rows:
        return await _edit(cb.bot, cb.message.chat.id, cb.message.message_id, "Semua entri sudah direview.")
    text = "Entri promosi (butuh review):\n" + "\n".join(
        f"• {r['keyword']} → {r['category']} ({r['count']} user)" for r in rows)
    await _edit(cb.bot, cb.message.chat.id, cb.message.message_id, text,
                kb([[btn(f"✅ {r['keyword'][:18]}", f"ar:ok:{r['id']}"), btn("❌ Tolak", f"ar:no:{r['id']}")]
                    for r in rows]))
