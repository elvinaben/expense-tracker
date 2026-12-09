"""Lapisan Telegram. Semua logika DB ada di fungsi sinkron (handle_*/cmd_*) yang mengembalikan balasan,
lalu dikirim SETELAH transaksi DB selesai (supaya SQLite tidak terkunci saat menunggu jaringan)."""
from __future__ import annotations

import logging
import secrets
from dataclasses import dataclass, field
from datetime import date, datetime, timezone

from telegram import BotCommand, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import BadRequest, Forbidden, TelegramError
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler, ContextTypes,
                          MessageHandler, filters)

from . import bot_receipt as rc, config, reports, services as svc
from .amounts import extract_amount, parse_bare_amount
from .db import ReportSetting, session_scope
from .formatting import DAYS_ID, rupiah
from .kbstore import bootstrap
from .render import (HELP_TEXT, START_TEXT, amount_text, period_title, render_complete, render_period,
                     render_summary, tr)

log = logging.getLogger(__name__)
Markup = InlineKeyboardMarkup


@dataclass
class Reply:
    text: str
    markup: Markup | None = None


@dataclass
class EditRef:
    chat_id: int
    message_id: int
    text: str
    markup: Markup | None = None


@dataclass
class TextOutcome:
    replies: list[Reply] = field(default_factory=list)
    edit: EditRef | None = None


@dataclass
class CbOutcome:
    toast: str | None = None
    edit_text: str | None = None
    edit_markup: Markup | None = None
    clear_markup: bool = False
    replies: list[Reply] = field(default_factory=list)


