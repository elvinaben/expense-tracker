"""Message text and inline keyboards. Replies stay short; numbers use Indonesian format (Rp35.000)."""
from __future__ import annotations

from datetime import date

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from .parser import date_label

BRAND = {"kfc": "KFC", "mcd": "McD", "xxi": "XXI", "cgv": "CGV", "rinso": "Rinso", "royco": "Royco",
         "masako": "Masako", "sasa": "Sasa", "netflix": "Netflix", "gofood": "GoFood", "grabfood": "GrabFood"}


def rp(n: int) -> str:
    return "Rp" + f"{int(n):,}".replace(",", ".")


def display_desc(desc: str) -> str:
    return BRAND.get(desc.strip().lower(), desc.strip()) or "Tanpa nama"


def btn(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=data)


def kb(rows: list[list[InlineKeyboardButton]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=rows)


def render_batch(batch, rows, today: date, low_conf: float, max_buttons: int):
    """Return (text, keyboard). Only edit buttons: items not edited are considered correct."""
    labels = [date_label(date.fromisoformat(r["tx_date"]), today) or "" for r in rows]
    mixed = len(set(labels)) > 1
    if batch["source"] == "receipt":
        d = labels[0] if labels and not mixed else ""
        merchant = f" {batch['merchant']}" if batch["merchant"] else ""
        head = f"🧾 Struk{merchant} ({d or 'hari ini'}):"
    elif not mixed and labels and labels[0]:
        head = f"✅ Dicatat ({labels[0]}):"
    else:
        head = "✅ Dicatat:"
    lines = [head]
    for i, r in enumerate(rows, 1):
        sign = "+" if r["type"] == "income" else ""
        warn = " ❓" if r["confidence"] < low_conf else ""
        when = f" · {labels[i - 1]}" if mixed and labels[i - 1] else ""
        lines.append(f"{i}. {r['description']}: {sign}{rp(r['amount'])} → {r['category']}{warn}{when}")
    if batch["source"] == "receipt":
        s = sum(r["amount"] for r in rows)
        t = batch["receipt_total"]
        if t is None:
            lines.append(f"Total {rp(s)}")
        elif s == t:
            lines.append(f"Total {rp(s)} · cocok dengan struk ✓")
        else:
            lines.append(f"Total item {rp(s)} ≠ struk {rp(t)} ⚠️")
    keyboard = kb([[btn(f"✏️ Ubah #{i} · {r['description'][:24]}", f"ed:{r['id']}")]
                   for i, r in enumerate(rows[:max_buttons], 1)])
    return "\n".join(lines), keyboard


def picker_text(tx) -> str:
    return f"Ubah: {tx['description']} ({rp(tx['amount'])})\nPilih kategori baru:"


def picker_keyboard(tx_id: int, batch_id: str, categories) -> InlineKeyboardMarkup:
    rows, cur = [], []
    for c in categories:
        cur.append(btn(c["name"], f"c:{tx_id}:{c['id']}"))
        if len(cur) == 2:
            rows.append(cur)
            cur = []
    if cur:
        rows.append(cur)
    rows.append([btn("➕ Kategori baru", f"nc:{tx_id}"), btn("↩️ Batal", f"bk:{batch_id}")])
    return kb(rows)
