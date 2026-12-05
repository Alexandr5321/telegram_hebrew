"""Ученик: запись на свободное окно, мои уроки, отмена."""

from collections import OrderedDict
from datetime import date, datetime, timedelta, timezone

import asyncpg
from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot import repo
from bot.config import Config
from bot.filters import ApprovedStudent
from bot.keyboards import (
    BTN_BOOK, BTN_MY, BookDayCb, BookDaysCb, BookSlotCb, MyCancelCb, close_button, confirm_kb,
)
from bot.repo import BookResult
from bot.timeutil import fmt_day, fmt_day_long, fmt_dt, fmt_time, local
from bot.ui import NO_PREVIEW, h, name_with_username, notify_teachers, zoom_line

router = Router(name="student")
router.message.filter(ApprovedStudent())
router.callback_query.filter(ApprovedStudent())

BOOKING_HORIZON_DAYS = 28


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def _free_by_day(pool: asyncpg.Pool, config: Config) -> "OrderedDict[date, list]":
    settings = await repo.get_settings(pool)
    slots = await repo.free_slots(
        pool, int(settings["booking_lead_hours"]), _now() + timedelta(days=BOOKING_HORIZON_DAYS)
    )
    by_day: OrderedDict[date, list] = OrderedDict()
    for slot in slots:
        by_day.setdefault(local(slot["start_at"], config.tz).date(), []).append(slot)
    return by_day


async def _days_view(pool, config) -> tuple[str, InlineKeyboardMarkup | None]:
    by_day = await _free_by_day(pool, config)
    if not by_day:
        settings = await repo.get_settings(pool)
        contact = settings["teacher_contact"]
        text = "Свободных окон пока нет 😔 Загляните чуть позже"
        text += f" или напишите преподавателю: {h(contact)}" if contact else "."
        return text, None

    kb = InlineKeyboardBuilder()
    for day, slots in by_day.items():
        kb.button(text=f"{fmt_day(day)} · {len(slots)}", callback_data=BookDayCb(day=day.isoformat()))
    kb.adjust(2)
    return "Выберите день (цифра — сколько свободных окон):", kb.as_markup()


@router.message(F.text == BTN_BOOK)
async def book_start(message: Message, state: FSMContext, pool: asyncpg.Pool, config: Config):
    await state.clear()
    text, markup = await _days_view(pool, config)
    await message.answer(text, reply_markup=markup)


@router.callback_query(BookDaysCb.filter())
async def book_days(callback: CallbackQuery, pool: asyncpg.Pool, config: Config):
    text, markup = await _days_view(pool, config)
    await callback.message.edit_text(text, reply_markup=markup)
    await callback.answer()


@router.callback_query(BookDayCb.filter())
async def book_day(callback: CallbackQuery, callback_data: BookDayCb,
                   pool: asyncpg.Pool, config: Config):
    day = date.fromisoformat(callback_data.day)
    slots = (await _free_by_day(pool, config)).get(day, [])

    kb = InlineKeyboardBuilder()
    for slot in slots:
        kb.button(text=fmt_time(slot["start_at"], config.tz),
                  callback_data=BookSlotCb(lesson_id=slot["id"]))
    kb.adjust(3)
    kb.row(InlineKeyboardButton(text="◀ Другие дни", callback_data=BookDaysCb().pack()))

    text = (f"<b>{fmt_day_long(day).capitalize()}</b>\nВыберите время:" if slots
            else "На этот день свободных окон уже нет.")
    await callback.message.edit_text(text, reply_markup=kb.as_markup())
    await callback.answer()


@router.callback_query(BookSlotCb.filter(~F.confirm))
async def book_confirm(callback: CallbackQuery, callback_data: BookSlotCb,
                       pool: asyncpg.Pool, config: Config):
    lesson = await repo.get_lesson(pool, callback_data.lesson_id)
    if lesson is None or lesson["status"] != "scheduled":
        await callback.answer("Это окно уже недоступно", show_alert=True)
        return
    day = local(lesson["start_at"], config.tz).date()
    await callback.message.edit_text(
        f"Записаться на урок <b>{fmt_dt(lesson['start_at'], config.tz)}</b>"
        f" ({lesson['duration_min']} мин)?",
        reply_markup=confirm_kb(
            "✅ Да, записаться",
            BookSlotCb(lesson_id=lesson["id"], confirm=True),
            BookDayCb(day=day.isoformat()),
        ),
    )
    await callback.answer()


