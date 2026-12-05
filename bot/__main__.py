"""Запуск: python -m bot"""

import asyncio
import contextlib
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand, ErrorEvent
from dotenv import load_dotenv

from bot import db, scheduler
from bot.config import load_config
from bot.handlers import common, student, teacher

log = logging.getLogger("bot")


async def on_error(event: ErrorEvent) -> bool:
    # Повторное нажатие той же кнопки — Telegram отвечает «message is not modified», это не ошибка
    if isinstance(event.exception, TelegramBadRequest) and "not modified" in str(event.exception):
        if event.update.callback_query:
            with contextlib.suppress(Exception):
                await event.update.callback_query.answer()
        return True
    log.exception("Ошибка при обработке апдейта", exc_info=event.exception)
    return True


async def main() -> None:
    load_dotenv()
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    config = load_config()

    pool = await db.create_pool(config.database_url)
    applied = await db.apply_migrations(pool)
    if applied:
        log.info("Применены миграции: %s", ", ".join(applied))

    bot = Bot(config.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    await bot.set_my_commands([
        BotCommand(command="start", description="Главное меню"),
        BotCommand(command="help", description="Как пользоваться ботом"),
        BotCommand(command="cancel", description="Отменить текущее действие"),
    ])

    dp = Dispatcher(storage=MemoryStorage(), pool=pool, config=config)
    dp.errors.register(on_error)
    # Порядок важен: команды → преподаватель → ученик → всё остальное
    dp.include_routers(common.router, teacher.router, student.router, common.fallback_router)

    reminders = asyncio.create_task(scheduler.run_forever(bot, pool, config))
    try:
        log.info("Бот запущен")
        await dp.start_polling(bot)
    finally:
        reminders.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await reminders
        await pool.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
