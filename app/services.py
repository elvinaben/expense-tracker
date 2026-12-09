"""Logika bisnis (tanpa dependensi Telegram) supaya mudah dites."""
from __future__ import annotations

import re
import secrets
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import distinct, func
from sqlalchemy.orm import Session

from . import config
from .db import Category, KBCorrection, KBEntry, ReportSetting, Transaction, User, utcnow
from .kb import Entry, KBIndex, categorize
from .kbstore import kb_store
from .normalize import make_key, prettify_acronyms, title_span
from .parser import ParsedItem, parse_message

# ------------------------------------------------------------------ users

_EN_CUES = {"yesterday", "today", "lunch", "dinner", "breakfast", "coffee", "bought", "paid",
            "groceries", "taxi", "movie", "rent", "salary", "ago", "last"}
_ID_CUES = {"kemarin", "tadi", "beli", "bayar", "makan", "aku", "hari", "lalu", "ribu", "juta", "barusan"}


def detect_lang(text: str, current: str = "id") -> str:
    words = set(re.findall(r"[a-z]+", text.lower()))
    if words & _EN_CUES and not words & _ID_CUES:
        return "en"
    if words & _ID_CUES:
        return "id"
    return current


def get_or_create_user(session: Session, telegram_id: int) -> User:
    user = session.query(User).filter_by(telegram_id=telegram_id).first()
    if user is None:
        user = User(telegram_id=telegram_id)
        session.add(user)
        session.flush()
        session.add(ReportSetting(user_id=user.id))
        session.flush()
    return user


def user_today(user: User, now: datetime | None = None) -> date:
    return (now or datetime.now(ZoneInfo(user.tz))).date()


def build_user_index(session: Session, user_id: int) -> KBIndex:
    rows = session.query(KBEntry).filter_by(source="user", user_id=user_id).all()
    return KBIndex(Entry(r.keyword, r.category, None, "user_kb") for r in rows)


# ------------------------------------------------------------------ categories

def user_categories(session: Session, user: User) -> list[Category]:
    cats = session.query(Category).filter((Category.user_id.is_(None)) | (Category.user_id == user.id)).all()
    order = {n: i for i, n in enumerate(config.DEFAULT_CATEGORIES)}
    return sorted(cats, key=lambda c: (c.user_id is not None, order.get(c.name, 999), c.name.lower()))


def add_custom_category(session: Session, user: User, name: str) -> Category | None:
    """Buat kategori custom (atau pakai yang sudah ada, tanpa peduli huruf besar/kecil). None kalau tidak valid."""
    name = re.sub(r"\s+", " ", name).strip()
    if not (1 <= len(name) <= 30) or name.isdigit():
        return None
    for c in user_categories(session, user):
        if c.name.lower() == name.lower():
            return c
    custom = session.query(Category).filter_by(user_id=user.id).count()
    if custom >= config.MAX_CUSTOM_CATEGORIES:
        return None
    cat = Category(user_id=user.id, name=name)
    session.add(cat)
    session.flush()
    return cat


def delete_custom_category(session: Session, user: User, name: str) -> bool:
    cat = session.query(Category).filter(Category.user_id == user.id, func.lower(Category.name) == name.lower()).first()
    if not cat:
        return False
    session.query(Transaction).filter_by(user_id=user.id, category=cat.name).update({"category": config.OTHER})
    session.query(KBEntry).filter_by(user_id=user.id, source="user", category=cat.name).delete()
    session.delete(cat)
    return True


# ------------------------------------------------------------------ logging transaksi

@dataclass
class ProcessResult:
    txs: list[Transaction] = field(default_factory=list)
    clarify: list[ParsedItem] = field(default_factory=list)   # item yang nominalnya belum jelas
    unknown: bool = False
    duplicate: bool = False
    batch: str | None = None


def _display_description(desc: str, cat) -> str:
    if cat.source == "fallback":        # item tidak dikenal: tampilkan persis seperti diketik user
        return desc
    desc = prettify_acronyms(desc)
    if cat.source == "global_kb" and cat.kind == "brand" and cat.keyword:
        desc = title_span(desc, cat.keyword)
    return desc


def create_transaction(session: Session, user: User, item_desc: str, key: str, amount: int,
                       tx_date: date, batch: str, tg_message_id: int | None = None,
                       user_idx: KBIndex | None = None) -> Transaction:
    cat = categorize(key, user_idx, kb_store.index)
    tx = Transaction(
        user_id=user.id, batch=batch, tg_message_id=tg_message_id, amount=amount, currency="IDR",
        category=cat.category, description=_display_description(item_desc, cat)[:200], key=key[:200],
        tx_date=tx_date, type="income" if cat.category == config.INCOME else "expense",
        confidence=cat.confidence, matched_source=cat.source,
    )
    session.add(tx)
    session.flush()
    return tx


