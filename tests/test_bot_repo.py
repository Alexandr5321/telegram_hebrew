"""Тесты слоя базы бота. Нужен настоящий PostgreSQL: TEST_DATABASE_URL=postgresql://...
База будет очищена! В CI поднимается отдельный контейнер postgres."""

import asyncio
import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

asyncpg = pytest.importorskip("asyncpg")
DSN = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DSN, reason="TEST_DATABASE_URL не задан")

from bot import db, repo  # noqa: E402
from bot.repo import BookResult  # noqa: E402


def run(test_fn):
    async def wrapper():
        pool = await asyncpg.create_pool(DSN)
        try:
            await pool.execute(
                "DROP SCHEMA public CASCADE; CREATE SCHEMA public;"
            )
            await db.apply_migrations(pool)
            await test_fn(pool)
        finally:
            await pool.close()

    asyncio.run(wrapper())


def now():
    return datetime.now(timezone.utc).replace(microsecond=0)


async def student(pool, tg_id, name="Анна", status="approved"):
    return await repo.create_tg_user(pool, tg_id, f"user{tg_id}", name, None, status)


def test_migrations_are_idempotent():
    async def t(pool):
        assert await db.apply_migrations(pool) == []
        names = [r["name"] for r in await pool.fetch("SELECT name FROM schema_migrations")]
        assert names == ["001_init.sql", "002_telegram_bot.sql", "003_balance_payments.sql",
                         "004_student_lesson_link.sql"]
    run(t)


def test_new_users_are_pending_by_default():
    async def t(pool):
        row = await pool.fetchrow(
            "INSERT INTO users (email, password_hash, first_name) VALUES ('a@b.c', 'x', 'Site')"
            " RETURNING status"
        )
        assert row["status"] == "pending"
    run(t)


def test_add_slot_rejects_overlap():
    async def t(pool):
        start = now() + timedelta(days=2)
        assert await repo.add_slot(pool, start, 60) is not None
        assert await repo.add_slot(pool, start + timedelta(minutes=30), 60) is None
        assert await repo.add_slot(pool, start - timedelta(minutes=59), 60) is None
        assert await repo.add_slot(pool, start + timedelta(minutes=60), 60) is not None
        assert await repo.add_slot(pool, start - timedelta(minutes=60), 60) is not None
    run(t)


def test_booking_flow():
    async def t(pool):
        anna, boris = await student(pool, 1, "Анна"), await student(pool, 2, "Борис")
        lid = await repo.add_slot(pool, now() + timedelta(days=2), 60)

        res, _ = await repo.book(pool, anna["id"], lid, lead_hours=3)
        assert res is BookResult.OK
        assert (await repo.book(pool, anna["id"], lid, 3))[0] is BookResult.ALREADY
        assert (await repo.book(pool, boris["id"], lid, 3))[0] is BookResult.TAKEN

        free = await repo.free_slots(pool, 3, now() + timedelta(days=30))
        assert free == []
        upcoming = await repo.user_upcoming(pool, anna["id"])
        assert [r["id"] for r in upcoming] == [lid]

        sched = await repo.schedule(pool, now(), now() + timedelta(days=7))
        assert sched[0]["students"] == "Анна" and sched[0]["booked"] == 1

        # отмена освобождает окно, и его может занять другой
        status, _ = await repo.cancel_enrollment(pool, anna["id"], lid, min_hours=12)
        assert status == "ok"
        assert len(await repo.free_slots(pool, 3, now() + timedelta(days=30))) == 1
        assert (await repo.book(pool, boris["id"], lid, 3))[0] is BookResult.OK
        # повторная запись после отмены (строка уже есть в таблице)
        await repo.cancel_enrollment(pool, boris["id"], lid, 12)
        assert (await repo.book(pool, anna["id"], lid, 3))[0] is BookResult.OK
    run(t)


def test_booking_too_close_and_teacher_override():
    async def t(pool):
        anna = await student(pool, 1)
        lid = await repo.add_slot(pool, now() + timedelta(hours=2), 60)
        assert (await repo.book(pool, anna["id"], lid, 3))[0] is BookResult.UNAVAILABLE
        assert await repo.free_slots(pool, 3, now() + timedelta(days=1)) == []
        # преподаватель может записать ученика в любое будущее окно
        assert (await repo.book(pool, anna["id"], lid, 0))[0] is BookResult.OK
    run(t)


