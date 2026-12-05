"""Преподаватель: окна, расписание, ученики, рассылка, настройки."""

import asyncio
import contextlib
import logging
from datetime import date, datetime, time, timedelta, timezone

import asyncpg
from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot import repo
from bot.config import Config
from bot.filters import IsTeacher
from bot.keyboards import (
    BTN_BROADCAST, BTN_PAYMENTS, BTN_SCHEDULE, BTN_SETTINGS, BTN_SLOTS, BTN_STUDENTS, ApproveCb,
    AssignCb, BroadcastCb, DurationCb, LessonCb, TEACHER_BUTTONS, NewSlotDayCb, PayCb, RepeatCb,
    SchedCb, SettingCb, StudentCb, StudentsCb,
    close_button, confirm_kb, student_menu,
)
from bot.pricing import fmt_lessons, fmt_money, parse_adjustment, to_decimal
from bot.repo import BookResult, lesson_cost
from bot.timeutil import (
    build_starts, fmt_day, fmt_day_long, fmt_dt, fmt_time, local, parse_date, parse_times,
    week_bounds,
)
from bot.ui import NO_PREVIEW, full_name, h, name_with_username, safe_send, zoom_line

log = logging.getLogger(__name__)

router = Router(name="teacher")
router.message.filter(IsTeacher())
router.callback_query.filter(IsTeacher())

# Кнопка меню во время ввода не должна попасть в рассылку или в поле ввода
NOT_MENU = ~F.text.in_(TEACHER_BUTTONS)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _back(text: str, cb) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=cb.pack())


class NewSlots(StatesGroup):
    date_text = State()
    times = State()
    duration = State()
    repeat = State()


class EditBalance(StatesGroup):
    value = State()


class EditLink(StatesGroup):
    value = State()


class Broadcast(StatesGroup):
    message = State()
    confirm = State()


class EditSetting(StatesGroup):
    value = State()


# =====================================================================
# Открыть окна
# =====================================================================

@router.message(F.text == BTN_SLOTS)
async def slots_start(message: Message, state: FSMContext, config: Config):
    await state.clear()
    today = local(_now(), config.tz).date()
    kb = InlineKeyboardBuilder()
    for i in range(14):
        day = today + timedelta(days=i)
        label = "Сегодня" if i == 0 else "Завтра" if i == 1 else fmt_day(day)
        kb.button(text=label, callback_data=NewSlotDayCb(day=day.isoformat()))
    kb.button(text="📆 Другая дата", callback_data=NewSlotDayCb(day="other"))
    kb.adjust(2)
    await message.answer("На какой день открыть окна для записи?", reply_markup=kb.as_markup())


async def _ask_times(target: Message, state: FSMContext, day: date, edit: bool):
    await state.update_data(day=day.isoformat())
    await state.set_state(NewSlots.times)
    text = (
        f"<b>{fmt_day_long(day).capitalize()}</b>\n\n"
        "Напишите время начала уроков через пробел или запятую.\n"
        "Например: <code>10:00 11:30 18</code>\n\n/cancel — отмена"
    )
    if edit:
        await target.edit_text(text)
    else:
        await target.answer(text)


@router.callback_query(NewSlotDayCb.filter())
async def slots_day(callback: CallbackQuery, callback_data: NewSlotDayCb, state: FSMContext):
    if callback_data.day == "other":
        await state.set_state(NewSlots.date_text)
        await callback.message.edit_text("Напишите дату, например <code>24.12</code>\n\n/cancel — отмена")
    else:
        await _ask_times(callback.message, state, date.fromisoformat(callback_data.day), edit=True)
    await callback.answer()


@router.message(NewSlots.date_text, F.text, NOT_MENU)
async def slots_date_text(message: Message, state: FSMContext, config: Config):
    today = local(_now(), config.tz).date()
    try:
        day = parse_date(message.text, today)
    except ValueError as e:
        await message.answer(f"{e}. Попробуйте ещё раз или /cancel.")
        return
    if day < today:
        await message.answer("Эта дата уже прошла. Напишите другую или /cancel.")
        return
    await _ask_times(message, state, day, edit=False)


@router.message(NewSlots.times, F.text, NOT_MENU)
async def slots_times(message: Message, state: FSMContext, pool: asyncpg.Pool):
    try:
        times = parse_times(message.text)
    except ValueError as e:
        await message.answer(f"{e}\nПопробуйте ещё раз или /cancel.")
        return
    await state.update_data(times=[t.strftime("%H:%M") for t in times])
    await state.set_state(NewSlots.duration)

    default = int((await repo.get_settings(pool))["lesson_duration"])
    kb = InlineKeyboardBuilder()
    for minutes in sorted({45, 60, 90, default}):
        cost = fmt_lessons(lesson_cost(minutes))
        mark = " ✓" if minutes == default else ""
        kb.button(text=f"{minutes} мин ({cost}){mark}", callback_data=DurationCb(minutes=minutes))
    kb.adjust(1)
    await message.answer(
        f"Время: <b>{', '.join(t.strftime('%H:%M') for t in times)}</b>\n\n"
        "Сколько длится урок? (в скобках — сколько уроков спишется с баланса ученика)",
        reply_markup=kb.as_markup(),
    )


