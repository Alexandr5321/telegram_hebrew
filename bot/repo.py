"""Все запросы бота к базе. Хендлеры не пишут SQL сами — только вызывают функции отсюда."""

from datetime import datetime
from enum import Enum

import asyncpg

DEFAULT_SETTINGS = {
    "zoom_link": "",             # постоянная ссылка на Zoom-комнату преподавателя
    "lesson_duration": "60",     # длительность урока по умолчанию, минут
    "cancel_hours": "12",        # ученик может сам отменить урок не позже чем за N часов
    "booking_lead_hours": "3",   # записаться можно не позже чем за N часов до начала
    "teacher_contact": "",       # @username или телефон — показываем, если отменить уже поздно
}


# ---------- настройки ----------

async def get_settings(pool: asyncpg.Pool) -> dict[str, str]:
    rows = await pool.fetch("SELECT key, value FROM settings")
    result = dict(DEFAULT_SETTINGS)
    result.update({r["key"]: r["value"] for r in rows})
    return result


async def set_setting(pool: asyncpg.Pool, key: str, value: str) -> None:
    await pool.execute(
        "INSERT INTO settings (key, value) VALUES ($1, $2)"
        " ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
        key, value,
    )


# ---------- ученики ----------

async def get_user(pool: asyncpg.Pool, user_id: int):
    return await pool.fetchrow("SELECT * FROM users WHERE id = $1", user_id)


async def get_user_by_tg(pool: asyncpg.Pool, telegram_id: int):
    return await pool.fetchrow("SELECT * FROM users WHERE telegram_id = $1", telegram_id)


async def create_tg_user(
    pool: asyncpg.Pool,
    telegram_id: int,
    username: str | None,
    first_name: str,
    last_name: str | None,
    status: str,
):
    return await pool.fetchrow(
        """
        INSERT INTO users (telegram_id, telegram_username, first_name, last_name, status)
        VALUES ($1, $2, $3, $4, $5)
        ON CONFLICT (telegram_id) DO UPDATE
            SET telegram_username = EXCLUDED.telegram_username
        RETURNING *
        """,
        telegram_id, username, first_name, last_name, status,
    )


async def set_user_status(pool: asyncpg.Pool, user_id: int, status: str):
    return await pool.fetchrow(
        "UPDATE users SET status = $2 WHERE id = $1 RETURNING *", user_id, status
    )


async def list_students(pool: asyncpg.Pool, status: str):
    return await pool.fetch(
        """
        SELECT u.*,
               (SELECT count(*)
                  FROM lesson_enrollments e
                  JOIN lessons l ON l.id = e.lesson_id
                 WHERE e.user_id = u.id
                   AND e.status = 'active'
                   AND l.status = 'scheduled'
                   AND l.start_at > now()) AS upcoming
          FROM users u
         WHERE u.status = $1
         ORDER BY u.first_name, u.last_name
        """,
        status,
    )


async def broadcast_recipients(pool: asyncpg.Pool) -> list[int]:
    rows = await pool.fetch(
        "SELECT telegram_id FROM users"
        " WHERE status = 'approved' AND is_active AND telegram_id IS NOT NULL"
    )
    return [r["telegram_id"] for r in rows]


# ---------- окна (уроки) ----------

async def add_slot(
    pool: asyncpg.Pool, start_at: datetime, duration_min: int, title: str = "Урок иврита"
) -> int | None:
    """Создаёт окно. Возвращает id или None, если время пересекается с другим уроком."""
    return await pool.fetchval(
        """
        INSERT INTO lessons (start_at, duration_min, title)
        SELECT $1::timestamptz, $2::int, $3::text
         WHERE NOT EXISTS (
            SELECT 1 FROM lessons
             WHERE status = 'scheduled'
               AND start_at < $1::timestamptz + make_interval(mins => $2::int)
               AND start_at + make_interval(mins => duration_min) > $1::timestamptz
         )
        RETURNING id
        """,
        start_at, duration_min, title,
    )