@router.callback_query(BookSlotCb.filter(F.confirm))
async def book_do(callback: CallbackQuery, callback_data: BookSlotCb, user,
                  pool: asyncpg.Pool, config: Config, bot: Bot):
    settings = await repo.get_settings(pool)
    result, lesson = await repo.book(
        pool, user["id"], callback_data.lesson_id, int(settings["booking_lead_hours"])
    )

    if result is BookResult.OK:
        when = fmt_dt(lesson["start_at"], config.tz)
        await callback.message.edit_text(
            f"✅ Вы записаны на урок <b>{when}</b>.\n\n"
            "Я напомню за сутки и за час до начала. "
            "Посмотреть или отменить запись — «📚 Мои уроки»."
        )
        await notify_teachers(bot, config, f"📌 Новая запись: {name_with_username(user)} — <b>{when}</b>")
        await callback.answer()
        return

    if result is BookResult.ALREADY:
        await callback.answer("Вы уже записаны на это время 🙂", show_alert=True)
        return

    reason = ("Это время только что заняли 😔" if result is BookResult.TAKEN
              else "Это окно уже недоступно.")
    text, markup = await _days_view(pool, config)
    await callback.message.edit_text(f"{reason}\n\n{text}", reply_markup=markup)
    await callback.answer()


# ---------- мои уроки ----------

@router.message(F.text == BTN_MY)
async def my_lessons(message: Message, state: FSMContext, user, pool: asyncpg.Pool, config: Config):
    await state.clear()
    lessons = await repo.user_upcoming(pool, user["id"])
    if not lessons:
        await message.answer("У вас пока нет записей. Нажмите «📅 Записаться» 👇")
        return

    settings = await repo.get_settings(pool)
    lines = ["<b>Ваши уроки:</b>"]
    kb = InlineKeyboardBuilder()
    for lesson in lessons:
        lines.append(
            f"\n📖 <b>{fmt_dt(lesson['start_at'], config.tz)}</b>, {lesson['duration_min']} мин"
            + zoom_line(lesson["zoom_link"], settings)
        )
        kb.button(text=f"❌ Отменить {fmt_dt(lesson['start_at'], config.tz)}",
                  callback_data=MyCancelCb(lesson_id=lesson["id"]))
    kb.adjust(1)
    await message.answer("\n".join(lines), reply_markup=kb.as_markup(),
                         link_preview_options=NO_PREVIEW)


@router.callback_query(MyCancelCb.filter(~F.confirm))
async def my_cancel_confirm(callback: CallbackQuery, callback_data: MyCancelCb,
                            pool: asyncpg.Pool, config: Config):
    lesson = await repo.get_lesson(pool, callback_data.lesson_id)
    if lesson is None:
        await callback.answer("Урок не найден", show_alert=True)
        return
    await callback.message.answer(
        f"Отменить урок <b>{fmt_dt(lesson['start_at'], config.tz)}</b>?",
        reply_markup=confirm_kb(
            "Да, отменить", MyCancelCb(lesson_id=lesson["id"], confirm=True), no_text="Нет, оставить"
        ),
    )
    await callback.answer()


@router.callback_query(MyCancelCb.filter(F.confirm))
async def my_cancel_do(callback: CallbackQuery, callback_data: MyCancelCb, user,
                       pool: asyncpg.Pool, config: Config, bot: Bot):
    settings = await repo.get_settings(pool)
    hours = int(settings["cancel_hours"])
    status, start_at = await repo.cancel_enrollment(pool, user["id"], callback_data.lesson_id, hours)

    if status == "ok":
        when = fmt_dt(start_at, config.tz)
        await callback.message.edit_text(f"Урок {when} отменён. Окно освободилось для других учеников.")
        await notify_teachers(
            bot, config, f"❌ {name_with_username(user)} отменил(а) урок <b>{when}</b>. Окно снова свободно."
        )
    elif status == "too_late":
        contact = settings["teacher_contact"]
        text = f"До урока меньше {hours} ч — через бота отменить уже нельзя."
        text += f"\nНапишите преподавателю: {h(contact)}" if contact else " Напишите преподавателю напрямую."
        kb = InlineKeyboardBuilder()
        close_button(kb, "Понятно")
        await callback.message.edit_text(text, reply_markup=kb.as_markup())
    else:
        await callback.message.edit_text("Эта запись уже отменена.")
    await callback.answer()
