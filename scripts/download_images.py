"""Скачать афиши всех событий к себе и заполнить image_url своим адресом.

Telegram не забирает картинку по ссылке на ВК: хотлинк отдаёт 403, и пост
уходил без афиши. Скачиваем файлы в var/media и раздаём через nginx.
"""

import sys

from sqlalchemy import select

from src.db.base import Base
from src.db.session import engine, session_scope
from src.logger import get_logger, setup_logging
from src.models import Event, EventSource, EventStatus, RawItem
from src.pipeline.poster import best_poster_heuristic
from src.publishing.media import MEDIA_BASE_URL, download_image

logger = get_logger(__name__)


def main() -> int:
    setup_logging()
    Base.metadata.create_all(engine)

    if not MEDIA_BASE_URL:
        print("MEDIA_BASE_URL не задан в .env — картинки будут с локальным путём")
        print("Задай, например: MEDIA_BASE_URL=http://177.202.90.111/media\n")

    downloaded = 0
    failed = 0
    with session_scope() as db:
        events = db.scalars(
            select(Event).where(
                Event.status.in_([EventStatus.DRAFT, EventStatus.PUBLISHED])
            )
        ).all()
        print(f"событий: {len(events)}\n")

        for event in events:
            if event.image_url and not event.image_url.startswith("http"):
                continue  # уже локальная

            source_url = event.image_url
            if not source_url:
                links = db.scalars(
                    select(EventSource).where(EventSource.event_id == event.id)
                ).all()
                for link in links:
                    raw = db.scalar(
                        select(RawItem).where(RawItem.id == link.raw_item_id)
                    )
                    if raw is None:
                        continue
                    fresh = best_poster_heuristic(
                        (raw.raw_payload or {}).get("images") or []
                    )
                    if fresh:
                        source_url = fresh
                        break
            if not source_url:
                failed += 1
                continue

            public = download_image(source_url, key=str(event.id))
            if public is None:
                failed += 1
                continue
            event.image_url = public
            downloaded += 1

        print(f"Скачано: {downloaded}, не удалось: {failed}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
