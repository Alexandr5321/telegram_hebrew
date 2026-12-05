"""Команды для всех: /start, регистрация, /cancel, /myid, /help."""

import contextlib

import asyncpg
from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message, ReplyKeyboardRemove
from aiogram.utils.keyboard import InlineKeyboardBuilder, ReplyKeyboardBuilder

from bot import repo
from bot.config import Config
from bot.keyboards import BTN_HELP, ApproveCb, CloseCb, student_menu, teacher_menu
from bot.ui import h, name_with_username, notify_teachers

router = Router(name="common")

STUDENT_HELP = (
    "<b>Как пользоваться ботом</b>\n\n"
    "📦 <b>Купить уроки</b> — выберите количество и отправьте заявку, затем переведите оплату. "
    "Когда преподаватель подтвердит, уроки появятся на балансе.\n"
    "📅 <b>Записаться</b> — выберите день и свободное время.\n"
    "📚 <b>Мои уроки</b> — ваши записи, ссылка на урок и отмена.\n"
    "💰 <b>Баланс</b> — сколько уроков оплачено и сколько уже под записи.\n"
    "📜 <b>История</b> — прошедшие уроки и пополнения.\n\n"
    "1 урок = 60 минут. Урок списывается с баланса после занятия. "
    "Я напомню об уроке за сутки и за час до начала — ссылка придёт вместе с напоминанием."
)

TEACHER_HELP = (
    "<b>Памятка преподавателя</b>\n\n"
    "➕ <b>Открыть окна</b> — выберите день, напишите время (например <code>10:00 11:30 18</code>), "
    "длительность и повтор на несколько недель.\n"
    "🗓 <b>Расписание</b> — неделя с учениками. Нажмите на урок, чтобы отменить его "
    "или записать ученика вручную.\n"
    "👥 <b>Ученики</b> — заявки, балансы, карточка ученика (изменить баланс, блокировка).\n"
    "💳 <b>Оплаты</b> — заявки учеников на покупку уроков: подтвердите, когда деньги пришли.\n"
    "📣 <b>Рассылка</b> — сообщение всем ученикам (текст, фото, голосовое, файл).\n"
    "⚙️ <b>Настройки</b> — цена, скидка, как оплатить, общая ссылка на урок, правила отмены.\n"
    "🔗 Личную ссылку ученика (например, его канал в Discord) задайте в карточке ученика.\n\n"
    "После урока уроки списываются с баланса ученика автоматически. "
    "Каждое утро пришлю список уроков на день. /cancel — выйти из любого действия."
)


class Registration(StatesGroup):
    name = State()


@router.message(CommandStart())
async def start(message: Message, state: FSMContext, pool: asyncpg.Pool, config: Config):
    await state.clear()
    if message.from_user.id in config.teacher_ids:
        await message.answer(
            "Шалом! 👋 Вы вошли как преподаватель.\n\n" + TEACHER_HELP,
            reply_markup=teacher_menu(),
        )
        return

    user = await repo.get_user_by_tg(pool, message.from_user.id)
    if user is None:
        kb = ReplyKeyboardBuilder()
        kb.button(text=message.from_user.full_name[:60])
        await state.set_state(Registration.name)
        await message.answer(
            "Шалом! 👋 Это бот для записи на уроки иврита.\n\n"
            "Как вас зовут? Напишите имя и фамилию или нажмите кнопку ниже.",
            reply_markup=kb.as_markup(resize_keyboard=True, one_time_keyboard=True),
        )
    elif user["status"] == "approved":
        await message.answer(
            f"С возвращением, {h(user['first_name'])}! 👋", reply_markup=student_menu()
        )
    elif user["status"] == "pending":
        await message.answer("Ваша заявка ещё у преподавателя. Я напишу, как только её одобрят 🙏")
    else:
        await message.answer("Запись через бота для вас закрыта. Свяжитесь с преподавателем напрямую.")


