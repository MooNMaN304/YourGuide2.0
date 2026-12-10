"""Переставить source_url на пост, где событие действительно описано.

Событие склеивается из нескольких постов паблика: анонс, дайджест, пост
о выставке. source_url достаётся от первого созданного — и кнопка
«источник» открывает чужой пост.
"""

import sys

from sqlalchemy import select

from src.db.base import Base
from src.db.session import engine, session_scope
from src.logger import get_logger, setup_logging
from src.models import Event, EventSource, RawItem
from src.pipeline.links import extract_ticket_url
from src.pipeline.store_event import _mentions

logger = get_logger(__name__)


def main() -> int:
    setup_logging()
    Base.metadata.create_all(engine)

    fixed = 0
    with session_scope() as db:
        links = db.scalars(select(EventSource)).all()
        by_event: dict = {}
        for link in links:
            by_event.setdefault(link.event_id, []).append(link)

        for event_id, event_links in by_event.items():
            event = db.get(Event, event_id)
            if event is None or event.status.value not in ("DRAFT", "PUBLISHED"):
                continue
            if len(event_links) < 2:
                continue

            # Берём пост, где название события реально встречается; из них —
            # самый длинный (обычно полный анонс, а не строка дайджеста).
            candidates = []
            for link in event_links:
                raw = db.get(RawItem, link.raw_item_id)
                if raw is None or not _mentions(event.title, raw.raw_text):
                    continue
                candidates.append(raw)
            if not candidates:
                continue
            best = max(candidates, key=lambda r: len(r.raw_text or ""))
            new_url = (best.raw_payload or {}).get("url")
            if not new_url or new_url == event.source_url:
                continue
            print(f"  {event.title[:38]!r}: {event.source_url}")
            print(f"       -> {new_url}  (пост {best.external_id})")
            event.source_url = new_url
            ticket = extract_ticket_url(best.raw_text)
            if ticket and not event.ticket_url:
                event.ticket_url = ticket
            fixed += 1

        print(f"\nПереставлено: {fixed}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
