"""Миграции для SQLite: догоняем схему до кода.

create_all не умеет ALTER — новые колонки на существующей БД добавляем
вручную. В Postgres это сделает alembic; здесь — только dev и сервер на SQLite.

Скрипт безопасно запускается сколько угодно раз:
- если таблиц ещё нет — сначала создаёт их через create_all;
- колонки, которые уже есть, не трогает;
- индексы создаёт через IF NOT EXISTS.

    python -m scripts.migrate_dev
"""

import sys

from sqlalchemy import inspect, text

import src.models  # noqa: F401 — регистрирует все таблицы в метадате
from src.db.base import Base
from src.db.session import engine
from src.logger import get_logger, setup_logging

logger = get_logger(__name__)


def add_column_if_missing(table: str, column: str, ddl: str) -> None:
    """Добавить колонку, если таблица существует и колонки ещё нет."""
    if table not in inspect(engine).get_table_names():
        logger.info("%s: таблицы нет, create_all её создаст целиком", table)
        return
    existing = {c["name"] for c in inspect(engine).get_columns(table)}
    if column in existing:
        logger.info("%s.%s уже есть", table, column)
        return
    with engine.begin() as conn:
        conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}"))
    logger.info("%s.%s добавлена", table, column)


def create_index(sql: str) -> None:
    """Создать индекс. Ошибка не критична: индекс — оптимизация, не данные."""
    try:
        with engine.begin() as conn:
            conn.execute(text(sql))
    except Exception as exc:  # noqa: BLE001 — отсутствие индекса не повод падать
        logger.warning("Индекс не создан (%s): %s", sql[:60], exc)


def main() -> int:
    setup_logging()

    # Первый шаг: создать то, чего нет. На пустой базе это создаёт всё.
    # Без этого ALTER падал с NoSuchTableError: venue.
    existing = inspect(engine).get_table_names()
    if existing:
        logger.info("Таблиц уже есть: %d — досоздаю недостающие", len(existing))
    else:
        logger.info("База пустая — создаю таблицы по моделям")
    Base.metadata.create_all(engine)

    add_column_if_missing("venue", "vk_screen_name", "VARCHAR(100)")
    add_column_if_missing("venue", "tg_username", "VARCHAR(100)")
    add_column_if_missing("venue", "aliases", "VARCHAR(1000)")
    create_index("CREATE INDEX IF NOT EXISTS ix_venue_vk_screen_name ON venue (vk_screen_name)")
    create_index("CREATE INDEX IF NOT EXISTS ix_venue_tg_username ON venue (tg_username)")

    # ── Название заведения от модели (даже если его нет в справочнике) ──
    add_column_if_missing("event", "venue_name_raw", "VARCHAR(300)")
    add_column_if_missing("event", "venue_address_raw", "VARCHAR(300)")
    add_column_if_missing("event", "ticket_url", "VARCHAR(1000)")
    add_column_if_missing("event", "venue_unlisted", "BOOLEAN NOT NULL DEFAULT 0")
    add_column_if_missing("event", "is_long", "BOOLEAN NOT NULL DEFAULT 0")
    create_index("CREATE INDEX IF NOT EXISTS ix_event_is_long ON event (is_long)")
    add_column_if_missing("event", "post_text_override", "TEXT")
    create_index("CREATE INDEX IF NOT EXISTS ix_event_venue_name_raw ON event (venue_name_raw)")

    # ── Живость источников (правила фильтрации до LLM) ────────
    # Дефолт — имя члена Enum (SQLAlchemy хранит имена, не значения)
    add_column_if_missing("source", "activity", "VARCHAR(10) NOT NULL DEFAULT 'UNKNOWN'")
    add_column_if_missing("source", "last_post_at", "DATETIME")
    add_column_if_missing("source", "blocked_reason", "VARCHAR(500)")
    add_column_if_missing("source", "reviewed", "BOOLEAN NOT NULL DEFAULT 0")
    create_index("CREATE INDEX IF NOT EXISTS ix_source_activity ON source (activity)")

    final = sorted(inspect(engine).get_table_names())
    logger.info("Готово. Таблиц в базе: %d (%s)", len(final), ", ".join(final))
    return 0


if __name__ == "__main__":
    sys.exit(main())
