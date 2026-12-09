"""Склейка дублей, которые уже лежат в базе.

Дедуп работает только при создании события: всё, что попало в базу до
появления правил, остаётся копиями. Скрипт находит пары по тем же
признакам, что и store_event, и сливает их в самое полное событие.

    python -m scripts.merge_duplicates            # показать
    python -m scripts.merge_duplicates --apply    # склеить
"""

import argparse
import sys
from collections import defaultdict

from sqlalchemy import select

from src.db.base import Base
from src.db.session import engine, session_scope
from src.logger import get_logger, setup_logging
from src.models import Event, EventSource
from src.pipeline.store_event import _is_same_title_extended, _texts_share_topic

logger = get_logger(__name__)


def _score(event: Event) -> tuple:
    """Насколько запись полна: дата, диапазон, цена, описание, место."""
    return (
        event.ends_at is not None,
        event.price_min is not None,
        bool(event.venue_id),
        len(event.description or ""),
        len(event.source_url or ""),
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()

    setup_logging()
    Base.metadata.create_all(engine)

    merged = 0
    with session_scope() as db:
        events = list(
            db.scalars(
                select(Event).where(Event.status.in_(["draft", "approved"]))
            ).all()
        )
        # Группируем по дню: пара имеет смысл только внутри одного дня.
        # События без даты тоже группируем — по названию и месту: выставку
        # из пяти пабликов иначе не склеить, а дату ей всё равно не поставить.
        by_day: dict[tuple, list[Event]] = defaultdict(list)
        for ev in events:
            day = ev.starts_at.date() if ev.starts_at else None
            by_day[(day, ev.venue_id)].append(ev)

        for (_day, _venue), group in by_day.items():
            if len(group) < 2:
                continue
            for i, a in enumerate(group):
                for b in group[i + 1 :]:
                    # status — enum EventStatus, сравнение со строкой даёт True
                    # всегда: копии проходили мимо склейки.
                    if a.status.value != "DRAFT" or b.status.value != "DRAFT":
                        continue
                    same = _is_same_title_extended(a.title, b.title) or _texts_share_topic(
                        a.description, b.description
                    )
                    if not same:
                        continue
                    keep, drop = (a, b) if _score(a) >= _score(b) else (b, a)
                    print(f"СКЛЕЙКА: {drop.title[:45]!r} -> {keep.title[:45]!r}")
                    for link in db.scalars(
                        select(EventSource).where(EventSource.event_id == drop.id)
                    ).all():
                        exists = db.scalar(
                            select(EventSource).where(
                                EventSource.event_id == keep.id,
                                EventSource.raw_item_id == link.raw_item_id,
                            )
                        )
                        if exists is None:
                            link.event_id = keep.id
                    if args.apply:
                        drop.status = "REJECTED"
                    merged += 1
                    if drop in group:
                        group.remove(drop)

        if not args.apply:
            print("\nПоказан план. Склеить: добавь --apply")
            db.rollback()
        else:
            print(f"\nСклеено: {merged}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
