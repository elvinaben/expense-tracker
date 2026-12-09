"""Alur foto struk di Telegram: foto -> OCR -> draf (bisa edit kategori/nominal) -> OK -> prorate pajak -> catat."""
from __future__ import annotations

import asyncio
import logging
from datetime import date

from telegram import Update
from telegram.ext import ContextTypes

from . import bot as _bot          # impor melingkar disengaja: atribut baru dipakai saat fungsi dipanggil
from . import config, receipt_ocr, receipts as rcp, services as svc
from .amounts import extract_amount, parse_bare_amount
from .dates import find_date
from .db import Transaction, session_scope
from .formatting import rupiah, short_date
from .receipt_parser import group_rows, parse_receipt
from .render import render_summary

log = logging.getLogger(__name__)
MAX_FILE_BYTES = 15 * 1024 * 1024
EXPIRED = "Draf struk sudah kedaluwarsa. Kirim ulang fotonya."


# ---------------------------------------------------------------- tampilan

def render_draft(d: dict, today: date, prompt: str | None = None) -> str:
    head = "🧾 " + (f"{d['merchant']} · " if d["merchant"] else "") + short_date(date.fromisoformat(d["date"]))
    lines = [head]
    for i, it in enumerate(d["items"], 1):
        low = it["confidence"] < config.LOW_CONFIDENCE
        lines.append(f"{i}. {it['desc']}: {rupiah(it['amount'])} → {it['category']}{' ❓' if low else ''}")
    if not d["items"]:
        lines.append("(semua item sudah dihapus)")
    if d["adj"]:
        lines.append("—")
        for a in d["adj"]:                                         # persis seperti tercetak di struk
            sign = "-" if a["kind"] == "discount" else ""
            note = "" if a["apply"] else " (sudah termasuk, tidak dibagi)"
            lines.append(f"{a['label']}: {sign}{rupiah(a['amount'])}{note}")
    ok = rcp.total_matches(d)
    if ok is True:
        lines.append(f"Total struk: {rupiah(d['printed_total'])} ✓")
    elif ok is False:
        lines.append(f"⚠️ Total struk {rupiah(d['printed_total'])}, hitunganku {rupiah(rcp.calc_total(d))}. Cek nominalnya.")
    if prompt:
        lines += ["", prompt]
    elif any(a["apply"] for a in d["adj"]):
        lines.append("Pajak/diskon dibagi ke item setelah kamu tekan OK.")
    return "\n".join(lines)


def draft_keyboard(d: dict):
    B = _bot
    btns = [B._btn(f"✏️ #{i}", f"rc:i:{d['id']}:{i - 1}") for i in range(1, len(d["items"]) + 1)]
    rows = [btns[i:i + 4] for i in range(0, len(btns), 4)]
    if d["adj"]:
        rows.append([B._btn("🧾 Pajak/diskon", f"rc:t:{d['id']}")])
    if rcp.gap(d) > rcp.TOLERANCE:
        rows.append([B._btn(f"➕ Tambah selisih {rupiah(rcp.gap(d))} sebagai pajak", f"rc:g:{d['id']}")])
    rows.append([B._btn("✅ OK, simpan", f"rc:ok:{d['id']}"), B._btn("❌ Batal", f"rc:x:{d['id']}")])
    return B.Markup(rows)