async def free_slots(pool: asyncpg.Pool, lead_hours: int, until: datetime):
    return await pool.fetch(
        """
        SELECT l.id, l.start_at, l.duration_min
          FROM lessons l
         WHERE l.status = 'scheduled'
           AND l.start_at > now() + make_interval(hours => $1::int)
           AND l.start_at < $2::timestamptz
           AND (SELECT count(*) FROM lesson_enrollments e
                 WHERE e.lesson_id = l.id AND e.status = 'active') < l.capacity
         ORDER BY l.start_at
        """,
        lead_hours, until,
    )


class BookResult(Enum):
    OK = "ok"
    ALREADY = "already"          # ученик уже записан на это окно
    TAKEN = "taken"              # окно занял кто-то другой
    UNAVAILABLE = "unavailable"  # окно отменено, прошло или слишком близко


async def book(pool: asyncpg.Pool, user_id: int, lesson_id: int, lead_hours: int):
    """Записывает ученика на окно. lead_hours=0 — для записи преподавателем."""
    async with pool.acquire() as conn:
        async with conn.transaction():
            lesson = await conn.fetchrow(
                """
                SELECT *, start_at > now() + make_interval(hours => $2::int) AS bookable
                  FROM lessons WHERE id = $1 FOR UPDATE
                """,
                lesson_id, lead_hours,
            )
            if lesson is None or lesson["status"] != "scheduled" or not lesson["bookable"]:
                return BookResult.UNAVAILABLE, lesson

            mine = await conn.fetchval(
                "SELECT status FROM lesson_enrollments WHERE lesson_id = $1 AND user_id = $2",
                lesson_id, user_id,
            )
            if mine == "active":
                return BookResult.ALREADY, lesson

            taken = await conn.fetchval(
                "SELECT count(*) FROM lesson_enrollments"
                " WHERE lesson_id = $1 AND status = 'active'",
                lesson_id,
            )
            if taken >= lesson["capacity"]:
                return BookResult.TAKEN, lesson

            # Если до урока меньше суток, напоминание «за сутки» уже не нужно
            await conn.execute(
                """
                INSERT INTO lesson_enrollments (user_id, lesson_id, status, reminded_24h)
                VALUES ($1, $2, 'active', $3::timestamptz - now() < interval '24 hours')
                ON CONFLICT (user_id, lesson_id) DO UPDATE
                    SET status = 'active',
                        cancelled_at = NULL,
                        created_at = now(),
                        reminded_24h = EXCLUDED.reminded_24h,
                        reminded_1h = FALSE
                """,
                user_id, lesson_id, lesson["start_at"],
            )
            return BookResult.OK, lesson


async def user_upcoming(pool: asyncpg.Pool, user_id: int):
    return await pool.fetch(
        """
        SELECT l.id, l.start_at, l.duration_min, l.zoom_link
          FROM lessons l
          JOIN lesson_enrollments e ON e.lesson_id = l.id
         WHERE e.user_id = $1
           AND e.status = 'active'
           AND l.status = 'scheduled'
           AND l.start_at + make_interval(mins => l.duration_min) > now()
         ORDER BY l.start_at
        """,
        user_id,
    )


async def cancel_enrollment(pool: asyncpg.Pool, user_id: int, lesson_id: int, min_hours: int):
    """Отмена учеником. Возвращает ('ok' | 'too_late' | 'not_found', start_at)."""
    start_at = await pool.fetchval(
        """
        UPDATE lesson_enrollments e
           SET status = 'cancelled', cancelled_at = now()
          FROM lessons l
         WHERE l.id = e.lesson_id
           AND e.user_id = $1
           AND e.lesson_id = $2
           AND e.status = 'active'
           AND l.status = 'scheduled'
           AND l.start_at > now() + make_interval(hours => $3::int)
        RETURNING l.start_at
        """,
        user_id, lesson_id, min_hours,
    )
    if start_at is not None:
        return "ok", start_at

    start_at = await pool.fetchval(
        """
        SELECT l.start_at FROM lessons l
          JOIN lesson_enrollments e ON e.lesson_id = l.id
         WHERE e.user_id = $1 AND e.lesson_id = $2
           AND e.status = 'active' AND l.status = 'scheduled'
        """,
        user_id, lesson_id,
    )
    return ("too_late", start_at) if start_at is not None else ("not_found", None)


