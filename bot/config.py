import os
from dataclasses import dataclass
from zoneinfo import ZoneInfo


def _int_list(raw: str) -> frozenset[int]:
    return frozenset(int(x) for x in raw.replace(" ", "").split(",") if x)


@dataclass(frozen=True)
class Config:
    bot_token: str
    database_url: str
    teacher_ids: frozenset[int]
    tz: ZoneInfo
    require_approval: bool
    digest_hour: int


def load_config() -> Config:
    teacher_ids = _int_list(os.getenv("TEACHER_IDS", ""))
    if not teacher_ids:
        raise RuntimeError(
            "TEACHER_IDS не задан: укажите Telegram ID преподавателя (узнать можно у @userinfobot)"
        )
    return Config(
        bot_token=os.environ["TELEGRAM_BOT_TOKEN"],
        database_url=os.environ["DATABASE_URL"],
        teacher_ids=teacher_ids,
        tz=ZoneInfo(os.getenv("BOT_TIMEZONE", "Asia/Jerusalem")),
        require_approval=os.getenv("REQUIRE_APPROVAL", "1") == "1",
        digest_hour=int(os.getenv("DIGEST_HOUR", "8")),
    )
