"""Обслуживание афиши: прошедшие события -> expired, «без даты» -> на проверку.

Запускать периодически (позже — из планировщика, сейчас руками).

Что делает:
1. DRAFT с датой в прошлом -> EXPIRED. Публиковать прошедшее нельзя.
2. DRAFT без даты -> needs_review=True: такие не попадают в очередь бота,
   но остаются в базе для ручного разбора (часто модель не нашла дату
   в посте, где её действительно нет — например, «декабрь в баре»).

Запуск:
    python -m scripts.maintain_events
"""

import sys
from datetime import UTC, datetime

from sqlalchemy import func, select, update

from src.db.base import Base
from src.db.session import engine, session_scope
from src.logger import get_logger, setup_logging
from src.models import Event, EventStatus

logger = get_logger(__name__)


def main() -> int:
    setup_logging()
    Base.metadata.create_all(engine)

    now = datetime.now(UTC)

    with session_scope() as db:
        # 1. Прошедшие черновики -> expired.
        # Длительное событие прошедшим не считается: выставка с 10 декабря
        # по 19 января идёт весь январь, и закрывать её раньше времени значит
        # терять то, что люди как раз ищут.
        expired = db.execute(
            update(Event)
            .where(
                Event.status == EventStatus.DRAFT,
                Event.starts_at.is_not(None),
                func.coalesce(Event.ends_at, Event.starts_at) < now,
            )
            .values(status=EventStatus.EXPIRED)
        ).rowcount

        # 2. Без даты -> на проверку (в очередь бота не идут)
        nodate = db.execute(
            update(Event)
            .where(
                Event.status == EventStatus.DRAFT,
                Event.starts_at.is_(None),
                Event.needs_review.is_(False),
            )
            .values(needs_review=True)
        ).rowcount

        # 3. Сколько осталось в очереди
        pending = len(
            db.scalars(
                select(Event)
                .where(
                    Event.status == EventStatus.DRAFT,
                    Event.starts_at.is_not(None),
                    Event.starts_at >= now,
                )
                .limit(1000)
            ).all()
        )

    logger.info("Прошедших переведено в expired: %d", expired)
    logger.info("Событий без даты помечено на проверку: %d", nodate)
    logger.info("В очереди на публикацию (с будущей датой): %d", pending)
    return 0


if __name__ == "__main__":
    sys.exit(main())
