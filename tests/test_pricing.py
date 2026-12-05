from decimal import Decimal as D

import pytest

from bot.pricing import (
    calc_amount, fmt_lessons, fmt_money, fmt_num, parse_adjustment, parse_lessons,
)


def test_calc_amount_discount():
    assert calc_amount(D(5), D(17), 10, 10) == (D("85.00"), D("85.00"), 0)
    assert calc_amount(D(10), D(17), 10, 10) == (D("170.00"), D("153.00"), 10)
    assert calc_amount(D("12.5"), D("17.5"), 10, 15) == (D("218.75"), D("185.94"), 15)
    assert calc_amount(D(20), D(17), 0, 10) == (D("340.00"), D("340.00"), 0)  # 0 — скидки нет


def test_parse_lessons():
    assert parse_lessons("5") == D(5)
    assert parse_lessons(" 2,5 ") == D("2.5")
    for bad in ["0", "-1", "1.3", "abc", "1000", "nan", "inf"]:
        with pytest.raises(ValueError):
            parse_lessons(bad)


def test_parse_adjustment():
    assert parse_adjustment("+5") == D(5)
    assert parse_adjustment("-1,5") == D("-1.5")
    assert parse_adjustment("0.25") == D("0.25")
    for bad in ["0", "+", "1.1", "abc", "-1000"]:
        with pytest.raises(ValueError):
            parse_adjustment(bad)


def test_formatting():
    assert fmt_num(D("1.50")) == "1.5" and fmt_num(D("4.00")) == "4" and fmt_num(-0.75) == "-0.75"
    assert fmt_money(170) == "$170" and fmt_money(D("153.5")) == "$153.50"
    assert fmt_lessons(1) == "1 урок"
    assert fmt_lessons(D("1.5")) == "1.5 урока"
    assert fmt_lessons(3) == "3 урока"
    assert fmt_lessons(11) == "11 уроков"
    assert fmt_lessons(21) == "21 урок"
    assert fmt_lessons(0) == "0 уроков"
