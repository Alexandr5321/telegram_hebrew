"""Фоновая задача: напоминания ученикам и утренняя сводка преподавателю."""

import asyncio
import logging
from datetime import datetime, time, timedelta, timezone

import asyncpg
from aiogram import Bot

from bot import repo
from bot.config import Config
from bot.pricing import fmt_lessons, to_decimal
from bot.timeutil import fmt_day_long, fmt_dt, fmt_time, local, relative_dt
from bot.ui import NO_PREVIEW, h, notify_teachers, safe_send, zoom_line

log = logging.getLogger(__name__)

TICK_SECONDS = 60


async def run_forever(bot: Bot, pool: asyncpg.Pool, config: Config) -> None:
    while True:
        try:
            await tick(bot, pool, config)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Ошибка в планировщике напоминаний")
        await asyncio.sleep(TICK_SECONDS)


async def tick(bot: Bot, pool: asyncpg.Pool, config: Config) -> None:
    settings = await repo.get_settings(pool)
    now = datetime.now(timezone.utc)

    for r in await repo.take_due_reminders(pool, "1h"):
        minutes = max(int((r["start_at"] - now).total_seconds() // 60), 1)
        await safe_send(
            bot, r["telegram_id"],
            f"⏰ Урок иврита начнётся в <b>{fmt_time(r['start_at'], config.tz)}</b>"
            f" (через {minutes} мин)." + zoom_line(r["zoom_link"], settings, r["lesson_link"]),
            link_preview_options=NO_PREVIEW,
        )

    for r in await repo.take_due_reminders(pool, "24h"):
        await safe_send(
            bot, r["telegram_id"],
            f"🔔 Напоминаю: <b>{relative_dt(r['start_at'], now, config.tz)}</b> у вас урок иврита.\n"
            f"Если не получается — отмените запись в «📚 Мои уроки» "
            f"(не позже чем за {settings['cancel_hours']} ч).",
        )

    await _charge_finished(bot, pool, config)
    await _morning_digest(bot, pool, config, settings, now)


async def _charge_finished(bot: Bot, pool: asyncpg.Pool, config: Config) -> None:
    """Списывает прошедшие уроки и сообщает ученику остаток."""
    for r in await repo.complete_finished(pool):
        if not r["telegram_id"]:
            continue
        balance = to_decimal(r["balance"])
        text = (f"✅ Урок {fmt_dt(r['start_at'], config.tz)} завершён. "
                f"Списано: {fmt_lessons(r['charged'])}.\n")
        if balance < 0:
            text += f"Долг: <b>{fmt_lessons(-balance)}</b> — пополните баланс в «📦 Купить уроки»."
        else:
            text += f"Осталось: <b>{fmt_lessons(balance)}</b>."
            if balance < 1:
                text += "\nЧтобы записаться снова, пополните баланс в «📦 Купить уроки»."
        await safe_send(bot, r["telegram_id"], text)


async def _morning_digest(bot, pool, config: Config, settings: dict, now: datetime) -> None:
    loc = local(now, config.tz)
    today = loc.date().isoformat()
    if loc.hour < config.digest_hour or settings.get("last_digest") == today:
        return
    await repo.set_setting(pool, "last_digest", today)

    start = datetime.combine(loc.date(), time(0), tzinfo=config.tz)
    lessons = [l for l in await repo.schedule(pool, start, start + timedelta(days=1)) if l["booked"]]
    if not lessons:
        return
    lines = [f"☀️ Доброе утро! Сегодня, {fmt_day_long(loc.date())}, уроков: <b>{len(lessons)}</b>\n"]
    lines += [f"{fmt_time(l['start_at'], config.tz)} — {h(l['students'])}" for l in lessons]
    await notify_teachers(bot, config, "\n".join(lines))