def process_message(session: Session, user: User, text: str, tg_message_id: int | None = None,
                    now: datetime | None = None) -> ProcessResult:
    res = ProcessResult()
    if tg_message_id is not None and session.query(Transaction.id).filter_by(
            user_id=user.id, tg_message_id=tg_message_id).first():
        res.duplicate = True        # Telegram kadang mengirim ulang update
        return res

    items = parse_message(text[:2000], user_today(user, now))[: config.MAX_ITEMS_PER_MESSAGE]
    user_idx = build_user_index(session, user.id)
    batch = secrets.token_hex(4)
    res.batch = batch
    for it in items:
        if it.status == "ok":
            res.txs.append(create_transaction(session, user, it.description, it.key, it.amount,
                                              it.tx_date, batch, tg_message_id, user_idx))
            continue
        # Nominal tidak ada / tidak jelas. Hanya tanya kalau ini memang terlihat seperti pengeluaran.
        recognized = categorize(it.key, user_idx, kb_store.index).confidence > 0
        if it.status == "ambiguous" and (it.reason in ("bad_format", "multiple") or recognized):
            res.clarify.append(it)
        elif it.status == "no_amount" and recognized:
            res.clarify.append(it)
    res.unknown = not res.txs and not res.clarify
    return res


# ------------------------------------------------------------------ baca / ubah / hapus

def get_tx(session: Session, user: User, tx_id: int) -> Transaction | None:
    return session.query(Transaction).filter_by(id=tx_id, user_id=user.id).first()


def batch_txs(session: Session, user: User, batch: str) -> list[Transaction]:
    return session.query(Transaction).filter_by(user_id=user.id, batch=batch).order_by(Transaction.id).all()


def recent_txs(session: Session, user: User, n: int = 5) -> list[Transaction]:
    return session.query(Transaction).filter_by(user_id=user.id).order_by(Transaction.id.desc()).limit(n).all()


def delete_transaction(session: Session, user: User, tx_id: int) -> Transaction | None:
    tx = get_tx(session, user, tx_id)
    if tx:
        session.delete(tx)
        session.flush()
    return tx


@dataclass
class ChangeResult:
    tx: Transaction
    old_category: str
    learned: bool


def change_category(session: Session, user: User, tx_id: int, category_id: int) -> ChangeResult | None:
    tx = get_tx(session, user, tx_id)
    cat = session.get(Category, category_id)
    if tx is None or cat is None or cat.user_id not in (None, user.id):
        return None
    old = tx.category
    tx.category = cat.name
    tx.type = "income" if cat.name == config.INCOME else "expense"
    tx.confidence, tx.matched_source, tx.confirmed = 1.0, "user_kb", True

    learned = False
    if tx.key:
        entry = session.query(KBEntry).filter_by(source="user", user_id=user.id, keyword=tx.key).first()
        if entry:
            entry.category, entry.count, entry.last_updated = cat.name, entry.count + 1, utcnow()
        else:
            session.add(KBEntry(keyword=tx.key, category=cat.name, source="user", user_id=user.id))
        if old != cat.name:
            session.add(KBCorrection(user_id=user.id, keyword=tx.key, old_category=old, new_category=cat.name))
        session.flush()
        learned = True
        if cat.user_id is None:             # kategori custom tidak pernah dipromosikan
            maybe_promote(session, tx.key, cat.name)
    return ChangeResult(tx, old, learned)


def maybe_promote(session: Session, keyword: str, category: str) -> str | None:
    """Naik ke KB global hanya kalau >= 3 user BERBEDA membuat koreksi yang sama. Selalu ditandai untuk direview."""
    n_users = (session.query(func.count(distinct(KBEntry.user_id)))
               .filter(KBEntry.source == "user", KBEntry.keyword == keyword, KBEntry.category == category).scalar())
    if n_users < config.PROMOTION_THRESHOLD:
        return None
    glob = session.query(KBEntry).filter(KBEntry.user_id.is_(None), KBEntry.keyword == keyword).all()
    if any(g.category == category and g.active for g in glob):
        return None                          # sudah ada di KB global dengan kategori yang sama
    if any(g.source == "promoted" for g in glob):
        return None                          # sudah pernah diajukan
    conflicts_seed = any(g.source == "seed" for g in glob)
    session.add(KBEntry(keyword=keyword, category=category, source="promoted", user_id=None,
                        count=n_users, active=not conflicts_seed, needs_review=True))
    session.flush()
    kb_store.reload(session)
    return "pending" if conflicts_seed else "active"


