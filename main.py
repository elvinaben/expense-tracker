"""Jalankan bot (long polling, cocok untuk development lokal): python main.py"""
from __future__ import annotations

import logging
import sys

from app import config
from app.bot import build_application
from app.db import init_engine, session_scope
from app.kbstore import bootstrap


def main() -> None:
    logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
    # httpx mencatat URL request di level INFO, dan URL itu memuat token bot -> jangan sampai masuk log
    logging.getLogger("httpx").setLevel(logging.WARNING)

    if not config.TELEGRAM_BOT_TOKEN:
        sys.exit("TELEGRAM_BOT_TOKEN belum diisi. Salin .env.example menjadi .env lalu isi token dari @BotFather.")

    init_engine()
    with session_scope() as s:
        bootstrap(s)          # kategori bawaan + sinkron seed KB dari data/kb_seed.csv
    app = build_application(config.TELEGRAM_BOT_TOKEN)
    logging.getLogger(__name__).info("Bot jalan. Tekan Ctrl+C untuk berhenti.")
    app.run_polling(allowed_updates=["message", "callback_query"])


if __name__ == "__main__":
    main()
