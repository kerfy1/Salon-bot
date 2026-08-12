"""Точка входа. Запуск: python bot.py"""
from __future__ import annotations

import asyncio
import logging
import sys

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand

import config
import db
from handlers import admin, client
from scheduler import scheduler_loop

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-8s %(name)s: %(message)s",
    datefmt="%H:%M:%S",
    handlers=[logging.StreamHandler(sys.stdout),
              logging.FileHandler("bot.log", encoding="utf-8")],
)
log = logging.getLogger("salon")


async def set_commands(bot: Bot) -> None:
    await bot.set_my_commands([
        BotCommand(command="start", description="Главное меню"),
        BotCommand(command="help", description="Как пользоваться ботом"),
        BotCommand(command="admin", description="Админ-панель (для персонала)"),
    ])


async def main() -> None:
    if not config.BOT_TOKEN:
        log.error("Не задан BOT_TOKEN. Скопируйте .env.example в .env и впишите токен от @BotFather.")
        return
    if not config.ADMIN_IDS:
        log.warning("ADMIN_IDS пуст — админ-панель будет недоступна. "
                    "Узнать свой ID можно у @userinfobot.")

    db.init_db()
    log.info("База данных: %s", config.DB_PATH)

    bot = Bot(token=config.BOT_TOKEN,
              default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(admin.router)
    dp.include_router(client.router)

    me = await bot.get_me()
    log.info("Бот запущен: @%s (%s)", me.username, config.SALON_NAME)

    await set_commands(bot)
    await bot.delete_webhook(drop_pending_updates=True)

    task = asyncio.create_task(scheduler_loop(bot))
    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        task.cancel()
        await bot.session.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        log.info("Остановлено пользователем")
