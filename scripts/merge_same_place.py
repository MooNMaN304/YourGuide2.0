"""Склейка дублей, которые расходятся по venue_id при одинаковом названии места.

Случай: «Музыка 90-е vs современность» два раза, оба в «Кафе Вобла», одна
дата. Но один привязан к справочнику «БрейнСёрф», второй — к «Кафе Вобла»:
название места ОДИНАКОВО, а привязка нет. Скрипт merge_duplicates такие
пары пропускает, потому что сравнивает venue_id.

Здесь сравниваем venue_name_raw и дату.

    python -m scripts.merge_same_place --apply
"""

import argparse
import sys

from sqlalchemy import select

from src.db.session import session_scope
from src.logger import get_logger, setup_logging
from src.models import Event
from src.pipeline.dedup import normalize_text

logger = get_logger(__name__)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    setup_logging()

    merged = 0
    with session_scope() as db:
        events = list(db.scalars(select(Event).where(Event.status == "DRAFT")).all())
        seen: dict[tuple, Event] = {}
        for event in events:
            place = normalize_text(event.venue_name_raw)
            day = event.starts_at.date() if event.starts_at else None
            title = normalize_text(event.title)
            key = (title, day, place)
            if key in seen:
                keep = seen[key]
                print(f"СКЛЕЙКА: {event.title[:40]!r}")
                print(f"     в:  {keep.title[:40]!r} ({keep.venue_name_raw})")
                if args.apply:
                    event.status = "REJECTED"
                # keep более полное
                if event.venue_id and not keep.venue_id:
                    keep.venue_id = event.venue_id
                merged += 1
                continue
            seen[key] = event

        print(f"\nК склейке: {merged}")
        if not args.apply:
            db.rollback()
    return 0


if __name__ == "__main__":
    sys.exit(main())