@router.callback_query(NewSlots.duration, DurationCb.filter())
async def slots_duration(callback: CallbackQuery, callback_data: DurationCb, state: FSMContext):
    await state.update_data(duration=callback_data.minutes)
    await state.set_state(NewSlots.repeat)
    kb = InlineKeyboardBuilder()
    kb.button(text="Только этот день", callback_data=RepeatCb(weeks=1))
    for weeks in (4, 8, 12):
        kb.button(text=f"Каждую неделю, {weeks} нед.", callback_data=RepeatCb(weeks=weeks))
    kb.adjust(1)
    await callback.message.edit_text(
        f"Длительность: <b>{callback_data.minutes} мин</b>\n\nПовторять каждую неделю?",
        reply_markup=kb.as_markup(),
    )
    await callback.answer()


@router.callback_query(NewSlots.repeat, RepeatCb.filter())
async def slots_create(callback: CallbackQuery, callback_data: RepeatCb, state: FSMContext,
                       pool: asyncpg.Pool, config: Config):
    data = await state.get_data()
    await state.clear()
    day = date.fromisoformat(data["day"])
    times = [time.fromisoformat(t) for t in data["times"]]
    duration = int(data["duration"])

    now = _now()
    created, skipped_overlap, skipped_past = [], 0, 0
    for start in build_starts(day, times, callback_data.weeks, config.tz):
        if start <= now:
            skipped_past += 1
            continue
        if await repo.add_slot(pool, start, duration) is None:
            skipped_overlap += 1
        else:
            created.append(start)

    lines = [f"✅ Открыто окон: <b>{len(created)}</b> (по {duration} мин)"]
    if skipped_overlap:
        lines.append(f"Пропущено {skipped_overlap} — пересекаются с уже открытыми окнами.")
    if skipped_past:
        lines.append(f"Пропущено {skipped_past} — это время уже прошло.")
    if created:
        lines.append("")
        lines += [f"• {fmt_dt(s, config.tz)}" for s in created[:12]]
        if len(created) > 12:
            lines.append(f"…и ещё {len(created) - 12}")
        lines.append("\nУченики уже могут записываться.")
    await callback.message.edit_text("\n".join(lines))
    await callback.answer()


# =====================================================================
# Расписание
# =====================================================================

async def _schedule_view(pool, config: Config, week: int) -> tuple[str, InlineKeyboardMarkup]:
    start, end = week_bounds(_now(), config.tz, week)
    lessons = await repo.schedule(pool, start, end)
    last_day = (end - timedelta(days=1)).date()
    lines = [f"🗓 <b>Расписание {start:%d.%m} — {last_day:%d.%m}</b>"]

    kb = InlineKeyboardBuilder()
    if not lessons:
        lines.append("\nОкон на эти дни нет. Нажмите «➕ Открыть окна».")
    current_day = None
    booked_count = 0
    for lesson in lessons:
        day = local(lesson["start_at"], config.tz).date()
        if day != current_day:
            lines.append(f"\n<b>{fmt_day(day)}</b>")
            current_day = day
        t = fmt_time(lesson["start_at"], config.tz)
        if lesson["booked"]:
            booked_count += 1
            lines.append(f"  {t} — {h(lesson['students'])}")
            label = f"{fmt_day(day)} {t} · {lesson['students'].split()[0]}"
        else:
            lines.append(f"  {t} — <i>свободно</i>")
            label = f"{fmt_day(day)} {t} · свободно"
        kb.button(text=label[:40], callback_data=LessonCb(lesson_id=lesson["id"]))
    kb.adjust(2)

    if lessons:
        lines.append(f"\nЗанято {booked_count} из {len(lessons)}. Нажмите на урок, чтобы изменить.")

    nav = []
    if week > 0:
        nav.append(_back("◀ Пред. неделя", SchedCb(week=week - 1)))
    nav.append(_back("След. неделя ▶", SchedCb(week=week + 1)))
    kb.row(*nav)
    return "\n".join(lines), kb.as_markup()


@router.message(F.text == BTN_SCHEDULE)
async def schedule_cmd(message: Message, state: FSMContext, pool: asyncpg.Pool, config: Config):
    await state.clear()
    text, markup = await _schedule_view(pool, config, 0)
    await message.answer(text, reply_markup=markup)


