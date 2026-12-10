"""Заполнить image_url у уже собранных событий.

Поле появилось позже, чем собран�� события: 128 карточек без картинки,
хотя в постах-источниках они есть. Берём первую крупную картинку поста.
"""

import sys

from sqlalchemy import select

from src.db.base import Base
from src.db.session import engine, session_scope
from src.logger import get_logger, setup_logging
from src.models import Event, EventSource, EventStatus, RawItem
from src.pipeline.poster import best_poster_heuristic

logger = get_logger(__name__)


def main() -> int:
    setup_logging()
    Base.metadata.create_all(engine)

    filled = 0
    with session_scope() as db:
        events = db.scalars(
            select(Event).where(
                Event.image_url.is_(None),
                Event.status.in_([EventStatus.DRAFT, EventStatus.PUBLISHED]),
            )
        ).all()
        print(f"событий без картинки: {len(events)}")

        for event in events:
            links = db.scalars(
                select(EventSource).where(EventSource.event_id == event.id)
            ).all()
            for link in links:
                raw = db.scalar(select(RawItem).where(RawItem.id == link.raw_item_id))
                if raw is None:
                    continue
                images = (raw.raw_payload or {}).get("images") or []
                url = best_poster_heuristic(images)
                if url:
                    event.image_url = url
                    filled += 1
                    break

        print(f"\nЗаполнено: {filled}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
