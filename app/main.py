"""Entry point: `python -m app.main`  (long polling, no hosting or webhook needed)."""
from __future__ import annotations

import asyncio
import logging
import sys

from aiogram import Bot, Dispatcher
from aiogram.types import BotCommand

from . import db
from .config import load_settings
from .deps import Deps
from .handlers import router
from .kb import KnowledgeBase
from .llm import Llm


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    log = logging.getLogger("app")
    s = load_settings()
    if not s.bot_token:
        sys.exit("BOT_TOKEN kosong. Salin .env.example ke .env lalu isi token dari @BotFather.")

    conn = db.connect(s.db_path)
    db.seed_default_categories(conn, s.default_categories)
    kb = KnowledgeBase(conn, s.kb_rules_path, s.accept_score, s.suggest_score)
    n = kb.load_seed(s.kb_seed_path)
    llm = Llm(s)
    log.info("DB: %s | KB global: %d entri (seed dibaca: %d) | AI: %s | admin: %s",
             s.db_path, kb.reload(), n, llm.describe(), sorted(s.admin_ids) or "-")
    await llm.check_models()

    bot = Bot(s.bot_token)
    dp = Dispatcher(deps=Deps(settings=s, conn=conn, kb=kb, llm=llm))
    dp.include_router(router)
    await bot.set_my_commands([
        BotCommand(command="hariini", description="Catatan hari ini"),
        BotCommand(command="minggu", description="Ringkasan 7 hari terakhir"),
        BotCommand(command="bulan", description="Ringkasan bulan ini"),
        BotCommand(command="hapus", description="Hapus catatan"),
        BotCommand(command="kategori", description="Lihat / tambah kategori"),
        BotCommand(command="kamus", description="Yang sudah kupelajari"),
        BotCommand(command="hapusdata", description="Hapus semua datamu"),
    ])
    me = await bot.get_me()
    log.info("Bot siap: @%s (Ctrl+C untuk berhenti)", me.username)
    await dp.start_polling(bot)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