def test_cancel_too_late():
    async def t(pool):
        anna = await student(pool, 1)
        lid = await repo.add_slot(pool, now() + timedelta(hours=5), 60)
        await repo.book(pool, anna["id"], lid, 0)
        status, start_at = await repo.cancel_enrollment(pool, anna["id"], lid, min_hours=12)
        assert status == "too_late" and start_at is not None
        assert (await repo.cancel_enrollment(pool, anna["id"], 999, 12))[0] == "not_found"
    run(t)


def test_teacher_cancels_lesson():
    async def t(pool):
        anna = await student(pool, 1)
        lid = await repo.add_slot(pool, now() + timedelta(days=1), 60)
        await repo.book(pool, anna["id"], lid, 0)
        lesson, students = await repo.cancel_lesson(pool, lid)
        assert lesson["status"] == "cancelled"
        assert [s["telegram_id"] for s in students] == [1]
        assert await repo.user_upcoming(pool, anna["id"]) == []
        assert (await repo.cancel_lesson(pool, lid)) == (None, [])
        # на месте отменённого окна можно открыть новое
        assert await repo.add_slot(pool, lesson["start_at"], 60) is not None
    run(t)


def test_reminders_sent_once():
    async def t(pool):
        anna = await student(pool, 1)
        soon = await repo.add_slot(pool, now() + timedelta(minutes=40), 60)
        tomorrow = await repo.add_slot(pool, now() + timedelta(hours=20), 60)
        far = await repo.add_slot(pool, now() + timedelta(days=3), 60)
        for lid in (soon, tomorrow, far):
            await repo.book(pool, anna["id"], lid, 0)

        one_h = await repo.take_due_reminders(pool, "1h")
        assert [r["lesson_id"] for r in one_h] == [soon]
        # при записи меньше чем за сутки напоминание «за сутки» не нужно
        assert await repo.take_due_reminders(pool, "24h") == []
        assert await repo.take_due_reminders(pool, "1h") == []

        # сдвигаем «дальний» урок в окно 24 часов, как будто прошло время
        await pool.execute(
            "UPDATE lessons SET start_at = now() + interval '23 hours' WHERE id = $1", far
        )
        day = await repo.take_due_reminders(pool, "24h")
        assert [r["lesson_id"] for r in day] == [far]
        assert await repo.take_due_reminders(pool, "24h") == []
    run(t)


def test_students_and_broadcast():
    async def t(pool):
        a = await student(pool, 1, "Анна")
        await student(pool, 2, "Борис", status="pending")
        await student(pool, 3, "Вера", status="blocked")
        lid = await repo.add_slot(pool, now() + timedelta(days=1), 60)
        await repo.book(pool, a["id"], lid, 0)

        approved = await repo.list_students(pool, "approved")
        assert [(s["first_name"], s["upcoming"]) for s in approved] == [("Анна", 1)]
        assert await repo.broadcast_recipients(pool) == [1]

        pending = (await repo.list_students(pool, "pending"))[0]
        await repo.set_user_status(pool, pending["id"], "approved")
        assert sorted(await repo.broadcast_recipients(pool)) == [1, 2]
    run(t)


def test_settings():
    async def t(pool):
        s = await repo.get_settings(pool)
        assert s["lesson_duration"] == "60"
        await repo.set_setting(pool, "zoom_link", "https://zoom.us/j/1")
        await repo.set_setting(pool, "zoom_link", "https://zoom.us/j/2")
        assert (await repo.get_settings(pool))["zoom_link"] == "https://zoom.us/j/2"
    run(t)


def test_booking_requires_balance_and_reserves_it():
    async def t(pool):
        anna = await student(pool, 1)
        hour1 = await repo.add_slot(pool, now() + timedelta(days=2), 60)
        hour2 = await repo.add_slot(pool, now() + timedelta(days=3), 60)
        long = await repo.add_slot(pool, now() + timedelta(days=4), 90)

        assert (await repo.book(pool, anna["id"], hour1, 3, check_balance=True))[0] is BookResult.NO_BALANCE
        assert await repo.adjust_balance(pool, anna["id"], Decimal("2"), "тест") == Decimal("2")

        assert (await repo.book(pool, anna["id"], hour1, 3, check_balance=True))[0] is BookResult.OK
        # остался 1 свободный урок — на 90 минут (1.5) не хватит, на 60 хватит
        assert (await repo.book(pool, anna["id"], long, 3, check_balance=True))[0] is BookResult.NO_BALANCE
        assert (await repo.book(pool, anna["id"], hour2, 3, check_balance=True))[0] is BookResult.OK

        bal = await repo.user_balance(pool, anna["id"])
        assert (bal["balance"], bal["reserved"], bal["available"]) == (2, 2, 0)

        # отмена возвращает урок в доступные
        await repo.cancel_enrollment(pool, anna["id"], hour2, 12)
        assert (await repo.user_balance(pool, anna["id"]))["available"] == 1
        # преподаватель может записать и без баланса
        assert (await repo.book(pool, anna["id"], long, 0, check_balance=False))[0] is BookResult.OK
    run(t)


