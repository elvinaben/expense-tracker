"""Draf struk (disimpan di memori user, bukan di DB), edit, prorate pajak, dan simpan final."""
from __future__ import annotations

import secrets
from datetime import date

from sqlalchemy.orm import Session

from . import config, services as svc
from .db import Category, KBCorrection, KBEntry, Transaction, User, utcnow
from .kb import CatResult, categorize
from .kbstore import kb_store
from .normalize import make_key
from .receipt_parser import TOLERANCE, ParsedReceipt

MAX_DRAFTS = 3          # draf yang disimpan per user (yang lama dibuang)
MAX_ITEMS = 40


# ------------------------------------------------------------------ draf

def drafts_of(user_data: dict) -> dict:
    return user_data.setdefault("receipts", {})


def store_draft(user_data: dict, draft: dict) -> None:
    drafts = drafts_of(user_data)
    drafts[draft["id"]] = draft
    while len(drafts) > MAX_DRAFTS:
        drafts.pop(next(iter(drafts)))


def create_draft(session: Session, user: User, parsed: ParsedReceipt, caption_date: date | None = None,
                 today: date | None = None, msg_id: int | None = None) -> dict:
    """Kategorisasi tiap item dengan KB yang sama seperti chat teks. Pajak ditulis apa adanya."""
    today = today or svc.user_today(user)
    idx = svc.build_user_index(session, user.id)
    merchant_cat = categorize(make_key(parsed.merchant), idx, kb_store.index) if parsed.merchant else None
    items = []
    for it in parsed.items[:MAX_ITEMS]:
        key = make_key(it.desc)
        cat = categorize(key, idx, kb_store.index)
        if cat.confidence == 0 and merchant_cat is not None and merchant_cat.confidence > 0:
            cat = CatResult(merchant_cat.category, 0.6, "merchant", None, None, "merchant")   # konteks: nama tempat -> tetap ditandai ❓
        items.append({"desc": it.desc, "key": key, "amount": it.amount, "category": cat.category,
                      "confidence": cat.confidence, "source": cat.source, "edited": False})
    return {
        "id": secrets.token_hex(3), "msg_id": msg_id, "merchant": parsed.merchant,
        "date": (caption_date or parsed.date or today).isoformat(),
        "printed_total": parsed.printed_total, "items": items,
        "adj": [{"label": a.label, "amount": a.amount, "kind": a.kind, "apply": a.apply} for a in parsed.adjustments],
    }


# ------------------------------------------------------------------ hitung

def items_sum(d: dict) -> int:
    return sum(i["amount"] for i in d["items"])


def net_adjustment(d: dict) -> int:
    """Pajak/biaya yang dibagi ke item (+) dikurangi diskon (-). Hanya baris yang apply=True."""
    return sum(a["amount"] if a["kind"] == "tax" else -a["amount"] for a in d["adj"] if a["apply"])


def settle(d: dict) -> tuple[int, int]:
    """-> (pajak/diskon yang benar-benar dibagi, selisih pembulatan).
    Kalau hitungan kita beda tipis dari total struk (pembulatan kasir), bagian pajak disesuaikan supaya
    jumlah akhir PAS dengan yang dibayar."""
    extra = net_adjustment(d)
    if d["printed_total"] is not None and any(a["apply"] for a in d["adj"]) \
            and abs(items_sum(d) + extra - d["printed_total"]) <= TOLERANCE:
        return d["printed_total"] - items_sum(d), d["printed_total"] - items_sum(d) - extra
    return extra, 0


def calc_total(d: dict) -> int:
    return items_sum(d) + net_adjustment(d)


def total_matches(d: dict) -> bool | None:
    """None kalau struk tidak punya total tercetak."""
    if d["printed_total"] is None:
        return None
    return abs(calc_total(d) - d["printed_total"]) <= TOLERANCE


def gap(d: dict) -> int:
    """Total struk dikurangi hitungan kita. Positif besar = kemungkinan baris pajak/biaya tidak terbaca OCR."""
    return 0 if d["printed_total"] is None else d["printed_total"] - calc_total(d)


