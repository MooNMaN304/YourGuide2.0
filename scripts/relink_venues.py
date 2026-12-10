"""Перепривязать события, у которых venue_id не совпадает с местом из поста.

Пост: «КАФЕ «ВОБЛА» (УЛ. 8 МАРТА, 36)», а событие привязано к
«БрейнСёрф» — потому что пост опубликован клубом БрейнСёрф. Человек
приходил бы не туда.

Чиним: если название места из поста находит СВОЁ заведение, ставим его.
"""

import sys

from sqlalchemy import select

from src.db.base import Base
from src.db.session import engine, session_scope
from src.logger import get_logger, setup_logging
from src.models import Event, Venue
from src.pipeline.store_event import _name_stem, find_venue

logger = get_logger(__name__)


def main() -> int:
    setup_logging()
    Base.metadata.create_all(engine)

    fixed = 0
    with session_scope() as db:
        events = db.scalars(
            select(Event).where(Event.venue_id.is_not(None), Event.venue_name_raw.is_not(None))
        ).all()
        for event in events:
            venue = db.get(Venue, event.venue_id)
            if venue is None:
                continue
            if _name_stem(venue.name) == _name_stem(event.venue_name_raw):
                continue
            # Место из поста находит своё заведение?
            actual = find_venue(db, event.venue_name_raw)
            if actual is None or actual.id == event.venue_id:
                continue
            print(
                f"  {event.title[:40]!r}: {venue.name} -> {actual.name}"
                f"  (в посте: {event.venue_name_raw})"
            )
            event.venue_id = actual.id
            event.venue_address_raw = None
            fixed += 1
        print(f"\nПерепривязано: {fixed}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
