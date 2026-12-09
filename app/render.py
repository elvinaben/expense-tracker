"""Teks balasan (tanpa dependensi Telegram). Ringkas, emoji minimal, angka gaya Indonesia."""
from __future__ import annotations

from datetime import date

from .config import LOW_CONFIDENCE
from .db import Transaction
from .formatting import date_label, pct, range_label, rupiah, short_date
from .services import Summary, month_bounds, week_bounds

TEXTS = {
    "id": {
        "logged": "✅ Dicatat:",
        "logged_on": "✅ Dicatat ({when}):",
        "low_hint": "❓ = belum yakin, cek kategorinya.",
        "changed": "Oke, {desc} sekarang masuk {cat}. Aku ingat untuk berikutnya 👍",
        "changed_plain": "Oke, {desc} sekarang masuk {cat}.",
        "ask_amount": "Berapa nominal untuk \"{desc}\"?",
        "unknown": "Aku belum nemu nominalnya. Coba tulis seperti: kfc 25k, rinso 50rb",
        "pick": "Pilih kategori untuk {desc}:",
        "ask_new_cat": "Ketik nama kategori barunya (atau ketik batal):",
        "bad_cat": "Nama kategori 1–30 karakter dan bukan angka saja. Coba lagi, atau ketik batal.",
        "cancelled": "Oke, batal.",
        "gone": "Transaksi itu sudah tidak ada.",
    },
    "en": {
        "logged": "✅ Logged:",
        "logged_on": "✅ Logged ({when}):",
        "low_hint": "❓ = not sure, please check the category.",
        "changed": "Got it, {desc} is now {cat}. I'll remember that 👍",
        "changed_plain": "Got it, {desc} is now {cat}.",
        "ask_amount": "How much was \"{desc}\"?",
        "unknown": "I couldn't find an amount. Try: kfc 25k, rinso 50k",
        "pick": "Pick a category for {desc}:",
        "ask_new_cat": "Type the new category name (or type cancel):",
        "bad_cat": "Category name must be 1–30 characters, not just digits. Try again, or type cancel.",
        "cancelled": "Okay, cancelled.",
        "gone": "That transaction no longer exists.",
    },
}


def tr(lang: str, key: str, **kw) -> str:
    return TEXTS.get(lang, TEXTS["id"])[key].format(**kw)


def amount_text(t: Transaction) -> str:
    return rupiah(t.amount) if t.type == "expense" else "+" + rupiah(t.amount)


def is_low(t: Transaction) -> bool:
    return t.confidence < LOW_CONFIDENCE


def render_summary(txs: list[Transaction], today: date, lang: str = "id", prompt: str | None = None) -> str:
    dates = {t.tx_date for t in txs}
    only = next(iter(dates)) if len(dates) == 1 else None
    if only is not None and only != today:
        header = tr(lang, "logged_on", when=date_label(only, today, lang))
    else:
        header = tr(lang, "logged")
    per_item_date = len(dates) > 1
    lines = [header]
    for i, t in enumerate(txs, 1):
        when = date_label(t.tx_date, today, lang) if per_item_date else None
        lines.append(f"{i}. {t.description}: {amount_text(t)} → {t.category}"
                     f"{' ❓' if is_low(t) else ''}{f' ({when})' if when else ''}")
    if prompt:
        lines += ["", prompt]
    elif any(is_low(t) for t in txs):
        lines.append(tr(lang, "low_hint"))
    return "\n".join(lines)


def period_title(start: date, end: date, today: date) -> str:
    if start == end:
        return f"Hari ini ({short_date(start)})" if start == today else short_date(start, start.year != today.year)
    if (start, end) == week_bounds(today):
        return "Minggu ini"
    if (start, end) == month_bounds(today):
        return "Bulan ini"
    return range_label(start, end)