@router.message(Registration.name, F.text)
async def registration_name(
    message: Message, state: FSMContext, pool: asyncpg.Pool, config: Config, bot: Bot
):
    parts = message.text.strip().split(maxsplit=1)
    if not parts or len(message.text) > 60 or message.text.startswith("/"):
        await message.answer("Напишите, пожалуйста, имя и фамилию одной строкой (до 60 символов).")
        return

    status = "pending" if config.require_approval else "approved"
    user = await repo.create_tg_user(
        pool,
        telegram_id=message.from_user.id,
        username=message.from_user.username,
        first_name=parts[0],
        last_name=parts[1] if len(parts) > 1 else None,
        status=status,
    )
    await state.clear()

    if user["status"] == "approved":
        await message.answer(
            f"Приятно познакомиться, {h(user['first_name'])}! Теперь можно записаться на урок 👇",
            reply_markup=student_menu(),
        )
        await notify_teachers(bot, config, f"🆕 Новый ученик: {name_with_username(user)}")
        return

    await message.answer(
        "Спасибо! Заявка отправлена преподавателю. "
        "Как только её одобрят, я пришлю сообщение и можно будет записываться.",
        reply_markup=ReplyKeyboardRemove(),
    )
    kb = InlineKeyboardBuilder()
    kb.button(text="✅ Одобрить", callback_data=ApproveCb(user_id=user["id"], approve=True))
    kb.button(text="❌ Отклонить", callback_data=ApproveCb(user_id=user["id"], approve=False))
    await notify_teachers(
        bot, config,
        f"🆕 Заявка от нового ученика: {name_with_username(user)}",
        reply_markup=kb.as_markup(),
    )


@router.message(Command("cancel"))
@router.message(F.text.lower().in_({"отмена", "отменить"}), ~StateFilter(None))
async def cancel_action(message: Message, state: FSMContext, config: Config):
    had_state = await state.get_state() is not None
    await state.clear()
    is_teacher = message.from_user.id in config.teacher_ids
    await message.answer(
        "Действие отменено." if had_state else "Нечего отменять 🙂",
        reply_markup=teacher_menu() if is_teacher else None,
    )


@router.message(Command("myid"))
async def my_id(message: Message):
    await message.answer(f"Ваш Telegram ID: <code>{message.from_user.id}</code>")


@router.message(Command("help"))
@router.message(F.text == BTN_HELP)
async def help_cmd(message: Message, config: Config):
    if message.from_user.id in config.teacher_ids:
        await message.answer(TEACHER_HELP, reply_markup=teacher_menu())
    else:
        await message.answer(STUDENT_HELP)


@router.callback_query(CloseCb.filter())
async def close(callback: CallbackQuery):
    with contextlib.suppress(TelegramBadRequest):  # старые сообщения Telegram удалить не даёт
        await callback.message.delete()
    await callback.answer()


# ---------- последний роутер: всё, что не поймали остальные ----------

fallback_router = Router(name="fallback")


@fallback_router.message()
async def fallback(message: Message, pool: asyncpg.Pool, config: Config):
    if message.from_user.id in config.teacher_ids:
        await message.answer("Выберите действие в меню 👇", reply_markup=teacher_menu())
        return
    user = await repo.get_user_by_tg(pool, message.from_user.id)
    if user is None:
        await message.answer("Нажмите /start, чтобы начать.")
    elif user["status"] == "pending":
        await message.answer("Ваша заявка ещё у преподавателя. Я напишу, как только её одобрят 🙏")
    elif user["status"] == "blocked":
        await message.answer("Запись через бота для вас закрыта. Свяжитесь с преподавателем напрямую.")
    else:
        await message.answer("Выберите действие в меню 👇", reply_markup=student_menu())


@fallback_router.callback_query()
async def stale_callback(callback: CallbackQuery):
    await callback.answer("Эта кнопка больше не работает. Откройте меню заново.", show_alert=True)
