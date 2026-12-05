from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardMarkup, ReplyKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder, ReplyKeyboardBuilder

# ---------- главное меню ----------

BTN_BOOK = "📅 Записаться"
BTN_MY = "📚 Мои уроки"
BTN_BALANCE = "💰 Баланс"
BTN_BUY = "📦 Купить уроки"
BTN_HISTORY = "📜 История"
BTN_HELP = "❓ Помощь"

BTN_SLOTS = "➕ Открыть окна"
BTN_SCHEDULE = "🗓 Расписание"
BTN_STUDENTS = "👥 Ученики"
BTN_BROADCAST = "📣 Рассылка"
BTN_PAYMENTS = "💳 Оплаты"
BTN_SETTINGS = "⚙️ Настройки"

TEACHER_BUTTONS = {BTN_SLOTS, BTN_SCHEDULE, BTN_STUDENTS, BTN_PAYMENTS, BTN_BROADCAST, BTN_SETTINGS}
STUDENT_BUTTONS = {BTN_BOOK, BTN_MY, BTN_BALANCE, BTN_BUY, BTN_HISTORY, BTN_HELP}


def student_menu() -> ReplyKeyboardMarkup:
    kb = ReplyKeyboardBuilder()
    for text in (BTN_BOOK, BTN_MY, BTN_BALANCE, BTN_BUY, BTN_HISTORY, BTN_HELP):
        kb.button(text=text)
    kb.adjust(2, 2, 2)
    return kb.as_markup(resize_keyboard=True)


def teacher_menu() -> ReplyKeyboardMarkup:
    kb = ReplyKeyboardBuilder()
    for text in (BTN_SCHEDULE, BTN_SLOTS, BTN_STUDENTS, BTN_PAYMENTS, BTN_BROADCAST, BTN_SETTINGS):
        kb.button(text=text)
    kb.adjust(2, 2, 2)
    return kb.as_markup(resize_keyboard=True)


# ---------- callback-данные ----------
# Префиксы короткие: у Telegram лимит 64 байта на callback_data.

class CloseCb(CallbackData, prefix="x"):
    pass


# ученик
class BookDaysCb(CallbackData, prefix="bd"):
    pass


class BookDayCb(CallbackData, prefix="bday"):
    day: str  # ISO-дата


class BookSlotCb(CallbackData, prefix="bs"):
    lesson_id: int
    confirm: bool = False


class MyCancelCb(CallbackData, prefix="mc"):
    lesson_id: int
    confirm: bool = False


class BuyCb(CallbackData, prefix="by"):
    lessons: str  # число уроков ("10", "2.5") или "other"


class BuyConfirmCb(CallbackData, prefix="bk"):
    lessons: str


# преподаватель
class ApproveCb(CallbackData, prefix="ap"):
    user_id: int
    approve: bool


class NewSlotDayCb(CallbackData, prefix="nd"):
    day: str  # ISO-дата или "other"


class DurationCb(CallbackData, prefix="du"):
    minutes: int


class RepeatCb(CallbackData, prefix="rp"):
    weeks: int


class PayCb(CallbackData, prefix="py"):
    payment_id: int
    approve: bool


class SchedCb(CallbackData, prefix="sc"):
    week: int


class LessonCb(CallbackData, prefix="ls"):
    lesson_id: int
    action: str = "view"  # view | cancel | cancel_ok | assign


class AssignCb(CallbackData, prefix="as"):
    lesson_id: int
    user_id: int


class StudentsCb(CallbackData, prefix="st"):
    pass


class StudentCb(CallbackData, prefix="su"):
    user_id: int
    action: str = "view"  # view | block | unblock | balance | link


class BroadcastCb(CallbackData, prefix="bc"):
    send: bool


class SettingCb(CallbackData, prefix="se"):
    key: str


def close_button(kb: InlineKeyboardBuilder, text: str = "✖️ Закрыть") -> None:
    kb.button(text=text, callback_data=CloseCb())


def confirm_kb(yes_text: str, yes_cb: CallbackData, no_cb: CallbackData | None = None,
               no_text: str = "◀ Назад") -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=yes_text, callback_data=yes_cb)
    kb.button(text=no_text, callback_data=no_cb or CloseCb())
    kb.adjust(1)
    return kb.as_markup()