def test_payment_flow():
    async def t(pool):
        anna = await student(pool, 1)
        p1 = await repo.create_payment(pool, anna["id"], Decimal("10"), Decimal("153"))
        p2 = await repo.create_payment(pool, anna["id"], Decimal("3"), Decimal("51"))
        assert p1["status"] == "pending"
        assert len(await repo.pending_payments(pool)) == 2

        ok = await repo.decide_payment(pool, p1["id"], approve=True)
        assert ok["status"] == "paid" and ok["new_balance"] == 10 and ok["telegram_id"] == 1
        # повторное нажатие не начисляет второй раз
        assert await repo.decide_payment(pool, p1["id"], approve=True) is None

        rejected = await repo.decide_payment(pool, p2["id"], approve=False)
        assert rejected["status"] == "rejected" and rejected["new_balance"] is None
        assert (await repo.user_balance(pool, anna["id"]))["balance"] == 10
        assert await repo.pending_payments(pool) == []

        assert await repo.adjust_balance(pool, anna["id"], Decimal("-1.5"), "пропуск") == Decimal("8.5")
        _lessons, payments = await repo.user_history(pool, anna["id"])
        assert [p["kind"] for p in payments] == ["adjustment", "purchase"]
    run(t)


def test_finished_lessons_are_charged_once():
    async def t(pool):
        anna = await student(pool, 1)
        await repo.adjust_balance(pool, anna["id"], Decimal("2"), "")
        lid = await repo.add_slot(pool, now() + timedelta(days=1), 90)
        other = await repo.add_slot(pool, now() + timedelta(days=2), 60)
        await repo.book(pool, anna["id"], lid, 0)
        await repo.book(pool, anna["id"], other, 0)

        # урок «прошёл»
        await pool.execute(
            "UPDATE lessons SET start_at = now() - interval '2 hours' WHERE id = $1", lid
        )
        done = await repo.complete_finished(pool)
        assert len(done) == 1
        assert done[0]["lesson_id"] == lid and done[0]["charged"] == Decimal("1.5")
        assert done[0]["balance"] == Decimal("0.5") and done[0]["telegram_id"] == 1
        assert await repo.complete_finished(pool) == []

        # в расписании прошедший урок остаётся с именем ученика, а не «свободно»
        sched = await repo.schedule(pool, now() - timedelta(days=1), now() + timedelta(days=1))
        assert sched[0]["students"] == "Анна"
        lessons, _payments = await repo.user_history(pool, anna["id"])
        assert [r["charged"] for r in lessons] == [Decimal("1.5")]
        # в «Мои уроки» остался только будущий
        assert [r["id"] for r in await repo.user_upcoming(pool, anna["id"])] == [other]
    run(t)


def test_balance_can_go_negative_as_debt():
    async def t(pool):
        anna = await student(pool, 1)
        lid = await repo.add_slot(pool, now() + timedelta(days=1), 60)
        await repo.book(pool, anna["id"], lid, 0)  # записала преподавательница, баланс 0
        await pool.execute("UPDATE lessons SET start_at = now() - interval '3 hours' WHERE id = $1", lid)
        done = await repo.complete_finished(pool)
        assert done[0]["balance"] == Decimal("-1")
    run(t)


def test_student_lesson_link_in_reminders():
    async def t(pool):
        anna = await student(pool, 1)
        user = await repo.set_user_lesson_link(pool, anna["id"], "https://discord.com/channels/1/2")
        assert user["lesson_link"] == "https://discord.com/channels/1/2"
        lid = await repo.add_slot(pool, now() + timedelta(minutes=30), 60)
        await repo.book(pool, anna["id"], lid, 0)
        due = await repo.take_due_reminders(pool, "1h")
        assert due[0]["lesson_link"] == "https://discord.com/channels/1/2"
        assert (await repo.set_user_lesson_link(pool, anna["id"], None))["lesson_link"] is None
    run(t)
