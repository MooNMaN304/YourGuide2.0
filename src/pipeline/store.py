"""Сохранение собранного сырья в БД с дедупликацией по content_hash.

Здесь впервые сталкиваются коллектор и база. Коллектор ничего не знает о БД,
а этот модуль не знает, откуда пришли данные — только структуру.
"""

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from src.collectors.base import CollectedItem
from src.logger import get_logger
from src.models import RawItem, RawItemStatus, Source

logger = get_logger(__name__)


def store_collected(db: Session, source: Source, items: list[CollectedItem]) -> int:
    """Записать собранное, пропустив известные дубли. Возвращает число новых записей."""
    if not items:
        return 0

    hashes = [item.content_hash() for item in items]

    # Один запрос вместо N: узнаём, какие хэши уже есть в базе
    existing = set(
        db.scalars(select(RawItem.content_hash).where(RawItem.content_hash.in_(hashes))).all()
    )

    added = 0
    seen_in_batch: set[str] = set()
    for item, content_hash in zip(items, hashes, strict=True):
        # Дубль в базе или дубль внутри одной пачки (источник отдал дважды)
        if content_hash in existing or content_hash in seen_in_batch:
            continue
        seen_in_batch.add(content_hash)

        db.add(
            RawItem(
                source_id=source.id,
                external_id=item.external_id,
                content_hash=content_hash,
                raw_text=item.text,
                raw_html=item.html,
                # url поста коллектор отдаёт отдельно от payload — кладём внутрь,
                # чтобы он сохранился вместе с сырьём и был доступен при записи
                # события (из vk.py приходят owner_id/метрики, но не ссылка).
                raw_payload={**(item.payload or {}), "url": item.url},
                published_at=item.published_at,
                fetched_at=datetime.now(UTC),
                status=RawItemStatus.NEW,
            )
        )
        added += 1

    db.flush()
    logger.info(
        "%s: новых %d из %d (дублей %d)",
        source.name,
        added,
        len(items),
        len(items) - added,
    )
    return added
