"""Дописать дату событиям, у которых она есть только на картинке-афише.

19 черновиков висели «без даты»: в тексте поста даты нет, она на афише.
Читаем картинку vision-моделью (~$0.0017 за штуку) и заполняем поля.

    python -m scripts.fill_dates_from_posters
    python -m scripts.fill_dates_from_posters --apply
"""

import argparse
import sys

from sqlalchemy import select

from src.db.base import Base
from src.db.session import engine, session_scope
from src.llm.vision import read_poster
from src.logger import get_logger, setup_logging
from src.models import Event, EventSource, EventStatus, RawItem
from src.pipeline.store_event import find_venue

logger = get_logger(__name__)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--limit", type=int, default=30)
    args = parser.parse_args()

    setup_logging()
    Base.metadata.create_all(engine)

    filled = 0
    cost = 0.0
    with session_scope() as db:
        events = list(
            db.scalars(
                select(Event)
                .where(Event.status == EventStatus.DRAFT, Event.starts_at.is_(None))
                .limit(args.limit)
            ).all()
        )
        print(f"событий без даты: {len(events)}\n")

        for event in events:
            link = db.scalar(select(EventSource).where(EventSource.event_id == event.id))
            raw = db.get(RawItem, link.raw_item_id) if link else None
            images = (raw.raw_payload or {}).get("images") or [] if raw else []
            if not images:
                print(f"— {event.title[:45]!r}: картинок нет")
                continue

            reading = None
            used_url = None
            for url in images[:3]:
                result = read_poster(url)
                if result is None:
                    continue
                cost += result.cost_usd
                if result.reading.is_poster and result.reading.starts_at is not None:
                    reading = result.reading
                    used_url = url
                    break

            if reading is None:
                print(f"— {event.title[:45]!r}: на афише даты нет")
                continue

            print(f"+ {event.title[:40]!r}")
            print(f"    дата:  {reading.starts_at}")
            if reading.ends_at:
                print(f"    конец: {reading.ends_at}")
            if reading.venue_name:
                print(f"    место: {reading.venue_name}")
            filled += 1

            if args.apply:
                event.starts_at = reading.starts_at
                event.ends_at = reading.ends_at
                if reading.venue_name and not event.venue_name_raw:
                    event.venue_name_raw = reading.venue_name[:300]
                    venue = find_venue(db, reading.venue_name)
                    if venue is not None:
                        event.venue_id = venue.id
                if reading.address and not event.venue_address_raw:
                    event.venue_address_raw = reading.address[:300]
                if reading.price_min is not None and event.price_min is None:
                    event.price_min = reading.price_min
                # Помечаем: дата взята с картинки, а не из текста
                event.needs_review = True
                db.flush()

        print(f"\nЗаполнено: {filled}, стоимость ${cost:.4f}")
        if not args.apply:
            print("Записать: добавь --apply")
            db.rollback()
    return 0


if __name__ == "__main__":
    sys.exit(main())
