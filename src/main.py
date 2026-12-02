"""Точка входа: проверка соединений, затем запуск планировщика.

Пока умеет: проверить БД, показать источники, запустить один цикл сбора.
Запуск:  python -m src.main
"""

import sys

from sqlalchemy import select, text

from src.config import settings
from src.db.session import session_scope
from src.logger import get_logger, setup_logging
from src.models import Source

logger = get_logger(__name__)


def check_db() -> bool:
    try:
        with session_scope() as db:
            db.execute(text("SELECT 1"))
        logger.info("БД: соединение установлено")
        return True
    except Exception as exc:  # noqa: BLE001 — на старте нужен любой исход
        logger.error("БД недоступна: %s", exc)
        logger.error("Проверь DATABASE_URL в .env и что контейнер db запущен")
        return False


def list_sources() -> None:
    with session_scope() as db:
        sources = db.scalars(select(Source).order_by(Source.name)).all()
        if not sources:
            logger.info("Источников в базе нет — добавь через CLI")
            return
        logger.info("Источников: %d", len(sources))
        for src in sources:
            logger.info(
                "  [%s] %s — %s, каждые %d мин",
                src.health.value,
                src.name,
                src.kind.value,
                src.poll_interval_min,
            )


def main() -> int:
    setup_logging()
    logger.info("YourGuide 2.0 стартует, окружение: %s", settings.ENV)

    if not check_db():
        return 1

    list_sources()
    logger.info("Скелет готов. Следующий шаг — заполнить источник и запустить сбор.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
