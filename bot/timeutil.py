"""Разбор и форматирование дат. Чистые функции без Telegram и базы — их легко тестировать."""

import re
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

WEEKDAYS = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
MONTHS_GEN = [
    "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
]


def fmt_day(d: date) -> str:
    """'Вт 08.12'"""
    return f"{WEEKDAYS[d.weekday()]} {d:%d.%m}"


def fmt_day_long(d: date) -> str:
    """'вторник, 8 декабря' — для заголовков."""
    names = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]
    return f"{names[d.weekday()]}, {d.day} {MONTHS_GEN[d.month - 1]}"


def local(dt: datetime, tz: ZoneInfo) -> datetime:
    return dt.astimezone(tz)


def fmt_time(dt: datetime, tz: ZoneInfo) -> str:
    return f"{local(dt, tz):%H:%M}"


def fmt_dt(dt: datetime, tz: ZoneInfo) -> str:
    """'Вт 08.12 в 18:00'"""
    loc = local(dt, tz)
    return f"{fmt_day(loc.date())} в {loc:%H:%M}"


def relative_dt(dt: datetime, now: datetime, tz: ZoneInfo) -> str:
    """'сегодня в 18:00' / 'завтра в 18:00' / 'Вт 08.12 в 18:00'"""
    loc, today = local(dt, tz), local(now, tz).date()
    if loc.date() == today:
        return f"сегодня в {loc:%H:%M}"
    if loc.date() == today + timedelta(days=1):
        return f"завтра в {loc:%H:%M}"
    return fmt_dt(dt, tz)


_TIME_RE = re.compile(r"^(\d{1,2})(?:[:.](\d{2}))?$")


def parse_times(text: str) -> list[time]:
    """'10, 11:30 18.15' -> [10:00, 11:30, 18:15]. Бросает ValueError с понятным текстом."""
    tokens = [t for t in re.split(r"[\s,;]+", text.strip()) if t]
    if not tokens:
        raise ValueError("Не вижу ни одного времени. Пример: 10:00 11:30 18")
    result = set()
    for token in tokens:
        m = _TIME_RE.match(token)
        if not m:
            raise ValueError(f"Не понимаю время «{token}». Пример: 10:00 11:30 18")
        hour, minute = int(m.group(1)), int(m.group(2) or 0)
        if hour > 23 or minute > 59:
            raise ValueError(f"Такого времени не бывает: «{token}»")
        result.add(time(hour, minute))
    return sorted(result)


_DATE_RE = re.compile(r"^(\d{1,2})[./-](\d{1,2})(?:[./-](\d{2}|\d{4}))?$")


def parse_date(text: str, today: date) -> date:
    """'8.12', '08.12.2026', '8/12/26'. Без года — ближайшая такая дата не в прошлом."""
    m = _DATE_RE.match(text.strip())
    if not m:
        raise ValueError("Не понимаю дату. Напишите так: 08.12 или 08.12.2026")
    day, month, year = int(m.group(1)), int(m.group(2)), m.group(3)
    try:
        if year:
            y = int(year)
            return date(y + 2000 if y < 100 else y, month, day)
        d = date(today.year, month, day)
        return d if d >= today else date(today.year + 1, month, day)
    except ValueError:
        raise ValueError("Такой даты не существует") from None


def build_starts(day: date, times: list[time], weeks: int, tz: ZoneInfo) -> list[datetime]:
    """Все начала уроков: выбранные времена в этот день и ещё (weeks-1) недель вперёд.
    Местное время сохраняется и при переходе на летнее/зимнее время."""
    return [
        datetime.combine(day + timedelta(weeks=w), t, tzinfo=tz)
        for w in range(max(weeks, 1))
        for t in times
    ]


def week_bounds(now: datetime, tz: ZoneInfo, offset_weeks: int) -> tuple[datetime, datetime]:
    """Период из 7 дней начиная с сегодняшнего (offset 0), следующие 7 дней (offset 1) и т.д."""
    start_day = local(now, tz).date() + timedelta(weeks=offset_weeks)
    start = datetime.combine(start_day, time(0), tzinfo=tz)
    return start, start + timedelta(days=7)
