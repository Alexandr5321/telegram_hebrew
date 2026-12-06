from typing import Any

import asyncpg
from aiogram.filters import BaseFilter
from aiogram.types import CallbackQuery, Message

from bot import repo
from bot.config import Config


class IsTeacher(BaseFilter):
    async def __call__(self, event: Message | CallbackQuery, config: Config) -> bool:
        return event.from_user is not None and event.from_user.id in config.teacher_ids


class ApprovedStudent(BaseFilter):
    """Пропускает одобренных учеников и передаёт хендлеру их запись из базы как `user`."""

    async def __call__(
        self, event: Message | CallbackQuery, pool: asyncpg.Pool
    ) -> bool | dict[str, Any]:
        if event.from_user is None:
            return False
        user = await repo.get_user_by_tg(pool, event.from_user.id)
        if user is None or user["status"] != "approved" or not user["is_active"]:
            return False
        return {"user": user}