def _item_menu(d: dict, idx: int, categories):
    B, did = _bot, d["id"]
    cur = d["items"][idx]["category"]
    rows, row = [], []
    for c in categories:
        row.append(B._btn(("✓ " if c.name == cur else "") + c.name, f"rc:c:{did}:{idx}:{c.id}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([B._btn("➕ Kategori baru", f"rc:n:{did}:{idx}")])
    rows.append([B._btn("💰 Ubah nominal", f"rc:a:{did}:{idx}"), B._btn("🗑 Hapus item", f"rc:d:{did}:{idx}")])
    rows.append([B._btn("↩️ Kembali", f"rc:b:{did}")])
    return B.Markup(rows)


def _tax_list(d: dict):
    B = _bot
    rows = [[B._btn(f"{a['label']} {rupiah(a['amount'])}", f"rc:ta:{d['id']}:{n}")] for n, a in enumerate(d["adj"])]
    rows.append([B._btn("↩️ Kembali", f"rc:b:{d['id']}")])
    return B.Markup(rows)


def _tax_menu(d: dict, n: int):
    B, did = _bot, d["id"]
    toggle = "Bagi ke item" if not d["adj"][n]["apply"] else "Sudah termasuk (jangan dibagi)"
    return B.Markup([
        [B._btn("💰 Ubah nominal", f"rc:te:{did}:{n}")],
        [B._btn(f"🔁 {toggle}", f"rc:tt:{did}:{n}")],
        [B._btn("🗑 Hapus baris", f"rc:td:{did}:{n}"), B._btn("↩️ Kembali", f"rc:t:{did}")],
    ])


# ---------------------------------------------------------------- tombol

def handle_callback(s, user, rest: str, user_data: dict, msg_ref: tuple[int, int]):
    B = _bot
    out = B.CbOutcome()
    parts = rest.split(":")
    act, did = parts[0], (parts[1] if len(parts) > 1 else "")
    d = rcp.drafts_of(user_data).get(did)
    if d is None:
        out.toast, out.clear_markup = EXPIRED, True
        return out
    today = svc.user_today(user)
    try:
        nums = [int(p) for p in parts[2:]]
    except ValueError:
        out.toast = "?"
        return out

    def show(prompt=None, markup=None):
        out.edit_text = render_draft(d, today, prompt)
        out.edit_markup = markup if markup is not None else draft_keyboard(d)

    def wait(kind, idx):
        user_data["rc_wait"] = {"kind": kind, "draft": did, "idx": idx, "chat_id": msg_ref[0], "message_id": msg_ref[1]}

    if act == "b":
        user_data.pop("rc_wait", None)
        show()
    elif act == "x":
        rcp.drafts_of(user_data).pop(did, None)
        user_data.pop("rc_wait", None)
        out.edit_text, out.edit_markup = "Struk dibatalkan.", None
    elif act == "ok":
        txs = rcp.finalize(s, user, d)
        if not txs:
            out.toast = "Tidak ada item untuk disimpan."
            return out
        extra, rounding = rcp.settle(d)
        net = rcp.net_adjustment(d)
        rcp.drafts_of(user_data).pop(did, None)
        text = render_summary(txs, today, user.lang)
        if net:
            text += f"\nPajak/diskon {rupiah(net)} dibagi proporsional ke tiap item."
            if rounding:
                text += f" Dibulatkan {'-' if rounding < 0 else '+'}{rupiah(abs(rounding))} agar pas dengan total struk."
        out.edit_text, out.edit_markup = text, B.summary_keyboard(txs)
    elif act == "i" and len(nums) == 1 and 0 <= nums[0] < len(d["items"]):
        it = d["items"][nums[0]]
        show(f"Ubah #{nums[0] + 1}: {it['desc']} ({rupiah(it['amount'])})",
             _item_menu(d, nums[0], svc.user_categories(s, user)))
    elif act == "c" and len(nums) == 2:
        name = rcp.set_item_category(s, user, d, nums[0], nums[1])
        if name is None:
            out.toast = "Item tidak ditemukan."
            return out
        show()
        it = d["items"][nums[0]]
        out.replies.append(B.Reply(f"Oke, {it['desc']} sekarang masuk {name}. Aku ingat untuk berikutnya 👍"))
    elif act == "a" and len(nums) == 1 and 0 <= nums[0] < len(d["items"]):
        wait("amount", nums[0])
        show("Ketik nominal barunya (mis. 25000 atau 25k), atau ketik batal.", B.Markup([[B._btn("↩️ Kembali", f"rc:b:{did}")]]))
    elif act == "n" and len(nums) == 1 and 0 <= nums[0] < len(d["items"]):
        wait("new_cat", nums[0])
        show("Ketik nama kategori barunya, atau ketik batal.", B.Markup([[B._btn("↩️ Kembali", f"rc:b:{did}")]]))
    elif act == "d" and len(nums) == 1 and rcp.delete_item(d, nums[0]):
        out.toast = "Item dihapus"
        show()
    elif act == "g":
        added = rcp.add_gap_as_tax(d)
        out.toast = f"Ditambahkan {rupiah(added)}" if added else "Tidak ada selisih."
        show()
    elif act == "t":
        show("Pilih baris pajak/diskon:", _tax_list(d))
    elif act == "ta" and len(nums) == 1 and 0 <= nums[0] < len(d["adj"]):
        a = d["adj"][nums[0]]
        state = "dibagi ke item" if a["apply"] else "sudah termasuk, tidak dibagi"
        show(f"{a['label']}: {rupiah(a['amount'])} ({state})", _tax_menu(d, nums[0]))
    elif act == "te" and len(nums) == 1 and 0 <= nums[0] < len(d["adj"]):
        wait("tax_amount", nums[0])
        show("Ketik nominal barunya, atau ketik batal.", B.Markup([[B._btn("↩️ Kembali", f"rc:t:{did}")]]))
    elif act == "tt" and len(nums) == 1 and rcp.toggle_adj(d, nums[0]):
        show("Pilih baris pajak/diskon:", _tax_list(d))
    elif act == "td" and len(nums) == 1 and rcp.delete_adj(d, nums[0]):
        out.toast = "Baris dihapus"
        show() if not d["adj"] else show("Pilih baris pajak/diskon:", _tax_list(d))
    else:
        out.toast = "Item tidak ditemukan."
    return out


# ---------------------------------------------------------------- teks (jawaban nominal / nama kategori)

def handle_text(s, user, text: str, user_data: dict):
    """None = bukan urusan struk; biarkan alur chat biasa memprosesnya."""
    w = user_data.get("rc_wait")
    if not w:
        return None
    B = _bot
    d = rcp.drafts_of(user_data).get(w["draft"])
    if d is None:
        user_data.pop("rc_wait", None)
        return None
    out, today = B.TextOutcome(), svc.user_today(user)

    def back(reply: str | None = None):
        user_data.pop("rc_wait", None)
        if reply:
            out.replies.append(B.Reply(reply))
        out.edit = B.EditRef(w["chat_id"], w["message_id"], render_draft(d, today), draft_keyboard(d))
        return out

    if text.strip().lower() in ("batal", "cancel"):
        return back("Oke, batal.")

    if w["kind"] in ("amount", "tax_amount"):
        amount = parse_bare_amount(text)
        if amount is None:
            if extract_amount(text).status == "ok":          # sepertinya pengeluaran baru -> proses biasa
                user_data.pop("rc_wait", None)
                return None
            out.replies.append(B.Reply("Ketik nominalnya saja, mis. 25000 atau 25k (atau ketik batal)."))
            return out
        ok = (rcp.set_item_amount if w["kind"] == "amount" else rcp.set_adj_amount)(d, w["idx"], amount)
        return back(None if ok else "Item tidak ditemukan.")

    if w["kind"] == "new_cat":
        if extract_amount(text).status == "ok":
            user_data.pop("rc_wait", None)
            return None
        cat = svc.add_custom_category(s, user, text)
        if cat is None:
            out.replies.append(B.Reply("Nama kategori 1–30 karakter dan bukan angka saja. Coba lagi, atau ketik batal."))
            return out
        name = rcp.set_item_category(s, user, d, w["idx"], cat.id)
        it = d["items"][w["idx"]] if name else None
        return back(f"Oke, {it['desc']} sekarang masuk {name}. Aku ingat untuk berikutnya 👍" if name else None)
    return back()


# ---------------------------------------------------------------- foto

async def on_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    f = msg.photo[-1] if msg.photo else msg.document
    if f is None:
        return
    if getattr(f, "file_size", 0) and f.file_size > MAX_FILE_BYTES:
        await msg.reply_text("Filenya terlalu besar (maks 15 MB).")
        return
    with session_scope() as s:
        user = svc.get_or_create_user(s, update.effective_user.id)
        dup = s.query(Transaction.id).filter_by(user_id=user.id, tg_message_id=msg.message_id).first() is not None
        today = svc.user_today(user)
    if dup or any(x.get("msg_id") == msg.message_id for x in rcp.drafts_of(context.user_data).values()):
        return                                             # update yang terkirim dua kali
    notice = await msg.reply_text("Lagi baca struknya, tunggu sebentar ⏳")
    try:
        tg_file = await context.bot.get_file(f.file_id)
        data = bytes(await tg_file.download_as_bytearray())
        boxes = await asyncio.to_thread(receipt_ocr.read_boxes, data)      # blocking -> thread
    except receipt_ocr.OCRUnavailable as e:
        await notice.edit_text(str(e))
        return
    except Exception:
        log.exception("OCR gagal")
        await notice.edit_text("Aku gagal membaca gambarnya. Coba foto ulang, atau ketik manual: kfc 25k")
        return

    parsed = parse_receipt(group_rows(boxes), today)
    if not parsed.items:
        await notice.edit_text(
            "Aku belum bisa membaca item di struk ini. Coba foto lebih terang dan lurus. "
            "Untuk struk panjang, kirim sebagai File (bukan Foto) supaya tidak diperkecil Telegram. "
            "Atau ketik manual: kfc 25k")
        return
    caption = find_date(msg.caption or "", today)
    with session_scope() as s:
        user = svc.get_or_create_user(s, update.effective_user.id)
        draft = rcp.create_draft(s, user, parsed, caption[0] if caption else None, today, msg.message_id)
    rcp.store_draft(context.user_data, draft)
    await notice.edit_text(render_draft(draft, today), reply_markup=draft_keyboard(draft))
