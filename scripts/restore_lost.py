"""Вернуть в очередь события, отклонённые склейкой, когда «победитель» тоже пропал.

Случай: «Любовь поэта» склеилось с «Автограф вечности» (одно событие,
одна дата, одна филармония) — правильно. Но потом «Автограф вечности»
отклонили, и в афише не осталось НИ ОДНОГО из двух: событие потеряно
молча.

Правило: если у отклонённого события есть «сосед» — то же время, то же
место, — и этот сосед тоже отклонён, вернуть более полное в черновики.
"""

import sys

from sqlalchemy import select

from src.db.base import Base
from src.db.session import engine, session_scope
from src.logger import get_logger, setup_logging
from src.models import Event, EventStatus
from src.pipeline.dedup import normalize_text

logger = get_logger(__name__)


def main() -> int:
    setup_logging()
    Base.metadata.create_all(engine)

    restored = 0
    with session_scope() as db:
        rejected = list(
            db.scalars(select(Event).where(Event.status == EventStatus.REJECTED)).all()
        )
        groups: dict[tuple, list[Event]] = {}
        for event in rejected:
            day = event.starts_at.date() if event.starts_at else None
            venue = normalize_text(event.venue_name_raw or "")
            groups.setdefault((day, venue), []).append(event)

        for (day, venue), events in groups.items():
            if len(events) < 2:
                continue
            # Один уже должен быть в работе — иначе группа потеряна целиком
            alive = db.scalars(
                select(Event).where(
                    Event.status.in_(
                        [EventStatus.DRAFT, EventStatus.PUBLISHED, EventStatus.APPROVED]
                    ),
                    Event.venue_name_raw == events[0].venue_name_raw,
                )
            ).all()
            if alive:
                continue
            best = max(events, key=lambda e: len(e.description or ""))
            print(f"  {best.title[:38]!r} ({day}, {venue})")
            best.status = EventStatus.DRAFT
            restored += 1

        print(f"\nВосстановлено: {restored}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
