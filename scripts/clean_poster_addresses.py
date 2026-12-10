"""Убрать адреса, прочитанные с афиш, если заведение есть в справочнике.

Vision может ошибиться в символах: «Осипенко, 18» прочиталось как
«Октябрьская, 18». Для заведений из справочника верен его адрес —
посторонний адрес только мешает, если заведение потом потеряется.
"""

import sys

from sqlalchemy import select

from src.db.base import Base
from src.db.session import engine, session_scope
from src.logger import get_logger, setup_logging
from src.models import Event

logger = get_logger(__name__)


def main() -> int:
    setup_logging()
    Base.metadata.create_all(engine)

    cleared = 0
    with session_scope() as db:
        events = db.scalars(
            select(Event).where(
                Event.venue_id.is_not(None), Event.venue_address_raw.is_not(None)
            )
        ).all()
        for event in events:
            venue = event.venue
            if venue is None or not venue.address:
                continue
            if event.venue_address_raw.strip().casefold() != venue.address.strip().casefold():
                print(f"  {event.title[:40]!r}: {event.venue_address_raw!r} -> справочник")
                event.venue_address_raw = None
                cleared += 1
        print(f"\nОчищено: {cleared}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