async def schedule(pool: asyncpg.Pool, start: datetime, end: datetime):
    """Окна преподавателя за период, с именами записанных учеников."""
    return await pool.fetch(
        """
        SELECT l.id, l.start_at, l.duration_min, l.capacity,
               count(u.id) AS booked,
               coalesce(string_agg(concat_ws(' ', u.first_name, u.last_name), ', '
                                   ORDER BY e.created_at), '') AS students
          FROM lessons l
          LEFT JOIN lesson_enrollments e ON e.lesson_id = l.id AND e.status = 'active'
          LEFT JOIN users u ON u.id = e.user_id
         WHERE l.status = 'scheduled'
           AND l.start_at >= $1::timestamptz
           AND l.start_at < $2::timestamptz
         GROUP BY l.id
         ORDER BY l.start_at
        """,
        start, end,
    )


async def get_lesson(pool: asyncpg.Pool, lesson_id: int):
    return await pool.fetchrow("SELECT * FROM lessons WHERE id = $1", lesson_id)


async def lesson_students(pool: asyncpg.Pool, lesson_id: int):
    return await pool.fetch(
        """
        SELECT u.* FROM users u
          JOIN lesson_enrollments e ON e.user_id = u.id
         WHERE e.lesson_id = $1 AND e.status = 'active'
         ORDER BY e.created_at
        """,
        lesson_id,
    )


async def cancel_lesson(pool: asyncpg.Pool, lesson_id: int):
    """Преподаватель отменяет окно. Возвращает (lesson | None, затронутые ученики)."""
    async with pool.acquire() as conn:
        async with conn.transaction():
            lesson = await conn.fetchrow(
                "UPDATE lessons SET status = 'cancelled'"
                " WHERE id = $1 AND status = 'scheduled' RETURNING *",
                lesson_id,
            )
            if lesson is None:
                return None, []
            students = await conn.fetch(
                """
                UPDATE lesson_enrollments e
                   SET status = 'cancelled', cancelled_at = now()
                  FROM users u
                 WHERE u.id = e.user_id AND e.lesson_id = $1 AND e.status = 'active'
                RETURNING u.id, u.telegram_id, u.first_name, u.last_name
                """,
                lesson_id,
            )
            return lesson, students


async def take_due_reminders(pool: asyncpg.Pool, kind: str):
    """
    Находит записи, по которым пора напомнить, и сразу помечает их отправленными
    (лучше потерять одно напоминание при сбое, чем прислать дубль).
    kind: '1h' — урок в ближайший час; '24h' — урок в ближайшие сутки, но не в ближайший час.
    """
    if kind == "1h":
        set_clause = "reminded_1h = TRUE, reminded_24h = TRUE"
        where = ("NOT e.reminded_1h AND l.start_at > now()"
                 " AND l.start_at <= now() + interval '1 hour'")
    elif kind == "24h":
        set_clause = "reminded_24h = TRUE"
        where = ("NOT e.reminded_24h AND l.start_at > now() + interval '1 hour'"
                 " AND l.start_at <= now() + interval '24 hours'")
    else:
        raise ValueError(kind)

    return await pool.fetch(
        f"""
        UPDATE lesson_enrollments e
           SET {set_clause}
          FROM lessons l, users u
         WHERE l.id = e.lesson_id
           AND u.id = e.user_id
           AND e.status = 'active'
           AND l.status = 'scheduled'
           AND u.telegram_id IS NOT NULL
           AND {where}
        RETURNING u.telegram_id, u.first_name, l.id AS lesson_id, l.start_at, l.zoom_link
        """
    )
