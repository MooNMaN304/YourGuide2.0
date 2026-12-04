"""Одна минимальная миграция для SQLite-разработки: venue.vk_screen_name/tg_username.

create_all не умеет ALTER — новые колонки на существующей БД добавляем вручную.
В Postgres это сделает alembic; здесь — только dev-база.

    python -m scripts.migrate_dev
"""

import sys

from sqlalchemy import inspect, text

from src.db.session import engine
from src.logger import get_logger, setup_logging

logger = get_logger(__name__)


def add_column_if_missing(table: str, column: str, ddl: str) -> None:
    insp = inspect(engine)
    existing = {c["name"] for c in insp.get_columns(table)}
    if column in existing:
        logger.info("%s.%s уже есть", table, column)
        return
    with engine.begin() as conn:
        conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}"))
    logger.info("%s.%s добавлена", table, column)


def main() -> int:
    setup_logging()
    tables = inspect(engine).get_table_names()
    if "venue" not in tables:
        logger.info("таблицы venue ещё нет — create_all создаст её целиком")

    add_column_if_missing("venue", "vk_screen_name", "VARCHAR(100)")
    add_column_if_missing("venue", "tg_username", "VARCHAR(100)")
    with engine.begin() as conn:
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_venue_vk_screen_name ON venue (vk_screen_name)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_venue_tg_username ON venue (tg_username)"))

    # ── Название заведения от модели (даже если его нет в справочнике) ──
    add_column_if_missing("event", "venue_name_raw", "VARCHAR(300)")
    add_column_if_missing("event", "post_text_override", "TEXT")
    with engine.begin() as conn:
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_event_venue_name_raw ON event (venue_name_raw)"))

    # ── Живость источников (правила фильтрации до LLM) ────────
    # Дефолт — имя члена Enum (SQLAlchemy хранит имена, не значения)
    add_column_if_missing("source", "activity", "VARCHAR(10) NOT NULL DEFAULT 'UNKNOWN'")
    add_column_if_missing("source", "last_post_at", "DATETIME")
    add_column_if_missing("source", "blocked_reason", "VARCHAR(500)")
    add_column_if_missing("source", "reviewed", "BOOLEAN NOT NULL DEFAULT 0")
    with engine.begin() as conn:
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_source_activity ON source (activity)"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
