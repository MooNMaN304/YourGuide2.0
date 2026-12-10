"""Переставить source_url на пост, где событие действительно описано.

Событие склеивается из нескольких постов одного паблика: полный анонс,
строка в дайджесте, пост о соседнем событии. source_url достаётся от
первого созданного — и «источник» открывает чужой пост.
"""

import sys

from sqlalchemy import select

from src.db.base import Base
from src.db.session import engine, session_scope
from src.logger import get_logger, setup_logging
from src.models import Event, EventSource, EventStatus, RawItem
from src.pipeline.links import extract_ticket_url
from src.pipeline.store_event import _mentions

logger = get_logger(__name__)


def _first_title_word(title: str) -> str:
    """Первое значимое слово названия — по нему ищем упоминание в посте."""
    from src.pipeline.dedup import normalize_text

    for word in normalize_text(title).split():
        if len(word) > 4:
            return word
    return title.split()[0] if title.split() else ""


def main() -> int:
    setup_logging()
    Base.metadata.create_all(engine)

    fixed = 0
    with session_scope() as db:
        events = db.scalars(
            select(Event).where(
                Event.status.in_([EventStatus.DRAFT, EventStatus.PUBLISHED])
            )
        ).all()

        for event in events:
            links = db.scalars(
                select(EventSource).where(EventSource.event_id == event.id)
            ).all()
            if len(links) < 2:
                continue

            candidates = []
            for link in links:
                raw = db.scalar(
                    select(RawItem).where(RawItem.id == link.raw_item_id)
                )
                if raw is None or not raw.raw_text:
                    continue
                if _mentions(event.title, raw.raw_text):
                    candidates.append(raw)
            if not candidates:
                continue

            # Лучший источник — тот, где событие упомянуто в ПЕРВОЙ трети
            # поста: пост, посвящённый событию, а не длинный дайджест, где
            # оно идёт одной строкой среди десятка других. «Земля Эльзы»:
            # афиша театра на 4 дня (1011 знаков, событие в середине) хуже
            # собственного поста спектакля (414 знаков, событие с первых слов).
            def rank(raw: RawItem, title: str = event.title) -> tuple[int, int]:
                text = raw.raw_text or ""
                position = text.casefold().find(_first_title_word(title).casefold())
                early = 1 if 0 <= position < len(text) // 3 else 0
                return (early, -len(text))

            best = max(candidates, key=rank)
            new_url = (best.raw_payload or {}).get("url")
            if not new_url or new_url == event.source_url:
                continue

            print(f"  {event.title[:36]!r}")
            print(f"      {event.source_url}")
            print(f"   -> {new_url}  (пост {best.external_id})")
            event.source_url = new_url
            ticket = extract_ticket_url(best.raw_text)
            if ticket and not event.ticket_url:
                event.ticket_url = ticket
            fixed += 1

        print(f"\nПереставлено: {fixed}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