def add_gap_as_tax(d: dict) -> int:
    """Tambahkan selisih sebagai baris pajak/biaya. -> nominalnya, 0 kalau tidak ada selisih berarti."""
    g = gap(d)
    if g <= TOLERANCE:
        return 0
    d["adj"].append({"label": "Pajak/biaya (selisih dari total struk)", "amount": g, "kind": "tax", "apply": True})
    return g


def prorate(amounts: list[int], extra: int) -> list[int]:
    """Bagi `extra` proporsional terhadap `amounts`; jumlahnya PAS (sisa pembulatan ke bagian terbesar)."""
    total = sum(amounts)
    if not amounts or total <= 0 or extra == 0:
        return [0] * len(amounts)
    base = [extra * a // total for a in amounts]
    frac = [extra * a % total for a in amounts]
    rem = extra - sum(base)
    for i in sorted(range(len(amounts)), key=lambda i: frac[i], reverse=True)[:rem]:
        base[i] += 1
    return base


# ------------------------------------------------------------------ edit

def _learn(session: Session, user: User, key: str, old: str, cat: Category) -> bool:
    """Koreksi eksplisit -> langsung masuk kamus user (sama seperti koreksi di chat teks)."""
    if not key:
        return False
    entry = session.query(KBEntry).filter_by(source="user", user_id=user.id, keyword=key).first()
    if entry:
        entry.category, entry.count, entry.last_updated = cat.name, entry.count + 1, utcnow()
    else:
        session.add(KBEntry(keyword=key, category=cat.name, source="user", user_id=user.id))
    if old != cat.name:
        session.add(KBCorrection(user_id=user.id, keyword=key, old_category=old, new_category=cat.name))
    session.flush()
    if cat.user_id is None:
        svc.maybe_promote(session, key, cat.name)
    return True


def set_item_category(session: Session, user: User, d: dict, idx: int, cat_id: int) -> str | None:
    """-> nama kategori baru, atau None kalau tidak valid."""
    cat = session.get(Category, cat_id)
    if not (0 <= idx < len(d["items"])) or cat is None or cat.user_id not in (None, user.id):
        return None
    it = d["items"][idx]
    _learn(session, user, it["key"], it["category"], cat)
    it.update(category=cat.name, confidence=1.0, source="user_kb", edited=True)
    return cat.name


def set_item_amount(d: dict, idx: int, amount: int) -> bool:
    if not (0 <= idx < len(d["items"])) or amount <= 0:
        return False
    d["items"][idx]["amount"] = amount
    return True


def delete_item(d: dict, idx: int) -> bool:
    if not (0 <= idx < len(d["items"])):
        return False
    d["items"].pop(idx)
    return True


def set_adj_amount(d: dict, n: int, amount: int) -> bool:
    if not (0 <= n < len(d["adj"])) or amount <= 0:
        return False
    d["adj"][n]["amount"] = amount
    return True


def toggle_adj(d: dict, n: int) -> bool:
    if not (0 <= n < len(d["adj"])):
        return False
    d["adj"][n]["apply"] = not d["adj"][n]["apply"]
    return True


def delete_adj(d: dict, n: int) -> bool:
    if not (0 <= n < len(d["adj"])):
        return False
    d["adj"].pop(n)
    return True


# ------------------------------------------------------------------ simpan final

def finalize(session: Session, user: User, d: dict) -> list[Transaction]:
    """Setelah user OK: pajak/diskon dibagi proporsional ke tiap item, lalu dicatat sebagai transaksi biasa."""
    if not d["items"]:
        return []
    shares = prorate([i["amount"] for i in d["items"]], settle(d)[0])
    batch, when = secrets.token_hex(4), date.fromisoformat(d["date"])
    txs = []
    for it, share in zip(d["items"], shares):
        tx = Transaction(
            user_id=user.id, batch=batch, tg_message_id=d.get("msg_id"), amount=it["amount"] + share,
            currency="IDR", category=it["category"], description=it["desc"][:200], key=it["key"][:200],
            tx_date=when, type="income" if it["category"] == config.INCOME else "expense",
            confidence=1.0 if it["edited"] else it["confidence"],
            matched_source="user_kb" if it["edited"] else it["source"],
        )
        session.add(tx)
        txs.append(tx)
    session.flush()
    return txs