@router.callback_query(SchedCb.filter())
async def schedule_week(callback: CallbackQuery, callback_data: SchedCb,
                        pool: asyncpg.Pool, config: Config):
    text, markup = await _schedule_view(pool, config, max(callback_data.week, 0))
    await callback.message.edit_text(text, reply_markup=markup)
    await callback.answer()


def _week_of(start_at: datetime, config: Config) -> int:
    days = (local(start_at, config.tz).date() - local(_now(), config.tz).date()).days
    return max(days // 7, 0)


@router.callback_query(LessonCb.filter(F.action == "view"))
async def lesson_view(callback: CallbackQuery, callback_data: LessonCb,
                      pool: asyncpg.Pool, config: Config):
    lesson = await repo.get_lesson(pool, callback_data.lesson_id)
    if lesson is None or lesson["status"] != "scheduled":
        await callback.answer("Этого окна уже нет", show_alert=True)
        return
    students = await repo.lesson_students(pool, lesson["id"])
    ended = lesson["start_at"] + timedelta(minutes=lesson["duration_min"]) <= _now()

    text = f"<b>{fmt_dt(lesson['start_at'], config.tz)}</b>, {lesson['duration_min']} мин\n\n"
    kb = InlineKeyboardBuilder()
    if students:
        text += "Ученик: " + ", ".join(
            f"{name_with_username(s)} (баланс: {fmt_lessons(s['balance'])})" for s in students
        )
        settings = await repo.get_settings(pool)
        text += zoom_line(lesson["zoom_link"], settings, students[0]["lesson_link"])
        if ended:
            text += ("\n\nУрок прошёл, уроки списаны. Если урока не было — "
                     "верните уроки в карточке ученика (👥 Ученики → имя → 💰 Изменить баланс).")
        else:
            kb.button(text="❌ Отменить урок", callback_data=LessonCb(lesson_id=lesson["id"], action="cancel"))
    elif ended:
        text += "Окно прошло, никто не записался."
    else:
        text += "Свободно — никто не записан."
        kb.button(text="👤 Записать ученика", callback_data=LessonCb(lesson_id=lesson["id"], action="assign"))
        kb.button(text="🗑 Убрать окно", callback_data=LessonCb(lesson_id=lesson["id"], action="cancel"))
    kb.button(text="◀ К расписанию", callback_data=SchedCb(week=_week_of(lesson["start_at"], config)))
    kb.adjust(1)
    await callback.message.edit_text(text, reply_markup=kb.as_markup())
    await callback.answer()


@router.callback_query(LessonCb.filter(F.action == "cancel"))
async def lesson_cancel_confirm(callback: CallbackQuery, callback_data: LessonCb,
                                pool: asyncpg.Pool, config: Config):
    lesson = await repo.get_lesson(pool, callback_data.lesson_id)
    if lesson is None or lesson["status"] != "scheduled":
        await callback.answer("Этого окна уже нет", show_alert=True)
        return
    students = await repo.lesson_students(pool, lesson["id"])
    question = (f"Отменить урок {fmt_dt(lesson['start_at'], config.tz)}?\n"
                "Ученик получит уведомление об отмене." if students
                else f"Убрать свободное окно {fmt_dt(lesson['start_at'], config.tz)}?")
    await callback.message.edit_text(
        question,
        reply_markup=confirm_kb(
            "Да, отменить",
            LessonCb(lesson_id=lesson["id"], action="cancel_ok"),
            LessonCb(lesson_id=lesson["id"], action="view"),
        ),
    )
    await callback.answer()


@router.callback_query(LessonCb.filter(F.action == "cancel_ok"))
async def lesson_cancel_do(callback: CallbackQuery, callback_data: LessonCb,
                           pool: asyncpg.Pool, config: Config, bot: Bot):
    existing = await repo.get_lesson(pool, callback_data.lesson_id)
    if existing and existing["start_at"] + timedelta(minutes=existing["duration_min"]) <= _now():
        await callback.answer("Урок уже прошёл — отменять нечего", show_alert=True)
        return
    lesson, students = await repo.cancel_lesson(pool, callback_data.lesson_id)
    if lesson is None:
        await callback.answer("Этого окна уже нет", show_alert=True)
        return
    when = fmt_dt(lesson["start_at"], config.tz)
    notified = 0
    for s in students:
        if s["telegram_id"] and await safe_send(
            bot, s["telegram_id"],
            f"😔 Урок <b>{when}</b> отменён преподавателем.\n"
            "Выберите другое время в «📅 Записаться».",
        ):
            notified += 1

    text = f"Урок {when} отменён."
    if students:
        text += f" Уведомлено учеников: {notified} из {len(students)}."
    kb = InlineKeyboardBuilder()
    kb.button(text="◀ К расписанию", callback_data=SchedCb(week=_week_of(lesson["start_at"], config)))
    await callback.message.edit_text(text, reply_markup=kb.as_markup())
    await callback.answer()


@router.callback_query(LessonCb.filter(F.action == "assign"))
async def lesson_assign_pick(callback: CallbackQuery, callback_data: LessonCb, pool: asyncpg.Pool):
    students = await repo.list_students(pool, "approved")
    if not students:
        await callback.answer("Пока нет одобренных учеников", show_alert=True)
        return
    kb = InlineKeyboardBuilder()
    for s in students:
        kb.button(text=full_name(s)[:40],
                  callback_data=AssignCb(lesson_id=callback_data.lesson_id, user_id=s["id"]))
    kb.button(text="◀ Назад", callback_data=LessonCb(lesson_id=callback_data.lesson_id))
    kb.adjust(1)
    await callback.message.edit_text("Кого записать на это время?", reply_markup=kb.as_markup())
    await callback.answer()


@router.callback_query(AssignCb.filter())
async def lesson_assign_do(callback: CallbackQuery, callback_data: AssignCb,
                           pool: asyncpg.Pool, config: Config, bot: Bot):
    result, lesson = await repo.book(pool, callback_data.user_id, callback_data.lesson_id, lead_hours=0)
    if result is not BookResult.OK:
        messages = {
            BookResult.ALREADY: "Этот ученик уже записан сюда",
            BookResult.TAKEN: "Это окно уже занято",
            BookResult.UNAVAILABLE: "Окно отменено или уже прошло",
        }
        await callback.answer(messages[result], show_alert=True)
        return

    student = await repo.get_user(pool, callback_data.user_id)
    when = fmt_dt(lesson["start_at"], config.tz)
    sent = student["telegram_id"] and await safe_send(
        bot, student["telegram_id"],
        f"📌 Преподаватель записал(а) вас на урок <b>{when}</b>.\n"
        "Напомню за сутки и за час. Все записи — в «📚 Мои уроки».",
    )
    bal = await repo.user_balance(pool, student["id"])
    kb = InlineKeyboardBuilder()
    kb.button(text="◀ К расписанию", callback_data=SchedCb(week=_week_of(lesson["start_at"], config)))
    await callback.message.edit_text(
        f"✅ {name_with_username(student)} записан(а) на {when}."
        + ("" if sent else "\n⚠️ Не удалось отправить ученику уведомление.")
        + (f"\n⚠️ Оплаченных уроков не хватает: свободно {fmt_lessons(bal['available'])}. "
           "После урока баланс уйдёт в минус." if bal["available"] < 0 else ""),
        reply_markup=kb.as_markup(),
    )
    await callback.answer()


# =====================================================================
# Ученики
# =====================================================================

async def _students_view(pool) -> tuple[str, InlineKeyboardMarkup]:
    pending = await repo.list_students(pool, "pending")
    approved = await repo.list_students(pool, "approved")
    blocked = await repo.list_students(pool, "blocked")

    lines = []
    kb = InlineKeyboardBuilder()
    if pending:
        lines.append(f"🆕 <b>Ждут одобрения ({len(pending)}):</b>")
        for s in pending:
            lines.append(f"• {name_with_username(s)}")
            kb.row(
                _back(f"✅ {full_name(s)[:30]}", ApproveCb(user_id=s["id"], approve=True)),
                _back("❌", ApproveCb(user_id=s["id"], approve=False)),
            )
        lines.append("")

    lines.append(f"👥 <b>Ученики ({len(approved)}):</b>")
    if not approved:
        lines.append("Пока никого. Отправьте ученикам ссылку на бота — они пришлют заявку.")
    for i, s in enumerate(approved, 1):
        balance = to_decimal(s["balance"])
        money = f"долг {fmt_lessons(-balance)} ⚠️" if balance < 0 else fmt_lessons(balance)
        upcoming = f", записей: {s['upcoming']}" if s["upcoming"] else ""
        lines.append(f"{i}. {name_with_username(s)} — {money}{upcoming}")

    student_buttons = InlineKeyboardBuilder()
    for s in approved:
        student_buttons.button(text=full_name(s)[:30], callback_data=StudentCb(user_id=s["id"]))
    for s in blocked:
        student_buttons.button(text=f"🚫 {full_name(s)[:28]}", callback_data=StudentCb(user_id=s["id"]))
    student_buttons.adjust(2)
    kb.attach(student_buttons)

    if blocked:
        lines.append(f"\n🚫 Заблокировано: {len(blocked)}")
    return "\n".join(lines), kb.as_markup()


@router.message(F.text == BTN_STUDENTS)
async def students_cmd(message: Message, state: FSMContext, pool: asyncpg.Pool):
    await state.clear()
    text, markup = await _students_view(pool)
    await message.answer(text, reply_markup=markup)


@router.callback_query(StudentsCb.filter())
async def students_back(callback: CallbackQuery, pool: asyncpg.Pool):
    text, markup = await _students_view(pool)
    await callback.message.edit_text(text, reply_markup=markup)
    await callback.answer()


@router.callback_query(ApproveCb.filter())
async def approve(callback: CallbackQuery, callback_data: ApproveCb,
                  pool: asyncpg.Pool, bot: Bot):
    user = await repo.get_user(pool, callback_data.user_id)
    if user is None:
        await callback.answer("Ученик не найден", show_alert=True)
        return
    if user["status"] != "pending":
        await callback.answer("Заявка уже обработана")
    else:
        new_status = "approved" if callback_data.approve else "blocked"
        user = await repo.set_user_status(pool, user["id"], new_status)
        if callback_data.approve:
            await safe_send(
                bot, user["telegram_id"],
                f"🎉 {h(user['first_name'])}, ваша заявка одобрена! Теперь можно записаться на урок 👇",
                reply_markup=student_menu(),
            )
            await callback.answer("Одобрено")
        else:
            await callback.answer("Отклонено")

    # Сообщение могло быть уведомлением о заявке или списком учеников — обновим его
    if callback.message.text and callback.message.text.startswith("🆕 Заявка"):
        mark = "✅ одобрен(а)" if user["status"] == "approved" else "❌ отклонён(а)"
        await callback.message.edit_text(f"{name_with_username(user)} — {mark}")
    else:
        text, markup = await _students_view(pool)
        await callback.message.edit_text(text, reply_markup=markup)


async def _student_view(pool, config: Config, user) -> tuple[str, InlineKeyboardMarkup]:
    lessons = await repo.user_upcoming(pool, user["id"])
    status = {"approved": "активен", "pending": "ждёт одобрения", "blocked": "заблокирован"}[user["status"]]
    bal = await repo.user_balance(pool, user["id"])
    lines = [f"<b>{name_with_username(user)}</b>", f"Статус: {status}"]
    if user["email"]:
        lines.append(f"Email: {h(user['email'])}")
    lines.append(f"💰 Баланс: {fmt_lessons(bal['balance'])}"
                 + (f" (под записи: {fmt_lessons(bal['reserved'])})" if bal["reserved"] else ""))
    lines.append(f"🔗 Ссылка на урок: {h(user['lesson_link'])}" if user["lesson_link"]
                 else "🔗 Ссылка на урок: общая из настроек")
    lines.append("")
    lines.append("Ближайшие уроки:" if lessons else "Записей нет.")
    lines += [f"• {fmt_dt(lesson['start_at'], config.tz)}" for lesson in lessons]

    kb = InlineKeyboardBuilder()
    kb.button(text="💰 Изменить баланс", callback_data=StudentCb(user_id=user["id"], action="balance"))
    kb.button(text="🔗 Ссылка на урок", callback_data=StudentCb(user_id=user["id"], action="link"))
    if user["status"] == "approved":
        kb.button(text="🚫 Заблокировать", callback_data=StudentCb(user_id=user["id"], action="block"))
    elif user["status"] == "blocked":
        kb.button(text="↩️ Разблокировать", callback_data=StudentCb(user_id=user["id"], action="unblock"))
    kb.button(text="◀ К ученикам", callback_data=StudentsCb())
    kb.adjust(1)
    return "\n".join(lines), kb.as_markup()


@router.callback_query(StudentCb.filter(F.action == "view"))
async def student_view(callback: CallbackQuery, callback_data: StudentCb,
                       pool: asyncpg.Pool, config: Config):
    user = await repo.get_user(pool, callback_data.user_id)
    if user is None:
        await callback.answer("Ученик не найден", show_alert=True)
        return
    text, markup = await _student_view(pool, config, user)
    await callback.message.edit_text(text, reply_markup=markup)
    await callback.answer()


@router.callback_query(StudentCb.filter(F.action.in_({"block", "unblock"})))
async def student_block(callback: CallbackQuery, callback_data: StudentCb, pool: asyncpg.Pool,
                        config: Config):
    new_status = "blocked" if callback_data.action == "block" else "approved"
    user = await repo.set_user_status(pool, callback_data.user_id, new_status)
    if user is None:
        await callback.answer("Ученик не найден", show_alert=True)
        return
    text, markup = await _student_view(pool, config, user)
    await callback.message.edit_text(text, reply_markup=markup)
    if new_status == "blocked":
        await callback.answer("Заблокирован(а). Уже сделанные записи остались — "
                              "при необходимости отмените их в расписании.", show_alert=True)
    else:
        await callback.answer("Разблокирован(а)")


@router.callback_query(StudentCb.filter(F.action == "link"))
async def link_edit_start(callback: CallbackQuery, callback_data: StudentCb, state: FSMContext,
                          pool: asyncpg.Pool):
    user = await repo.get_user(pool, callback_data.user_id)
    if user is None:
        await callback.answer("Ученик не найден", show_alert=True)
        return
    await state.set_state(EditLink.value)
    await state.update_data(user_id=user["id"])
    current = h(user["lesson_link"]) if user["lesson_link"] else "не задана (используется общая)"
    await callback.message.answer(
        f"Ссылка на урок для {name_with_username(user)}: {current}\n\n"
        "Пришлите ссылку на личный канал ученика. В Discord: правой кнопкой по каналу → "
        "«Копировать ссылку».\nБот будет присылать её в напоминании за час и в «📚 Мои уроки».\n\n"
        "«-» — убрать личную ссылку. /cancel — отмена",
        link_preview_options=NO_PREVIEW,
    )
    await callback.answer()


@router.message(EditLink.value, F.text, NOT_MENU)
async def link_edit_save(message: Message, state: FSMContext, pool: asyncpg.Pool, config: Config):
    value = message.text.strip()
    if value != "-" and (not value.startswith(("http://", "https://")) or len(value) > 500 or " " in value):
        await message.answer("Нужна ссылка, начинающаяся с https://. Попробуйте ещё раз или /cancel.")
        return
    user_id = (await state.get_data())["user_id"]
    await state.clear()
    user = await repo.set_user_lesson_link(pool, user_id, None if value == "-" else value)
    text, markup = await _student_view(pool, config, user)
    await message.answer("Сохранено ✅\n\n" + text, reply_markup=markup, link_preview_options=NO_PREVIEW)


@router.callback_query(StudentCb.filter(F.action == "balance"))
async def balance_edit_start(callback: CallbackQuery, callback_data: StudentCb, state: FSMContext,
                             pool: asyncpg.Pool):
    user = await repo.get_user(pool, callback_data.user_id)
    if user is None:
        await callback.answer("Ученик не найден", show_alert=True)
        return
    await state.set_state(EditBalance.value)
    await state.update_data(user_id=user["id"])
    await callback.message.answer(
        f"Баланс {name_with_username(user)}: {fmt_lessons(user['balance'])}\n\n"
        "Сколько уроков начислить или списать? Например:\n"
        "<code>+5</code> — оплатил наличными\n<code>-1</code> — пропустил без предупреждения\n"
        "Можно добавить причину через пробел: <code>+1 урок не состоялся</code>\n\n/cancel — отмена"
    )
    await callback.answer()


@router.message(EditBalance.value, F.text, NOT_MENU)
async def balance_edit_save(message: Message, state: FSMContext, pool: asyncpg.Pool,
                            config: Config, bot: Bot):
    number, _, note = message.text.strip().partition(" ")
    try:
        delta = parse_adjustment(number)
    except ValueError as e:
        await message.answer(f"{e}. Попробуйте ещё раз или /cancel.")
        return
    user_id = (await state.get_data())["user_id"]
    await state.clear()
    note = note.strip()[:200]
    new_balance = await repo.adjust_balance(pool, user_id, delta, note)
    user = await repo.get_user(pool, user_id)

    sign = "+" if delta > 0 else "−"
    if user["telegram_id"]:
        await safe_send(
            bot, user["telegram_id"],
            f"💰 Преподаватель {'начислил(а)' if delta > 0 else 'списал(а)'} {fmt_lessons(abs(delta))}"
            + (f" ({h(note)})" if note else "")
            + f".\nБаланс: <b>{fmt_lessons(new_balance)}</b>",
        )
    text, markup = await _student_view(pool, config, user)
    await message.answer(f"Готово: {sign}{fmt_lessons(abs(delta))} ✅\n\n{text}", reply_markup=markup)


# =====================================================================
# Оплаты
# =====================================================================

@router.message(F.text == BTN_PAYMENTS)
async def payments_cmd(message: Message, state: FSMContext, pool: asyncpg.Pool):
    await state.clear()
    pending = await repo.pending_payments(pool)
    if not pending:
        await message.answer("Новых заявок на оплату нет 👌\n\n"
                             "Начислить уроки вручную (например, за наличные) можно в карточке ученика: "
                             "👥 Ученики → имя → 💰 Изменить баланс.")
        return
    await message.answer(f"💳 Заявок на оплату: {len(pending)}")
    for p in pending:
        kb = InlineKeyboardBuilder()
        kb.button(text="✅ Оплачено", callback_data=PayCb(payment_id=p["id"], approve=True))
        kb.button(text="❌ Отклонить", callback_data=PayCb(payment_id=p["id"], approve=False))
        await message.answer(
            f"№{p['id']} · {name_with_username(p)}\n"
            f"{fmt_lessons(p['lessons'])} — <b>{fmt_money(p['amount'])}</b>",
            reply_markup=kb.as_markup(),
        )


@router.callback_query(PayCb.filter())
async def payment_decide(callback: CallbackQuery, callback_data: PayCb, pool: asyncpg.Pool, bot: Bot):
    p = await repo.decide_payment(pool, callback_data.payment_id, callback_data.approve)
    if p is None:
        await callback.answer("Эта заявка уже обработана", show_alert=True)
        with contextlib.suppress(TelegramBadRequest):
            await callback.message.edit_reply_markup(reply_markup=None)
        return

    summary = f"№{p['id']} · {name_with_username(p)} · {fmt_lessons(p['lessons'])} — {fmt_money(p['amount'])}"
    if p["status"] == "paid":
        await callback.message.edit_text(
            f"✅ Оплачено: {summary}\nБаланс ученика: {fmt_lessons(p['new_balance'])}"
        )
        await safe_send(
            bot, p["telegram_id"],
            f"✅ Оплата подтверждена! Зачислено: {fmt_lessons(p['lessons'])}.\n"
            f"Баланс: <b>{fmt_lessons(p['new_balance'])}</b>. Можно записываться — «📅 Записаться».",
        )
    else:
        await callback.message.edit_text(f"❌ Отклонено: {summary}")
        await safe_send(
            bot, p["telegram_id"],
            f"❌ Заявка на оплату №{p['id']} ({fmt_money(p['amount'])}) отклонена. "
            "Если это ошибка — напишите преподавателю.",
        )
    await callback.answer()


# =====================================================================
# Рассылка
# =====================================================================

@router.message(F.text == BTN_BROADCAST)
async def broadcast_start(message: Message, state: FSMContext, pool: asyncpg.Pool):
    await state.clear()
    count = len(await repo.broadcast_recipients(pool))
    if not count:
        await message.answer("Пока некому отправлять — нет одобренных учеников.")
        return
    await state.set_state(Broadcast.message)
    await message.answer(
        f"Отправьте сообщение для рассылки — его получат все ученики ({count}).\n"
        "Можно текст, фото, голосовое, видео или файл.\n\n/cancel — отмена"
    )


@router.message(Broadcast.message, NOT_MENU)
async def broadcast_preview(message: Message, state: FSMContext, pool: asyncpg.Pool):
    count = len(await repo.broadcast_recipients(pool))
    await state.update_data(chat_id=message.chat.id, message_id=message.message_id)
    await state.set_state(Broadcast.confirm)
    await message.answer(
        f"Ученики увидят сообщение выше ↑ так же, как вы. Отправить {count} ученикам?",
        reply_markup=confirm_kb("📣 Отправить", BroadcastCb(send=True),
                                BroadcastCb(send=False), no_text="✖️ Отмена"),
    )


@router.callback_query(Broadcast.confirm, BroadcastCb.filter())
async def broadcast_send(callback: CallbackQuery, callback_data: BroadcastCb, state: FSMContext,
                         pool: asyncpg.Pool, bot: Bot):
    data = await state.get_data()
    await state.clear()
    if not callback_data.send:
        await callback.message.edit_text("Рассылка отменена.")
        await callback.answer()
        return

    await callback.message.edit_text("Отправляю…")
    await callback.answer()
    recipients = await repo.broadcast_recipients(pool)
    ok = 0
    for chat_id in recipients:
        for _attempt in range(2):
            try:
                await bot.copy_message(chat_id, data["chat_id"], data["message_id"])
                ok += 1
                break
            except TelegramRetryAfter as e:
                await asyncio.sleep(e.retry_after)
            except (TelegramForbiddenError, TelegramBadRequest) as e:
                log.warning("Рассылка: не доставлено %s: %s", chat_id, e)
                break
        await asyncio.sleep(0.05)  # Telegram ограничивает ~30 сообщений в секунду

    failed = len(recipients) - ok
    text = f"✅ Рассылка отправлена: {ok} из {len(recipients)}."
    if failed:
        text += f"\nНе доставлено {failed} — скорее всего, ученик остановил бота."
    await callback.message.edit_text(text)


# =====================================================================
# Настройки
# =====================================================================

SETTINGS_META = {
    # key: (название, подсказка при вводе, тип)
    "price_per_hour": ("Цена урока (60 мин), $", "Сколько стоит один урок (60 минут) в долларах? Например: 17 или 17.5", "money"),
    "discount_from": ("Скидка от, уроков", "При покупке от скольких уроков давать скидку? 0 — без скидки.", "count"),
    "discount_percent": ("Скидка, %", "Какая скидка в процентах? Например: 10", "percent"),
    "payment_details": ("Как оплатить", "Напишите, как ученикам перевести деньги — это увидит ученик после заявки. "
                        "Например:\nBit / PayBox: 050-123-45-67 (Анна)\n«-» — убрать.", "text"),
    "require_balance": ("Запись только при оплаченном балансе", "", "bool"),
    "zoom_link": ("Общая ссылка на урок", "Пришлите ссылку, которую получат ученики без личной ссылки "
                  "(Zoom, Discord и т.п.). Личную ссылку ученика задают в его карточке: "
                  "👥 Ученики → имя → 🔗 Ссылка на урок.\n«-» — убрать.", "link"),
    "lesson_duration": ("Длительность урока по умолчанию, мин", "Сколько минут длится урок? Например: 60", "minutes"),
    "cancel_hours": ("Отмена учеником не позже, ч", "За сколько часов до урока ученик ещё может сам отменить запись? Например: 12", "hours"),
    "booking_lead_hours": ("Запись не позже, ч", "За сколько часов до начала закрывать запись на окно? Например: 3", "hours"),
    "teacher_contact": ("Контакт для учеников", "Как с вами связаться, если отменять через бота уже поздно? "
                        "Например: @username или телефон.\n«-» — убрать.", "text"),
}

# Допустимые диапазоны для числовых настроек
NUMBER_LIMITS = {"minutes": (15, 480), "hours": (0, 168), "count": (0, 200), "percent": (0, 90)}


def _setting_display(key: str, value: str) -> str:
    kind = SETTINGS_META[key][2]
    if kind == "bool":
        return "да" if value == "1" else "нет"
    if kind == "money":
        return fmt_money(value)
    return h(value) if value else "—"


async def _settings_view(pool) -> tuple[str, InlineKeyboardMarkup]:
    settings = await repo.get_settings(pool)
    lines = ["⚙️ <b>Настройки</b>\n"]
    kb = InlineKeyboardBuilder()
    for key, (title, _hint, kind) in SETTINGS_META.items():
        lines.append(f"<b>{title}:</b> {_setting_display(key, settings.get(key, ''))}")
        label = f"🔁 {title}" if kind == "bool" else f"✏️ {title}"
        kb.button(text=label, callback_data=SettingCb(key=key))
    close_button(kb)
    kb.adjust(1)
    return "\n".join(lines), kb.as_markup()


@router.message(F.text == BTN_SETTINGS)
async def settings_cmd(message: Message, state: FSMContext, pool: asyncpg.Pool):
    await state.clear()
    text, markup = await _settings_view(pool)
    await message.answer(text, reply_markup=markup, link_preview_options=NO_PREVIEW)


@router.callback_query(SettingCb.filter(F.key.in_({k for k, v in SETTINGS_META.items() if v[2] == "bool"})))
async def setting_toggle(callback: CallbackQuery, callback_data: SettingCb, pool: asyncpg.Pool):
    current = (await repo.get_settings(pool))[callback_data.key]
    await repo.set_setting(pool, callback_data.key, "0" if current == "1" else "1")
    text, markup = await _settings_view(pool)
    await callback.message.edit_text(text, reply_markup=markup, link_preview_options=NO_PREVIEW)
    await callback.answer("Сохранено")


@router.callback_query(SettingCb.filter(F.key.in_(set(SETTINGS_META))))
async def setting_edit(callback: CallbackQuery, callback_data: SettingCb, state: FSMContext):
    await state.set_state(EditSetting.value)
    await state.update_data(key=callback_data.key)
    await callback.message.answer(SETTINGS_META[callback_data.key][1] + "\n\n/cancel — отмена")
    await callback.answer()


@router.message(EditSetting.value, F.text, NOT_MENU)
async def setting_save(message: Message, state: FSMContext, pool: asyncpg.Pool):
    key = (await state.get_data())["key"]
    _title, _hint, kind = SETTINGS_META[key]
    value = message.text.strip()

    if kind in NUMBER_LIMITS:
        low, high = NUMBER_LIMITS[kind]
        if not value.isdigit() or not low <= int(value) <= high:
            await message.answer(f"Нужно целое число от {low} до {high}. Попробуйте ещё раз или /cancel.")
            return
    elif kind == "money":
        try:
            price = to_decimal(value.replace(",", ".").lstrip("$"))
            if not price.is_finite() or not 0 < price <= 10000:
                raise ValueError
        except (ArithmeticError, ValueError):
            await message.answer("Нужна сумма, например 17 или 17.5. Попробуйте ещё раз или /cancel.")
            return
        value = str(price.quantize(to_decimal("0.01")))
    elif value == "-":
        value = ""
    elif kind == "link" and not value.startswith(("http://", "https://")):
        await message.answer("Ссылка должна начинаться с https://. Попробуйте ещё раз или /cancel.")
        return
    elif len(value) > 500:
        await message.answer("Слишком длинно. Попробуйте ещё раз или /cancel.")
        return

    await repo.set_setting(pool, key, value)
    await state.clear()
    text, markup = await _settings_view(pool)
    note = ("\n\n<i>Это значение предлагается по умолчанию при открытии новых окон.</i>"
            if key == "lesson_duration" else "")
    await message.answer("Сохранено ✅\n\n" + text + note, reply_markup=markup,
                         link_preview_options=NO_PREVIEW)