def render_period(title: str, sm: Summary) -> str:
    """Ringkasan SIMPLE: total per kategori."""
    if not sm.count:
        return f"{title}: belum ada catatan."
    lines = [f"{title}: {rupiah(sm.expense_total)}"]
    for cat, amt in sm.by_category:
        lines.append(f"• {cat}: {rupiah(amt)} ({pct(amt, sm.expense_total)}%)")
    if sm.income_total:
        lines.append(f"Pemasukan: {rupiah(sm.income_total)}")
    return "\n".join(lines)


def _split_long(block: str, limit: int) -> list[str]:
    if len(block) <= limit:
        return [block]
    parts, cur = [], ""
    for ln in block.split("\n"):
        if cur and len(cur) + 1 + len(ln) > limit:
            parts.append(cur)
            cur = ln
        else:
            cur = f"{cur}\n{ln}" if cur else ln
    return parts + ([cur] if cur else [])


def _chunk(blocks: list[str], limit: int) -> list[str]:
    out, cur = [], ""
    for block in blocks:
        for piece in _split_long(block, limit):
            if cur and len(cur) + 2 + len(piece) > limit:
                out.append(cur)
                cur = piece
            else:
                cur = f"{cur}\n\n{piece}" if cur else piece
    return out + ([cur] if cur else [])


def render_complete(title: str, sm: Summary, limit: int = 3800) -> list[str]:
    """Ringkasan LENGKAP: per kategori, lalu item-itemnya. Mengembalikan beberapa pesan kalau melewati batas Telegram."""
    if not sm.count:
        return [f"{title}: belum ada catatan."]
    multi_day = sm.start != sm.end

    def line(t) -> str:
        return f"• {t.description}: {rupiah(t.amount)}" + (f" ({short_date(t.tx_date)})" if multi_day else "")

    blocks = [f"{title}: {rupiah(sm.expense_total)}"]
    for cat, amt in sm.by_category:
        items = [t for t in sm.txs if t.type == "expense" and t.category == cat]
        blocks.append("\n".join([f"{cat}: {rupiah(amt)}"] + [line(t) for t in items]))
    income = [t for t in sm.txs if t.type == "income"]
    if income:
        blocks.append("\n".join([f"Pemasukan: {rupiah(sm.income_total)}"] + [line(t) for t in income]))
    return _chunk(blocks, limit)


START_TEXT = (
    "Halo! Aku bot pencatat pengeluaran. Kirim aja kayak chat biasa:\n"
    "• kfc 25k, rinso 50rb\n"
    "• kemarin bensin 30k\n"
    "Aku catat, kategorikan, dan kirim laporan mingguan tiap Senin 08:00.\n\n"
    "Privasi: aku menyimpan catatan pengeluaran dan koreksi kategorimu. Koreksi dipakai untuk "
    "meningkatkan kategorisasi (dianonimkan kalau dipromosikan ke kamus umum). "
    "Hapus semua datamu kapan saja dengan /hapusdata.\n"
    "Aku memberi insight pencatatan, bukan saran keuangan atau investasi.\n\n"
    "Daftar perintah: /help"
)

HELP_TEXT = (
    "Cara pakai: kirim pengeluaran seperti chat biasa, mis. \"kfc 25k, rinso 50.2k\" "
    "atau \"kemarin bensin 30rb\".\n\n"
    "/hariini  /minggu  /bulan: ringkasan per kategori (tambah kata \"lengkap\" untuk rincian per item, mis. /minggu lengkap)\n"
    "/ubah  /hapus: ubah kategori atau hapus transaksi terakhir\n"
    "/kategori: lihat, tambah, atau hapus kategori (mis. /kategori tambah Hobi)\n"
    "/kamus: apa yang sudah kupelajari (/kamus hapus kopi)\n"
    "/laporan: atur laporan mingguan (mis. /laporan jumat 07:30, /laporan off, /laporan sekarang)\n"
    "/zona WIB|WITA|WIT: zona waktu\n"
    "/hapusdata: hapus semua datamu"
)