def _btn(label: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(label, callback_data=data)   # callback_data maks 64 byte


# ---------------------------------------------------------------- keyboards

def summary_keyboard(txs, batch: str | None = None) -> Markup:
    """Hanya tombol Ubah per item (tidak ada konfirmasi: diam = benar)."""
    buttons = [_btn(f"✏️ Ubah #{i}", f"ed:{t.id}") for i, t in enumerate(txs, 1)]
    return Markup([buttons[i:i + 3] for i in range(0, len(buttons), 3)])


def category_keyboard(tx, cats, batch: str) -> Markup:
    rows, row = [], []
    for c in cats:
        label = ("✓ " if c.name == tx.category else "") + c.name
        row.append(_btn(label, f"sc:{tx.id}:{c.id}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([_btn("➕ Kategori baru", f"nc:{tx.id}")])
    rows.append([_btn("🗑 Hapus", f"dl:{tx.id}"), _btn("↩️ Batal", f"bk:{batch}")])
    return Markup(rows)


def _summary_view(s, user, batch: str, prompt: str | None = None):
    txs = svc.batch_txs(s, user, batch)
    return txs, render_summary(txs, svc.user_today(user), user.lang, prompt)


# ---------------------------------------------------------------- teks biasa

def handle_text(s, user, text: str, message_id: int | None, user_data: dict) -> TextOutcome:
    out = TextOutcome()
    user.lang = svc.detect_lang(text, user.lang)
    lang = user.lang

    rc_out = rc.handle_text(s, user, text, user_data)      # menunggu nominal/kategori untuk draf struk?
    if rc_out is not None:
        return rc_out

    # 1) sedang menunggu nama kategori baru
    pend = user_data.get("new_cat")
    if pend:
        if extract_amount(text).status == "ok":      # sepertinya pengeluaran baru, bukan nama kategori
            user_data.pop("new_cat", None)
        else:
            return _finish_new_category(s, user, text, pend, user_data)

    # 2) sedang menunggu jawaban nominal
    queue = user_data.get("clarify")
    if queue:
        amount = parse_bare_amount(text)
        if amount is not None:
            item = queue.pop(0)
            batch = secrets.token_hex(4)
            tx = svc.create_transaction(s, user, item["desc"], item["key"], amount,
                                        date.fromisoformat(item["date"]), batch, message_id,
                                        svc.build_user_index(s, user.id))
            out.replies.append(Reply(render_summary([tx], svc.user_today(user), lang), summary_keyboard([tx], batch)))
            if queue:
                out.replies.append(Reply(tr(lang, "ask_amount", desc=queue[0]["desc"])))
            else:
                user_data.pop("clarify", None)
            return out
        user_data.pop("clarify", None)               # bukan jawaban nominal -> proses sebagai pesan baru

    res = svc.process_message(s, user, text, message_id)
    if res.duplicate:
        return out
    if res.txs:
        out.replies.append(Reply(render_summary(res.txs, svc.user_today(user), lang),
                                 summary_keyboard(res.txs, res.batch)))
    if res.clarify:
        user_data["clarify"] = [{"desc": i.description, "key": i.key, "date": i.tx_date.isoformat()} for i in res.clarify]
        out.replies.append(Reply(tr(lang, "ask_amount", desc=res.clarify[0].description)))
    elif res.unknown:
        out.replies.append(Reply(tr(lang, "unknown")))
    return out


def _finish_new_category(s, user, text: str, pend: dict, user_data: dict) -> TextOutcome:
    lang, out = user.lang, TextOutcome()
    batch = pend["batch"]
    if text.strip().lower() in ("batal", "cancel"):
        user_data.pop("new_cat", None)
        txs, body = _summary_view(s, user, batch)
        out.replies.append(Reply(tr(lang, "cancelled")))
        out.edit = EditRef(pend["chat_id"], pend["message_id"], body, summary_keyboard(txs, batch))
        return out
    cat = svc.add_custom_category(s, user, text)
    if cat is None:
        out.replies.append(Reply(tr(lang, "bad_cat")))
        return out
    user_data.pop("new_cat", None)
    res = svc.change_category(s, user, pend["tx_id"], cat.id)
    txs, body = _summary_view(s, user, batch)
    if res:
        out.replies.append(Reply(tr(lang, "changed" if res.learned else "changed_plain", desc=res.tx.description, cat=cat.name)))
    out.edit = EditRef(pend["chat_id"], pend["message_id"], body, summary_keyboard(txs, batch) if txs else None)
    return out


# ---------------------------------------------------------------- tombol (callback)

def handle_callback(s, user, data: str, user_data: dict, msg_ref: tuple[int, int]) -> CbOutcome:
    lang, out = user.lang, CbOutcome()
    kind, _, rest = data.partition(":")
    if kind == "rc":                                       # tombol draf struk
        return rc.handle_callback(s, user, rest, user_data, msg_ref)

    if kind in ("ed", "dl", "nc", "sc", "dy") and not rest.split(":")[0].isdigit():
        out.toast = tr(lang, "gone")
        return out

    if kind == "ed":
        tx = svc.get_tx(s, user, int(rest))
        if not tx:
            out.toast, out.clear_markup = tr(lang, "gone"), True
            return out
        _, body = _summary_view(s, user, tx.batch, tr(lang, "pick", desc=tx.description))
        out.edit_text = body
        out.edit_markup = category_keyboard(tx, svc.user_categories(s, user), tx.batch)
        return out

    if kind == "sc":
        tx_id, cat_id = (int(x) for x in rest.split(":"))
        res = svc.change_category(s, user, tx_id, cat_id)
        if not res:
            out.toast, out.clear_markup = tr(lang, "gone"), True
            return out
        txs, body = _summary_view(s, user, res.tx.batch)
        out.edit_text, out.edit_markup = body, summary_keyboard(txs, res.tx.batch)
        out.replies.append(Reply(tr(lang, "changed" if res.learned else "changed_plain",
                                    desc=res.tx.description, cat=res.tx.category)))
        return out

    if kind == "nc":
        tx = svc.get_tx(s, user, int(rest))
        if not tx:
            out.toast, out.clear_markup = tr(lang, "gone"), True
            return out
        user_data["new_cat"] = {"tx_id": tx.id, "batch": tx.batch, "chat_id": msg_ref[0], "message_id": msg_ref[1]}
        _, body = _summary_view(s, user, tx.batch, tr(lang, "ask_new_cat"))
        out.edit_text, out.edit_markup = body, Markup([[_btn("↩️ Batal", f"bk:{tx.batch}")]])
        return out

    if kind == "bk":
        user_data.pop("new_cat", None)
        txs, body = _summary_view(s, user, rest)
        if not txs:
            out.toast, out.clear_markup = tr(lang, "gone"), True
            return out
        out.edit_text, out.edit_markup = body, summary_keyboard(txs, rest)
        return out

    if kind == "dl":
        tx = svc.get_tx(s, user, int(rest))
        if not tx:
            out.toast, out.clear_markup = tr(lang, "gone"), True
            return out
        out.edit_text = f"Hapus {tx.description} {amount_text(tx)}?"
        out.edit_markup = Markup([[_btn("Ya, hapus", f"dy:{tx.id}"), _btn("Batal", f"bk:{tx.batch}")]])
        return out

    if kind == "dy":
        tx = svc.delete_transaction(s, user, int(rest))
        if not tx:
            out.toast, out.clear_markup = tr(lang, "gone"), True
            return out
        out.toast = "Dihapus"
        txs, body = _summary_view(s, user, tx.batch)
        if txs:
            out.edit_text, out.edit_markup = body, summary_keyboard(txs, tx.batch)
        else:
            out.edit_text, out.edit_markup = f"🗑 Dihapus: {tx.description} {amount_text(tx)}", None
        return out

    if kind == "fl":                      # tombol "Lihat lengkap"
        try:
            a, b = (date.fromisoformat(x) for x in rest.split(":"))
        except ValueError:
            out.toast = tr(lang, "gone")
            return out
        sm = svc.summarize(s, user, a, b)
        out.replies = [Reply(t) for t in render_complete(period_title(a, b, svc.user_today(user)), sm)]
        return out

    if kind == "wipe":
        if rest == "yes":
            svc.wipe_user(s, user)
            out.edit_text, out.edit_markup = "Semua datamu sudah dihapus. Kirim /start kalau mau mulai lagi.", None
        else:
            out.edit_text, out.edit_markup = "Oke, datamu tidak jadi dihapus.", None
        return out

    out.toast = "?"
    return out


def _plus6(d: date) -> date:
    from datetime import timedelta
    return d + timedelta(days=6)


# ---------------------------------------------------------------- perintah

def cmd_start(s, user, args):
    return [Reply(START_TEXT)]


def cmd_help(s, user, args):
    return [Reply(HELP_TEXT)]


def _complete_markup(start: date, end: date) -> Markup:
    return Markup([[_btn("📋 Lihat lengkap", f"fl:{start.isoformat()}:{end.isoformat()}")]])


def _period_reply(s, user, start: date, end: date, args) -> list[Reply]:
    """Simple (total per kategori) secara default; 'lengkap' atau tombol = per kategori + item."""
    sm = svc.summarize(s, user, start, end)
    title = period_title(start, end, svc.user_today(user))
    if args and args[0].lower() in ("lengkap", "detail", "full"):
        return [Reply(t) for t in render_complete(title, sm)]
    return [Reply(render_period(title, sm), _complete_markup(start, end) if sm.count else None)]


def cmd_hariini(s, user, args):
    today = svc.user_today(user)
    return _period_reply(s, user, today, today, args)


def cmd_minggu(s, user, args):
    return _period_reply(s, user, *svc.week_bounds(svc.user_today(user)), args)


def cmd_bulan(s, user, args):
    return _period_reply(s, user, *svc.month_bounds(svc.user_today(user)), args)


def _recent_list(s, user, action: str, title: str):
    txs = svc.recent_txs(s, user, 5)
    if not txs:
        return [Reply("Belum ada transaksi.")]
    rows = [[_btn(f"{t.description} {amount_text(t)} ({t.tx_date.day}/{t.tx_date.month})", f"{action}:{t.id}")] for t in txs]
    return [Reply(title, Markup(rows))]


def cmd_ubah(s, user, args):
    return _recent_list(s, user, "ed", "Pilih transaksi yang mau diubah kategorinya:")


def cmd_hapus(s, user, args):
    return _recent_list(s, user, "dl", "Pilih transaksi yang mau dihapus:")


def cmd_kategori(s, user, args):
    if args and args[0].lower() == "tambah" and len(args) > 1:
        cat = svc.add_custom_category(s, user, " ".join(args[1:]))
        return [Reply(f"Kategori \"{cat.name}\" siap dipakai." if cat else "Nama kategori 1–30 karakter (maks 20 kategori custom).")]
    if args and args[0].lower() == "hapus" and len(args) > 1:
        ok = svc.delete_custom_category(s, user, " ".join(args[1:]))
        return [Reply("Kategori dihapus. Transaksinya dipindah ke Other." if ok else "Kategori custom itu tidak ditemukan.")]
    cats = svc.user_categories(s, user)
    default = [c.name for c in cats if c.user_id is None]
    custom = [c.name for c in cats if c.user_id is not None]
    text = "Kategori: " + ", ".join(default)
    text += ("\nKategorimu: " + ", ".join(custom)) if custom else "\nTambah: /kategori tambah Hobi"
    return [Reply(text)]


def cmd_kamus(s, user, args):
    if args and args[0].lower() == "hapus" and len(args) > 1:
        ok = svc.delete_user_kb(s, user, " ".join(args[1:]))
        return [Reply("Sudah kulupakan." if ok else "Kata itu tidak ada di kamusmu.")]
    rows = svc.list_user_kb(s, user)
    if not rows:
        return [Reply("Kamusmu masih kosong. Aku belajar dari koreksi kategorimu (tombol Ubah).")]
    lines = ["Yang sudah kupelajari dari kamu:"] + [f"• {r.keyword} → {r.category}" for r in rows]
    lines.append("Lupakan satu: /kamus hapus <kata>")
    return [Reply("\n".join(lines))]


def cmd_hapusdata(s, user, args):
    return [Reply("Hapus SEMUA data kamu (transaksi, kamus, kategori, pengaturan)? Ini tidak bisa dibatalkan.",
                  Markup([[_btn("Ya, hapus semua", "wipe:yes"), _btn("Batal", "wipe:no")]]))]


def cmd_zona(s, user, args):
    tz = svc.TZ_ALIASES.get(args[0].lower()) if args else None
    if not tz:
        return [Reply("Pakai: /zona WIB, /zona WITA, atau /zona WIT.")]
    user.tz = tz
    return [Reply(f"Zona waktu diatur ke {args[0].upper()}.")]


def cmd_laporan(s, user, args):
    rs = svc.get_report_setting(s, user)
    if args and args[0].lower() == "sekarang":
        start, end = reports.last_full_week(svc.user_today(user))
        text, has_data = reports.build_weekly(s, user, start, end)
        return [Reply(text, _detail_markup(start) if has_data else None)]
    if args:
        parsed = svc.parse_report_args(args)
        if not parsed:
            return [Reply("Contoh: /laporan jumat 07:30, /laporan off, /laporan on, /laporan sekarang")]
        for k, v in parsed.items():
            setattr(rs, k, v)
    status = (f"Laporan mingguan: aktif, tiap {DAYS_ID[rs.weekday]} {rs.hour:02d}:{rs.minute:02d} ({user.tz})"
              if rs.enabled else "Laporan mingguan: mati. Nyalakan dengan /laporan on")
    return [Reply(status + ("\nUbah: /laporan jumat 07:30 · Matikan: /laporan off" if rs.enabled else ""))]


def cmd_budget(s, user, args):
    return [Reply("Fitur budget belum tersedia. Fokus kami dulu: pencatatan dan laporan mingguan.")]


def _is_admin(user) -> bool:
    return bool(config.ADMIN_TELEGRAM_ID) and user.telegram_id == config.ADMIN_TELEGRAM_ID


def cmd_kbreview(s, user, args):
    if not _is_admin(user):
        return []
    rows = svc.pending_promotions(s)
    if not rows:
        return [Reply("Tidak ada promosi KB yang menunggu review.")]
    lines = ["Menunggu review:"] + [
        f"• {r.keyword} → {r.category} ({r.count} user, {'aktif' if r.active else 'belum aktif, bentrok dengan seed'})" for r in rows]
    lines.append("/kbapprove <kata> atau /kbreject <kata>")
    return [Reply("\n".join(lines))]


def _kb_decide(approve: bool):
    def fn(s, user, args):
        if not _is_admin(user) or not args:
            return []
        ok = svc.review_promotion(s, " ".join(args).lower(), approve)
        return [Reply(("Disetujui." if approve else "Ditolak.") if ok else "Tidak ditemukan.")]
    return fn


def _detail_markup(start: date) -> Markup:
    return _complete_markup(start, _plus6(start))


# ---------------------------------------------------------------- glue async

async def _send(bot, chat_id: int, replies: list[Reply]) -> None:
    for r in replies:
        await bot.send_message(chat_id=chat_id, text=r.text, reply_markup=r.markup)


async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    if not msg or not msg.text:
        return
    with session_scope() as s:
        user = svc.get_or_create_user(s, update.effective_user.id)
        out = handle_text(s, user, msg.text.strip(), msg.message_id, context.user_data)
    await _send(context.bot, msg.chat_id, out.replies)
    if out.edit:
        await _safe_edit(context.bot, out.edit.chat_id, out.edit.message_id, out.edit.text, out.edit.markup)


async def _safe_edit(bot, chat_id: int, message_id: int, text: str, markup: Markup | None) -> None:
    try:
        await bot.edit_message_text(chat_id=chat_id, message_id=message_id, text=text, reply_markup=markup)
    except BadRequest as e:
        if "not modified" not in str(e).lower():
            log.warning("edit gagal: %s", e)


async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q or not q.message:
        return
    with session_scope() as s:
        user = svc.get_or_create_user(s, q.from_user.id)
        out = handle_callback(s, user, q.data or "", context.user_data, (q.message.chat_id, q.message.message_id))
    await q.answer(out.toast)
    try:
        if out.edit_text is not None:
            await q.edit_message_text(out.edit_text, reply_markup=out.edit_markup)
        elif out.clear_markup:
            await q.edit_message_reply_markup(reply_markup=None)
    except BadRequest as e:
        if "not modified" not in str(e).lower():
            log.warning("edit gagal: %s", e)
    await _send(context.bot, q.message.chat_id, out.replies)


def _command(fn):
    async def handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        with session_scope() as s:
            user = svc.get_or_create_user(s, update.effective_user.id)
            replies = fn(s, user, context.args or [])
        await _send(context.bot, update.effective_chat.id, replies)
    return handler


async def on_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(
        "Fitur foto struk belum tersedia. Sementara, ketik aja: kfc 25k, rinso 50rb")


async def report_tick(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Jalan tiap 5 menit: kirim laporan yang jatuh tempo. Aman dijalankan berulang (idempoten per hari)."""
    with session_scope() as s:
        due = reports.collect_due_reports(s, datetime.now(timezone.utc))
    for d in due:
        try:
            await context.bot.send_message(
                d.telegram_id, d.text, reply_markup=_detail_markup(d.week_start) if d.has_data else None)
        except Forbidden:                       # user memblokir bot -> matikan laporannya
            with session_scope() as s:
                rs = s.get(ReportSetting, d.user_id)
                if rs:
                    rs.enabled = False
            continue
        except TelegramError as e:
            log.warning("kirim laporan gagal (coba lagi 5 menit): %s", e)
            continue
        with session_scope() as s:
            reports.mark_report_sent(s, d.user_id, d.local_day)


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    log.exception("Error saat memproses update", exc_info=context.error)


async def _post_init(app: Application) -> None:
    await app.bot.set_my_commands([
        BotCommand("hariini", "Ringkasan hari ini"), BotCommand("minggu", "Ringkasan minggu ini"),
        BotCommand("bulan", "Ringkasan bulan ini"), BotCommand("ubah", "Ubah kategori"),
        BotCommand("hapus", "Hapus transaksi"), BotCommand("kategori", "Kelola kategori"),
        BotCommand("kamus", "Yang sudah kupelajari"), BotCommand("laporan", "Atur laporan mingguan"),
        BotCommand("help", "Bantuan"), BotCommand("hapusdata", "Hapus semua data"),
    ])


def build_application(token: str) -> Application:
    app = Application.builder().token(token).post_init(_post_init).build()
    private = filters.ChatType.PRIVATE
    commands = {
        "start": cmd_start, "help": cmd_help, "hariini": cmd_hariini, "minggu": cmd_minggu,
        "bulan": cmd_bulan, "ubah": cmd_ubah, "hapus": cmd_hapus, "kategori": cmd_kategori,
        "kamus": cmd_kamus, "hapusdata": cmd_hapusdata, "laporan": cmd_laporan, "zona": cmd_zona,
        "budget": cmd_budget, "kbreview": cmd_kbreview,
        "kbapprove": _kb_decide(True), "kbreject": _kb_decide(False),
    }
    for name, fn in commands.items():
        app.add_handler(CommandHandler(name, _command(fn), filters=private))
    app.add_handler(CallbackQueryHandler(on_callback))
    app.add_handler(MessageHandler((filters.PHOTO | filters.Document.IMAGE) & private, rc.on_photo))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND & private & filters.UpdateType.MESSAGE, on_text))
    app.add_error_handler(on_error)
    if app.job_queue is None:
        raise RuntimeError("JobQueue tidak aktif. Install: pip install \"python-telegram-bot[job-queue]\"")
    app.job_queue.run_repeating(report_tick, interval=300, first=20)
    return app
