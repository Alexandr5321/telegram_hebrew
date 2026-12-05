import logging
from pathlib import Path

import asyncpg

log = logging.getLogger(__name__)

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"

# Любое число: блокировка не даёт двум процессам применять миграции одновременно
_MIGRATION_LOCK_ID = 2026120501


async def create_pool(database_url: str) -> asyncpg.Pool:
    return await asyncpg.create_pool(database_url, min_size=1, max_size=5)


async def apply_migrations(pool: asyncpg.Pool) -> list[str]:
    """Применяет новые файлы из migrations/ по порядку имён. Возвращает список применённых."""
    applied_now = []
    async with pool.acquire() as conn:
        await conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            " name TEXT PRIMARY KEY,"
            " applied_at TIMESTAMPTZ NOT NULL DEFAULT now())"
        )
        await conn.execute(f"SELECT pg_advisory_lock({_MIGRATION_LOCK_ID})")
        try:
            done = {r["name"] for r in await conn.fetch("SELECT name FROM schema_migrations")}
            for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
                if path.name in done:
                    continue
                log.info("Применяю миграцию %s", path.name)
                async with conn.transaction():
                    await conn.execute(path.read_text(encoding="utf-8"))
                    await conn.execute(
                        "INSERT INTO schema_migrations (name) VALUES ($1)", path.name
                    )
                applied_now.append(path.name)
        finally:
            await conn.execute(f"SELECT pg_advisory_unlock({_MIGRATION_LOCK_ID})")
    return applied_now