def pending_promotions(session: Session) -> list[KBEntry]:
    return session.query(KBEntry).filter_by(source="promoted", needs_review=True).order_by(KBEntry.id).all()


def review_promotion(session: Session, keyword: str, approve: bool) -> bool:
    row = session.query(KBEntry).filter_by(source="promoted", keyword=keyword, needs_review=True).first()
    if not row:
        return False
    if approve:
        row.active, row.needs_review = True, False
    else:
        session.delete(row)
    session.flush()
    kb_store.reload(session)
    return True


# ------------------------------------------------------------------ kamus & hapus data

def list_user_kb(session: Session, user: User, limit: int = 30) -> list[KBEntry]:
    return (session.query(KBEntry).filter_by(source="user", user_id=user.id)
            .order_by(KBEntry.last_updated.desc()).limit(limit).all())


def delete_user_kb(session: Session, user: User, word: str) -> bool:
    key = make_key(word)
    n = session.query(KBEntry).filter_by(source="user", user_id=user.id, keyword=key).delete()
    return n > 0


def wipe_user(session: Session, user: User) -> None:
    uid = user.id
    session.query(Transaction).filter_by(user_id=uid).delete()
    session.query(KBEntry).filter_by(user_id=uid).delete()
    session.query(KBCorrection).filter_by(user_id=uid).delete()
    session.query(Category).filter_by(user_id=uid).delete()
    session.query(ReportSetting).filter_by(user_id=uid).delete()
    session.delete(user)
    session.flush()


# ------------------------------------------------------------------ ringkasan

@dataclass
class Summary:
    start: date
    end: date
    expense_total: int = 0
    income_total: int = 0
    by_category: list[tuple[str, int]] = field(default_factory=list)
    count: int = 0
    biggest: Transaction | None = None
    days_logged: int = 0
    weekend_total: int = 0
    txs: list[Transaction] = field(default_factory=list)


def summarize(session: Session, user: User, start: date, end: date) -> Summary:
    txs = (session.query(Transaction)
           .filter(Transaction.user_id == user.id, Transaction.tx_date >= start, Transaction.tx_date <= end)
           .order_by(Transaction.tx_date, Transaction.id).all())
    s = Summary(start, end, txs=txs, count=len(txs))
    cats: dict[str, int] = defaultdict(int)
    days = set()
    for t in txs:
        days.add(t.tx_date)
        if t.type == "income":
            s.income_total += t.amount
            continue
        s.expense_total += t.amount
        cats[t.category] += t.amount
        if t.tx_date.weekday() >= 5:
            s.weekend_total += t.amount
        if s.biggest is None or t.amount > s.biggest.amount:
            s.biggest = t
    s.by_category = sorted(cats.items(), key=lambda kv: -kv[1])
    s.days_logged = len(days)
    return s


def week_bounds(d: date) -> tuple[date, date]:
    start = d - timedelta(days=d.weekday())
    return start, start + timedelta(days=6)


def month_bounds(d: date) -> tuple[date, date]:
    start = d.replace(day=1)
    nxt = (start + timedelta(days=32)).replace(day=1)
    return start, nxt - timedelta(days=1)


# ------------------------------------------------------------------ pengaturan laporan

WEEKDAY_NAMES = {"senin": 0, "selasa": 1, "rabu": 2, "kamis": 3, "jumat": 4, "sabtu": 5, "minggu": 6}
TZ_ALIASES = {"wib": "Asia/Jakarta", "wita": "Asia/Makassar", "wit": "Asia/Jayapura"}


def get_report_setting(session: Session, user: User) -> ReportSetting:
    rs = session.get(ReportSetting, user.id)
    if rs is None:
        rs = ReportSetting(user_id=user.id)
        session.add(rs)
        session.flush()
    return rs


def parse_report_args(args: list[str]) -> dict | None:
    """['jumat','07:30'] -> {'weekday':4,'hour':7,'minute':30}; ['off'] -> {'enabled':False}. None kalau tidak valid."""
    out: dict = {}
    for a in (x.lower() for x in args):
        if a in ("off", "mati", "matikan"):
            out["enabled"] = False
        elif a in ("on", "nyala", "hidupkan"):
            out["enabled"] = True
        elif a in WEEKDAY_NAMES:
            out["weekday"] = WEEKDAY_NAMES[a]
            out.setdefault("enabled", True)
        elif m := re.fullmatch(r"(\d{1,2})[:.](\d{2})", a):
            h, mi = int(m[1]), int(m[2])
            if h > 23 or mi > 59:
                return None
            out.update(hour=h, minute=mi, enabled=True)
        else:
            return None
    return out or None
