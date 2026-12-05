"""Ученик: запись на свободное окно, мои уроки, отмена."""

from collections import OrderedDict
from datetime import date, datetime, timedelta, timezone

import asyncpg
from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot import repo
from bot.config import Config
from bot.filters import ApprovedStudent
from bot.keyboards import (
    BTN_BALANCE, BTN_BOOK, BTN_BUY, BTN_HISTORY, BTN_MY, STUDENT_BUTTONS, BookDayCb, BookDaysCb,
    BookSlotCb, BuyCb, BuyConfirmCb, MyCancelCb, PayCb, close_button, confirm_kb,
)
from bot.pricing import calc_amount, fmt_lessons, fmt_money, parse_lessons, to_decimal
from bot.repo import BookResult, lesson_cost
from bot.timeutil import fmt_day, fmt_day_long, fmt_dt, fmt_time, local
from bot.ui import NO_PREVIEW, h, name_with_username, notify_teachers, zoom_line

router = Router(name="student")
router.message.filter(ApprovedStudent())
router.callback_query.filter(ApprovedStudent())

BOOKING_HORIZON_DAYS = 28


class BuyState(StatesGroup):
    amount = State()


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
async def book_start(message: Message, state: FSMContext, user, pool: asyncpg.Pool, config: Config):
    await state.clear()
    settings = await repo.get_settings(pool)
    if settings["require_balance"] == "1":
        bal = await repo.user_balance(pool, user["id"])
        if bal["available"] <= 0:
            kb = InlineKeyboardBuilder()
            kb.button(text=BTN_BUY, callback_data=BuyCb(lessons="menu"))
            reserved = (f"\nВсе оплаченные уроки уже под ваши записи ({fmt_lessons(bal['reserved'])})."
                        if bal["reserved"] else "")
            await message.answer(
                "Чтобы записаться, нужен оплаченный урок на балансе." + reserved
                + "\nСначала купите уроки 👇",
                reply_markup=kb.as_markup(),
            )
            return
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
async def book_confirm(callback: CallbackQuery, callback_data: BookSlotCb, user,
                       pool: asyncpg.Pool, config: Config):
    lesson = await repo.get_lesson(pool, callback_data.lesson_id)
    if lesson is None or lesson["status"] != "scheduled":
        await callback.answer("Это окно уже недоступно", show_alert=True)
        return
    day = local(lesson["start_at"], config.tz).date()
    cost = lesson_cost(lesson["duration_min"])
    bal = await repo.user_balance(pool, user["id"])
    await callback.message.edit_text(
        f"Записаться на урок <b>{fmt_dt(lesson['start_at'], config.tz)}</b>"
        f" ({lesson['duration_min']} мин)?\n\n"
        f"После урока спишется {fmt_lessons(cost)}. Доступно: {fmt_lessons(bal['available'])}.",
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
        pool, user["id"], callback_data.lesson_id, int(settings["booking_lead_hours"]),
        check_balance=settings["require_balance"] == "1",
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

    if result is BookResult.NO_BALANCE:
        bal = await repo.user_balance(pool, user["id"])
        kb = InlineKeyboardBuilder()
        kb.button(text=BTN_BUY, callback_data=BuyCb(lessons="menu"))
        await callback.message.edit_text(
            f"Не хватает оплаченных уроков 😔\n\n"
            f"Для этого урока нужно: {fmt_lessons(lesson_cost(lesson['duration_min']))}\n"
            f"Доступно: {fmt_lessons(bal['available'])}"
            + (f" (ещё {fmt_lessons(bal['reserved'])} уже под ваши записи)" if bal["reserved"] else "")
            + "\n\nПополните баланс и запишитесь снова.",
            reply_markup=kb.as_markup(),
        )
        await callback.answer()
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
            + zoom_line(lesson["zoom_link"], settings, user["lesson_link"])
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


# ---------- баланс ----------

@router.message(F.text == BTN_BALANCE)
async def balance(message: Message, state: FSMContext, user, pool: asyncpg.Pool):
    await state.clear()
    bal = await repo.user_balance(pool, user["id"])
    settings = await repo.get_settings(pool)
    pending = await repo.user_pending_payments(pool, user["id"])

    if bal["balance"] < 0:
        lines = [f"💰 Долг: <b>{fmt_lessons(-bal['balance'])}</b> — пожалуйста, пополните баланс."]
    else:
        lines = [f"💰 На балансе: <b>{fmt_lessons(bal['balance'])}</b>"]
    if bal["reserved"]:
        lines.append(f"Из них под ваши записи: {fmt_lessons(bal['reserved'])}")
        lines.append(f"Свободно для новых записей: {fmt_lessons(max(bal['available'], 0))}")
    lines.append(f"\n💵 Цена: {fmt_money(settings['price_per_hour'])} за урок (60 мин)")
    if int(settings["discount_from"]):
        lines.append(f"Скидка {settings['discount_percent']}% при покупке от "
                     f"{fmt_lessons(settings['discount_from'])}")
    if pending:
        lines.append("\n⏳ Ждут подтверждения оплаты:")
        lines += [f"• {fmt_lessons(p['lessons'])} — {fmt_money(p['amount'])}" for p in pending]

    kb = InlineKeyboardBuilder()
    kb.button(text=BTN_BUY, callback_data=BuyCb(lessons="menu"))
    await message.answer("\n".join(lines), reply_markup=kb.as_markup())


# ---------- покупка уроков ----------

BUY_PRESETS = ("1", "5", "10", "20")


async def _buy_menu(pool) -> tuple[str, InlineKeyboardMarkup]:
    settings = await repo.get_settings(pool)
    price = to_decimal(settings["price_per_hour"])
    discount_from, percent = int(settings["discount_from"]), int(settings["discount_percent"])
    text = f"📦 <b>Покупка уроков</b>\n\nЦена: {fmt_money(price)} за урок (60 мин)"
    if discount_from and percent:
        text += f"\nОт {fmt_lessons(discount_from)} — скидка {percent}%"
    text += "\n\nСколько уроков купить?"

    kb = InlineKeyboardBuilder()
    for preset in BUY_PRESETS:
        _full, to_pay, _p = calc_amount(to_decimal(preset), price, discount_from, percent)
        kb.button(text=f"{fmt_lessons(preset)} — {fmt_money(to_pay)}", callback_data=BuyCb(lessons=preset))
    kb.button(text="✏️ Другое количество", callback_data=BuyCb(lessons="other"))
    kb.adjust(2, 2, 1)
    return text, kb.as_markup()


@router.message(F.text == BTN_BUY)
async def buy_start(message: Message, state: FSMContext, pool: asyncpg.Pool):
    await state.clear()
    text, markup = await _buy_menu(pool)
    await message.answer(text, reply_markup=markup)


@router.callback_query(BuyCb.filter(F.lessons == "menu"))
async def buy_menu_cb(callback: CallbackQuery, pool: asyncpg.Pool):
    text, markup = await _buy_menu(pool)
    await callback.message.answer(text, reply_markup=markup)
    await callback.answer()


async def _buy_confirm_view(pool, lessons) -> tuple[str, InlineKeyboardMarkup]:
    settings = await repo.get_settings(pool)
    full, to_pay, percent = calc_amount(
        lessons, to_decimal(settings["price_per_hour"]),
        int(settings["discount_from"]), int(settings["discount_percent"]),
    )
    text = f"Покупка: <b>{fmt_lessons(lessons)}</b>\n"
    if percent:
        text += f"Сумма: <s>{fmt_money(full)}</s> <b>{fmt_money(to_pay)}</b> (скидка {percent}%)"
    else:
        text += f"Сумма: <b>{fmt_money(to_pay)}</b>"
    text += "\n\nОтправить заявку преподавателю?"
    return text, confirm_kb("✅ Отправить заявку", BuyConfirmCb(lessons=str(lessons)),
                            no_text="✖️ Отмена")


@router.callback_query(BuyCb.filter(F.lessons == "other"))
async def buy_other(callback: CallbackQuery, state: FSMContext):
    await state.set_state(BuyState.amount)
    await callback.message.answer("Напишите, сколько уроков хотите купить, например 7 или 2.5\n\n/cancel — отмена")
    await callback.answer()


@router.message(BuyState.amount, F.text, ~F.text.in_(STUDENT_BUTTONS))
async def buy_other_amount(message: Message, state: FSMContext, pool: asyncpg.Pool):
    try:
        lessons = parse_lessons(message.text)
    except ValueError as e:
        await message.answer(f"{e}. Попробуйте ещё раз или /cancel.")
        return
    await state.clear()
    text, markup = await _buy_confirm_view(pool, lessons)
    await message.answer(text, reply_markup=markup)


@router.callback_query(BuyCb.filter())
async def buy_preset(callback: CallbackQuery, callback_data: BuyCb, pool: asyncpg.Pool):
    try:
        lessons = parse_lessons(callback_data.lessons)
    except ValueError:
        await callback.answer("Неверное количество", show_alert=True)
        return
    text, markup = await _buy_confirm_view(pool, lessons)
    await callback.message.edit_text(text, reply_markup=markup)
    await callback.answer()


@router.callback_query(BuyConfirmCb.filter())
async def buy_do(callback: CallbackQuery, callback_data: BuyConfirmCb, user,
                 pool: asyncpg.Pool, config: Config, bot: Bot):
    try:
        lessons = parse_lessons(callback_data.lessons)
    except ValueError:
        await callback.answer("Неверное количество", show_alert=True)
        return
    settings = await repo.get_settings(pool)
    _full, to_pay, percent = calc_amount(
        lessons, to_decimal(settings["price_per_hour"]),
        int(settings["discount_from"]), int(settings["discount_percent"]),
    )
    payment = await repo.create_payment(pool, user["id"], lessons, to_pay)

    text = (f"📦 Заявка №{payment['id']} отправлена: {fmt_lessons(lessons)} за <b>{fmt_money(to_pay)}</b>.\n\n")
    if settings["payment_details"]:
        text += f"Как оплатить:\n{h(settings['payment_details'])}\n\n"
    else:
        text += "Как оплатить — уточните у преподавателя.\n"
    text += "После того как преподаватель подтвердит оплату, уроки появятся на балансе."
    await callback.message.edit_text(text)
    await callback.answer()

    kb = InlineKeyboardBuilder()
    kb.button(text="✅ Оплачено", callback_data=PayCb(payment_id=payment["id"], approve=True))
    kb.button(text="❌ Отклонить", callback_data=PayCb(payment_id=payment["id"], approve=False))
    await notify_teachers(
        bot, config,
        f"💳 Заявка на оплату №{payment['id']}\n{name_with_username(user)}\n"
        f"{fmt_lessons(lessons)} — <b>{fmt_money(to_pay)}</b>"
        + (f" (скидка {percent}%)" if percent else ""),
        reply_markup=kb.as_markup(),
    )


# ---------- история ----------

@router.message(F.text == BTN_HISTORY)
async def history(message: Message, state: FSMContext, user, pool: asyncpg.Pool, config: Config):
    await state.clear()
    lessons, payments = await repo.user_history(pool, user["id"])
    if not lessons and not payments:
        await message.answer("История пока пуста.")
        return
    lines = []
    if lessons:
        lines.append("📖 <b>Прошедшие уроки:</b>")
        lines += [f"• {fmt_dt(r['start_at'], config.tz)} — −{fmt_lessons(r['charged'])}" for r in lessons]
    if payments:
        lines.append("\n💳 <b>Пополнения и корректировки:</b>")
        for p in payments:
            when = local(p["decided_at"] or p["created_at"], config.tz).strftime("%d.%m.%Y")
            sign = "+" if to_decimal(p["lessons"]) > 0 else "−"
            amount = abs(to_decimal(p["lessons"]))
            if p["kind"] == "purchase":
                status = "" if p["status"] == "paid" else " ⏳ ждёт подтверждения"
                lines.append(f"• {when}: {sign}{fmt_lessons(amount)} за {fmt_money(p['amount'])}{status}")
            else:
                note = f" ({h(p['note'])})" if p["note"] else ""
                lines.append(f"• {when}: {sign}{fmt_lessons(amount)} — корректировка{note}")
    await message.answer("\n".join(lines))
