"""Цены и форматирование чисел. Чистые функции — без базы и Telegram."""

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

CENT = Decimal("0.01")


def to_decimal(value) -> Decimal:
    return value if isinstance(value, Decimal) else Decimal(str(value))


def calc_amount(lessons: Decimal, price: Decimal, discount_from: int,
                discount_percent: int) -> tuple[Decimal, Decimal, int]:
    """(полная сумма, к оплате, применённая скидка в %)."""
    full = (lessons * price).quantize(CENT, ROUND_HALF_UP)
    percent = discount_percent if discount_from and lessons >= discount_from else 0
    to_pay = (full * (100 - percent) / 100).quantize(CENT, ROUND_HALF_UP)
    return full, to_pay, percent


def parse_lessons(text: str) -> Decimal:
    """'5', '2.5', '2,5' -> Decimal. Шаг 0.5, от 0.5 до 200."""
    try:
        value = Decimal(text.strip().replace(",", "."))
    except InvalidOperation:
        raise ValueError("Нужно число, например 5 или 2.5") from None
    if not value.is_finite() or value <= 0 or value > 200 or (value * 2) % 1 != 0:
        raise ValueError("Количество уроков — от 0.5 до 200, с шагом 0.5")
    return value


def parse_adjustment(text: str) -> Decimal:
    """'+5', '5', '-1.5' -> Decimal (не ноль, шаг 0.25)."""
    try:
        value = Decimal(text.strip().replace(",", ".").replace(" ", ""))
    except InvalidOperation:
        raise ValueError("Нужно число со знаком, например +5 или -1") from None
    if not value.is_finite() or value == 0 or abs(value) > 500 or (value * 4) % 1 != 0:
        raise ValueError("Нужно число от -500 до 500 (не ноль), например +5 или -1.5")
    return value


def fmt_num(value) -> str:
    """1.50 -> '1.5', 4.00 -> '4', -0.75 -> '-0.75'"""
    text = f"{to_decimal(value):.2f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def fmt_money(value) -> str:
    """170 -> '$170', 153.5 -> '$153.50'"""
    value = to_decimal(value).quantize(CENT)
    return f"${value:.0f}" if value == value.to_integral() else f"${value:.2f}"


def lessons_word(value) -> str:
    """'урок', 'урока', 'уроков' — с учётом дробных чисел."""
    value = to_decimal(value)
    if value != value.to_integral():
        return "урока"
    n = abs(int(value))
    if n % 10 == 1 and n % 100 != 11:
        return "урок"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return "урока"
    return "уроков"


def fmt_lessons(value) -> str:
    """'1 урок', '1.5 урока', '10 уроков'"""
    return f"{fmt_num(value)} {lessons_word(value)}"
