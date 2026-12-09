"""SQLite schema and small data-access helpers."""
from __future__ import annotations

import sqlite3
import uuid
from datetime import date, datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id    INTEGER PRIMARY KEY,
    name       TEXT,
    timezone   TEXT NOT NULL DEFAULT 'Asia/Jakarta',
    created_at TEXT NOT NULL
);

-- user_id = 0 -> default category, otherwise a custom category of that user
CREATE TABLE IF NOT EXISTS categories (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL DEFAULT 0,
    name    TEXT NOT NULL,
    UNIQUE (user_id, name)
);

CREATE TABLE IF NOT EXISTS batches (
    batch_id      TEXT PRIMARY KEY,
    user_id       INTEGER NOT NULL,
    source        TEXT NOT NULL DEFAULT 'text',   -- text | receipt
    merchant      TEXT,
    receipt_total INTEGER,
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS transactions (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id        INTEGER NOT NULL,
    batch_id       TEXT NOT NULL,
    amount         INTEGER NOT NULL,
    currency       TEXT NOT NULL DEFAULT 'IDR',
    category       TEXT NOT NULL,
    description    TEXT NOT NULL,
    tx_date        TEXT NOT NULL,                 -- YYYY-MM-DD
    type           TEXT NOT NULL DEFAULT 'expense',
    confidence     REAL NOT NULL DEFAULT 1,
    matched_source TEXT,                          -- user_kb | global_kb | ai_inference
    source         TEXT NOT NULL DEFAULT 'text',
    deleted        INTEGER NOT NULL DEFAULT 0,
    created_at     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tx_user_date ON transactions (user_id, tx_date);
CREATE INDEX IF NOT EXISTS idx_tx_batch ON transactions (batch_id);

-- user_id = 0 -> global KB. source: seed | admin | promoted | user
CREATE TABLE IF NOT EXISTS kb_entries (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    keyword      TEXT NOT NULL,
    category     TEXT NOT NULL,
    kind         TEXT NOT NULL DEFAULT '',
    source       TEXT NOT NULL,
    user_id      INTEGER NOT NULL DEFAULT 0,
    count        INTEGER NOT NULL DEFAULT 1,
    needs_review INTEGER NOT NULL DEFAULT 0,
    last_updated TEXT NOT NULL,
    UNIQUE (keyword, user_id)
);

CREATE TABLE IF NOT EXISTS kb_corrections (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id       INTEGER NOT NULL,
    keyword       TEXT NOT NULL,
    from_category TEXT,
    to_category   TEXT NOT NULL,
    created_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_corr_kw ON kb_corrections (keyword, to_category);

-- dipakai nanti saat scheduler laporan mingguan ditambahkan
CREATE TABLE IF NOT EXISTS report_settings (
    user_id INTEGER PRIMARY KEY,
    enabled INTEGER NOT NULL DEFAULT 1,
    weekday INTEGER NOT NULL DEFAULT 0,
    hour    INTEGER NOT NULL DEFAULT 8
);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(path: str | Path) -> sqlite3.Connection:
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def seed_default_categories(conn: sqlite3.Connection, names: list[str]) -> None:
    for n in names:
        conn.execute("INSERT OR IGNORE INTO categories (user_id, name) VALUES (0, ?)", (n,))
    conn.commit()


# ---------------------------------------------------------------- users
def ensure_user(conn, user_id: int, name: str | None, tz: str) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO users (user_id, name, timezone, created_at) VALUES (?,?,?,?)",
        (user_id, name, tz, now_iso()),
    )
    conn.commit()


def get_timezone(conn, user_id: int, default: str) -> str:
    row = conn.execute("SELECT timezone FROM users WHERE user_id=?", (user_id,)).fetchone()
    return row["timezone"] if row else default


# ---------------------------------------------------------------- categories
def list_categories(conn, user_id: int) -> list[sqlite3.Row]:
    """Default + custom categories; 'Other' always last."""
    rows = conn.execute(
        "SELECT id, name, user_id FROM categories WHERE user_id IN (0, ?) ORDER BY user_id, id", (user_id,)
    ).fetchall()
    rest = [r for r in rows if r["name"] != "Other"]
    other = [r for r in rows if r["name"] == "Other"]
    return rest + other


def category_names(conn, user_id: int) -> list[str]:
    return [r["name"] for r in list_categories(conn, user_id)]


def add_category(conn, user_id: int, name: str) -> str:
    """Add a custom category (case-insensitive unique). Returns the canonical name."""
    name = name.strip()[:30]
    for r in list_categories(conn, user_id):
        if r["name"].lower() == name.lower():
            return r["name"]
    conn.execute("INSERT INTO categories (user_id, name) VALUES (?,?)", (user_id, name))
    conn.commit()
    return name


def remove_category(conn, user_id: int, name: str) -> bool:
    cur = conn.execute("DELETE FROM categories WHERE user_id=? AND lower(name)=lower(?)", (user_id, name.strip()))
    conn.commit()
    return cur.rowcount > 0


def category_by_id(conn, user_id: int, cat_id: int) -> str | None:
    row = conn.execute(
        "SELECT name FROM categories WHERE id=? AND user_id IN (0, ?)", (cat_id, user_id)
    ).fetchone()
    return row["name"] if row else None


# ---------------------------------------------------------------- transactions
def new_batch(conn, user_id: int, source: str = "text", merchant: str | None = None,
              receipt_total: int | None = None) -> str:
    bid = uuid.uuid4().hex[:8]
    conn.execute(
        "INSERT INTO batches (batch_id, user_id, source, merchant, receipt_total, created_at) VALUES (?,?,?,?,?,?)",
        (bid, user_id, source, merchant, receipt_total, now_iso()),
    )
    conn.commit()
    return bid


def insert_tx(conn, user_id: int, batch_id: str, *, amount: int, category: str, description: str,
              tx_date: date, type_: str, confidence: float, matched_source: str, source: str) -> int:
    cur = conn.execute(
        """INSERT INTO transactions
           (user_id, batch_id, amount, category, description, tx_date, type, confidence, matched_source, source, created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (user_id, batch_id, amount, category, description, tx_date.isoformat(), type_, confidence,
         matched_source, source, now_iso()),
    )
    conn.commit()
    return cur.lastrowid


def get_batch(conn, user_id: int, batch_id: str):
    batch = conn.execute("SELECT * FROM batches WHERE batch_id=? AND user_id=?", (batch_id, user_id)).fetchone()
    if not batch:
        return None, []
    rows = conn.execute(
        "SELECT * FROM transactions WHERE batch_id=? AND user_id=? AND deleted=0 ORDER BY id", (batch_id, user_id)
    ).fetchall()
    return batch, rows


def get_tx(conn, user_id: int, tx_id: int):
    return conn.execute(
        "SELECT * FROM transactions WHERE id=? AND user_id=? AND deleted=0", (tx_id, user_id)
    ).fetchone()


def set_tx_category(conn, user_id: int, tx_id: int, category: str) -> None:
    type_ = "income" if category == "Income" else "expense"
    conn.execute(
        "UPDATE transactions SET category=?, type=?, confidence=1, matched_source='user_kb' WHERE id=? AND user_id=?",
        (category, type_, tx_id, user_id),
    )
    conn.commit()


def delete_tx(conn, user_id: int, tx_id: int) -> bool:
    cur = conn.execute("UPDATE transactions SET deleted=1 WHERE id=? AND user_id=?", (tx_id, user_id))
    conn.commit()
    return cur.rowcount > 0


def recent_tx(conn, user_id: int, limit: int = 8):
    return conn.execute(
        "SELECT * FROM transactions WHERE user_id=? AND deleted=0 ORDER BY id DESC LIMIT ?", (user_id, limit)
    ).fetchall()


def day_tx(conn, user_id: int, day: date):
    return conn.execute(
        "SELECT * FROM transactions WHERE user_id=? AND tx_date=? AND deleted=0 ORDER BY id",
        (user_id, day.isoformat()),
    ).fetchall()


def delete_all_user_data(conn, user_id: int) -> None:
    for sql in (
        "DELETE FROM transactions WHERE user_id=?",
        "DELETE FROM batches WHERE user_id=?",
        "DELETE FROM kb_entries WHERE user_id=?",
        "DELETE FROM kb_corrections WHERE user_id=?",
        "DELETE FROM categories WHERE user_id=?",
        "DELETE FROM report_settings WHERE user_id=?",
        "DELETE FROM users WHERE user_id=?",
    ):
        conn.execute(sql, (user_id,))
    conn.commit()
