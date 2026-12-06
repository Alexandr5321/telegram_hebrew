from datetime import date, datetime, time, timezone
from zoneinfo import ZoneInfo

import pytest

from bot.timeutil import (
    build_starts, fmt_dt, parse_date, parse_times, relative_dt, week_bounds,
)

TZ = ZoneInfo("Asia/Jerusalem")


def test_parse_times():
    assert parse_times("10, 11:30 18.15;9") == [time(9), time(10), time(11, 30), time(18, 15)]
    assert parse_times("10 10:00") == [time(10)]
    for bad in ["", "25", "10:61", "abc", "10:5"]:
        with pytest.raises(ValueError):
            parse_times(bad)


def test_parse_date():
    today = date(2026, 12, 5)
    assert parse_date("8.12", today) == date(2026, 12, 8)
    assert parse_date("05.12", today) == date(2026, 12, 5)
    assert parse_date("3.01", today) == date(2027, 1, 3)  # уже прошло — следующий год
    assert parse_date("08.12.2027", today) == date(2027, 12, 8)
    assert parse_date("8/1/27", today) == date(2027, 1, 8)
    for bad in ["31.02", "завтра", "1.13"]:
        with pytest.raises(ValueError):
            parse_date(bad, today)


def test_build_starts_keeps_local_time_across_dst():
    # В Израиле переход на летнее время — в пятницу перед последним воскресеньем марта
    starts = build_starts(date(2027, 3, 18), [time(18)], weeks=3, tz=TZ)
    assert [s.astimezone(TZ).hour for s in starts] == [18, 18, 18]
    assert len({s.utcoffset() for s in starts}) == 2


def test_formatting():
    dt = datetime(2026, 12, 8, 16, 0, tzinfo=timezone.utc)  # 18:00 по Израилю
    assert fmt_dt(dt, TZ) == "Вт 08.12 в 18:00"
    now = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)
    assert relative_dt(dt, now, TZ) == "завтра в 18:00"
    assert relative_dt(dt, dt, TZ) == "сегодня в 18:00"


def test_week_bounds():
    now = datetime(2026, 12, 5, 22, 30, tzinfo=timezone.utc)  # уже 6 декабря по Израилю
    start, end = week_bounds(now, TZ, 1)
    assert start.date() == date(2026, 12, 13) and (end - start).days == 7
