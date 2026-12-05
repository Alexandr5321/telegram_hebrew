"""Общие помощники для сообщений."""

import logging
from html import escape

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.types import InlineKeyboardMarkup, LinkPreviewOptions

NO_PREVIEW = LinkPreviewOptions(is_disabled=True)

from bot.config import Config

log = logging.getLogger(__name__)


def h(text: str | None) -> str:
    """Экранирует пользовательский текст для HTML-разметки Telegram."""
    return escape(text or "")


def full_name(user) -> str:
    return " ".join(p for p in (user["first_name"], user["last_name"]) if p)


def name_with_username(user) -> str:
    """'Анна Коэн (@anna)' — уже экранировано."""
    name = h(full_name(user))
    if user["telegram_username"]:
        name += f" (@{h(user['telegram_username'])})"
    return name


async def safe_send(bot: Bot, chat_id: int, text: str,
                    reply_markup: InlineKeyboardMarkup | None = None, **kwargs) -> bool:
    """Отправка, которая не роняет бота, если ученик его заблокировал."""
    try:
        await bot.send_message(chat_id, text, reply_markup=reply_markup, **kwargs)
        return True
    except (TelegramForbiddenError, TelegramBadRequest) as e:
        log.warning("Не удалось отправить сообщение %s: %s", chat_id, e)
        return False


async def notify_teachers(bot: Bot, config: Config, text: str,
                          reply_markup: InlineKeyboardMarkup | None = None) -> None:
    for teacher_id in config.teacher_ids:
        await safe_send(bot, teacher_id, text, reply_markup=reply_markup)


def zoom_line(lesson_link: str | None, settings: dict[str, str],
              student_link: str | None = None) -> str:
    """Ссылка на урок: у конкретного урока → личная ученика → общая из настроек."""
    link = lesson_link or student_link or settings.get("zoom_link")
    return f"\n🔗 {h(link)}" if link else ""
