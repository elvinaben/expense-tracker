"""Konfigurasi aplikasi. Nilai rahasia dibaca dari file .env (jangan di-commit)."""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
DATABASE_URL = os.getenv(
    "DATABASE_URL", f"sqlite:///{(BASE_DIR / 'data' / 'expense.db').as_posix()}"
)
DEFAULT_TZ = os.getenv("DEFAULT_TZ", "Asia/Jakarta")
ADMIN_TELEGRAM_ID = int(os.getenv("ADMIN_TELEGRAM_ID", "0") or 0)

SEED_CSV = BASE_DIR / "data" / "kb_seed.csv"

# Kategori bawaan (urutan = urutan tampil di tombol)
DEFAULT_CATEGORIES = [
    "Eating Out",
    "Groceries",
    "Toiletry",
    "Transport",
    "Bills & Utilities",
    "Shopping",
    "Entertainment",
    "Health",
    "Education",
    "Income",
    "Other",
]
OTHER = "Other"
INCOME = "Income"

LOW_CONFIDENCE = 0.75        # di bawah ini -> tanda ❓
PROMOTION_THRESHOLD = 3      # minimal user berbeda agar koreksi naik ke KB global
MAX_ITEMS_PER_MESSAGE = 15
MAX_CUSTOM_CATEGORIES = 20
