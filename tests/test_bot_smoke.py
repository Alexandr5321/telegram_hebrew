"""Проверяет, что бот собирается: все модули импортируются, роутеры подключаются,
callback-данные укладываются в лимит Telegram (64 байта)."""

import pytest

pytest.importorskip("aiogram")

from aiogram import Dispatcher  # noqa: E402

from bot import keyboards as kb  # noqa: E402
from bot.handlers import common, student, teacher  # noqa: E402


def test_routers_attach_to_dispatcher():
    dp = Dispatcher()
    dp.include_routers(common.router, teacher.router, student.router, common.fallback_router)
    assert len(teacher.router.message.handlers) > 5
    assert len(student.router.callback_query.handlers) > 3


def test_main_module_imports():
    import bot.__main__  # noqa: F401


@pytest.mark.parametrize("cb", [
    kb.BookDayCb(day="2026-12-08"),
    kb.BookSlotCb(lesson_id=2_000_000_000, confirm=True),
    kb.MyCancelCb(lesson_id=2_000_000_000, confirm=True),
    kb.ApproveCb(user_id=2_000_000_000, approve=False),
    kb.AssignCb(lesson_id=2_000_000_000, user_id=2_000_000_000),
    kb.LessonCb(lesson_id=2_000_000_000, action="cancel_ok"),
    kb.SettingCb(key="booking_lead_hours"),
    kb.StudentCb(user_id=2_000_000_000, action="balance"),
    kb.StudentCb(user_id=2_000_000_000, action="link"),
    kb.BuyCb(lessons="other"),
    kb.BuyConfirmCb(lessons="187.5"),
    kb.PayCb(payment_id=2_000_000_000, approve=True),
    kb.DurationCb(minutes=90),
])
def test_callback_data_roundtrip(cb):
    packed = cb.pack()
    assert len(packed.encode()) <= 64
    assert type(cb).unpack(packed) == cb


def test_menus_build():
    assert kb.student_menu().keyboard
    assert kb.teacher_menu().keyboard
