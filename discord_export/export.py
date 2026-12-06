"""
Выгрузка материалов из Discord-сервера в SQLite.

Проходит по всем текстовым каналам, к которым у бота есть доступ,
и сохраняет сообщения владельца сервера: текст, ссылки, картинки и файлы.
Картинки и файлы скачиваются локально (ссылки Discord на вложения со временем протухают).
Повторный запуск безопасен: уже сохранённое пропускается, добавляется только новое.
"""
import os
import re
import sqlite3
import sys
from pathlib import Path

import discord
from dotenv import load_dotenv

URL_RE = re.compile(r"https?://\S+")

SCHEMA = """
CREATE TABLE IF NOT EXISTS materials (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id     INTEGER NOT NULL,
    channel_id   INTEGER NOT NULL,
    channel_name TEXT    NOT NULL,      -- канал = ученик
    message_id   INTEGER NOT NULL,
    part         INTEGER NOT NULL,      -- номер части внутри сообщения
    kind         TEXT    NOT NULL CHECK (kind IN ('text', 'link', 'image', 'file')),
    content      TEXT,                  -- текст сообщения или URL
    file_path    TEXT,                  -- локальный путь к картинке/файлу
    created_at   TEXT    NOT NULL,
    tags         TEXT,                  -- уровень/тема, заполним позже
    UNIQUE (message_id, part)
);
"""

INSERT_SQL = """
INSERT OR IGNORE INTO materials
    (guild_id, channel_id, channel_name, message_id, part, kind, content, file_path, created_at)
VALUES
    (:guild_id, :channel_id, :channel_name, :message_id, :part, :kind, :content, :file_path, :created_at)
"""


def insert(db: sqlite3.Connection, **row) -> int:
    """Возвращает 1, если запись новая, и 0, если уже была."""
    return db.execute(INSERT_SQL, row).rowcount


def safe_name(name: str) -> str:
    return re.sub(r"[^\w.\-]", "_", name)


async def save_message(msg, channel, guild, db, media_dir: Path) -> int:
    base = dict(
        guild_id=guild.id,
        channel_id=channel.id,
        channel_name=channel.name,
        message_id=msg.id,
        created_at=msg.created_at.isoformat(),
    )
    added = 0
    part = 0

    text = msg.content.strip()
    links = [u.rstrip(").,!?»\"'") for u in URL_RE.findall(text)]

    # Текст сохраняем целиком (вместе со ссылками, для контекста),
    # но только если в нём есть что-то кроме ссылок.
    if URL_RE.sub("", text).strip():
        added += insert(db, **base, part=part, kind="text", content=text, file_path=None)
        part += 1

    for url in links:
        added += insert(db, **base, part=part, kind="link", content=url, file_path=None)
        part += 1

    for att in msg.attachments:
        kind = "image" if (att.content_type or "").startswith("image/") else "file"
        folder = media_dir / str(channel.id)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{msg.id}_{part}_{safe_name(att.filename)}"
        if not path.exists():
            await att.save(path)
        added += insert(db, **base, part=part, kind=kind, content=att.url, file_path=str(path))
        part += 1

    return added


async def export_guild(guild, db, media_dir: Path, only_owner: bool) -> None:
    print(f"Сервер: {guild.name} (владелец id={guild.owner_id})")
    for channel in guild.text_channels:
        perms = channel.permissions_for(guild.me)
        if not (perms.view_channel and perms.read_message_history):
            print(f"  пропуск #{channel.name}: у бота нет доступа")
            continue

        new_parts = 0
        async for msg in channel.history(limit=None, oldest_first=True):
            if only_owner and msg.author.id != guild.owner_id:
                continue
            new_parts += await save_message(msg, channel, guild, db, media_dir)
        db.commit()
        print(f"  #{channel.name}: добавлено частей: {new_parts}")


def main() -> None:
    load_dotenv()
    token = os.getenv("DISCORD_TOKEN")
    if not token:
        sys.exit("Не найден DISCORD_TOKEN (положи его в файл .env)")

    db_path = os.getenv("DB_PATH", "materials.db")
    media_dir = Path(os.getenv("MEDIA_DIR", "media"))
    only_owner = os.getenv("ONLY_OWNER", "1") == "1"

    db = sqlite3.connect(db_path)
    db.executescript(SCHEMA)

    intents = discord.Intents.default()
    intents.message_content = True
    client = discord.Client(intents=intents)

    @client.event
    async def on_ready():
        print(f"Бот вошёл как {client.user}")
        try:
            if not client.guilds:
                print("Бот не добавлен ни на один сервер")
            for guild in client.guilds:
                await export_guild(guild, db, media_dir, only_owner)
            print(f"Готово. База: {db_path}, файлы: {media_dir}/")
        finally:
            db.close()
            await client.close()

    client.run(token, log_handler=None)


if __name__ == "__main__":
    main()
