"""Приём сырья от русского парсера.

Основной сервер получает пакет, находит или создаёт Source и складывает
посты в raw_item — тем же store_collected, что и при локальном сборе.
Дальше по потоку ничего не меняется: префильтр, LLM, дедуп, бот.

Почему не отдельный пайплайн: сырьё с удалённого парсера ничем не
отличается от собранного локально, и разводить две ветки обработки —
значит иметь два места, где чинить ошибки.
"""

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from src.collectors.base import CollectedItem
from src.logger import get_logger
from src.models import Source, SourceActivity, SourceKind
from src.pipeline.store import store_collected
from src.schemas.remote import RemoteAck, RemoteBatch

logger = get_logger(__name__)


def find_or_create_source(db: Session, batch: RemoteBatch) -> Source:
    """Источник по имени и типу. Создаётся, если парсер принёс новый."""
    kind = SourceKind(batch.source_kind)
    source = db.scalar(
        select(Source).where(Source.name == batch.source_name, Source.kind == kind)
    )
    if source is not None:
        return source

    source = Source(
        kind=kind,
        name=batch.source_name,
        url=batch.source_url,
        external_id=batch.source_url,
        poll_interval_min=60,
        # Пришедший с парсера источник — живой по определению:
        # парсер прислал посты, значит сайт отвечает
        activity=SourceActivity.ACTIVE,
    )
    db.add(source)
    db.flush()
    logger.info("Создан источник с удалённого парсера: %s (%s)", source.name, kind.value)
    return source


def to_collected(item) -> CollectedItem:
    """RemoteItem -> CollectedItem. Формы совпадают, маппинг тривиален."""
    return CollectedItem(
        text=item.text,
        external_id=item.external_id,
        published_at=item.published_at,
        url=item.url,
        html=item.html,
        payload=item.payload,
    )


def ingest(db: Session, batches: list[RemoteBatch]) -> RemoteAck:
    """Принять пачку и записать в raw_item. Возвращает сводку."""
    accepted = duplicates = skipped = 0

    for batch in batches:
        if not batch.items:
            continue

        source = find_or_create_source(db, batch)
        items = [to_collected(i) for i in batch.items]

        added = store_collected(db, source, items)
        accepted += added
        duplicates += len(items) - added

        # Отмечаем, что источник жив: дата самого свежего поста
        newest = max(
            (i.published_at for i in items if i.published_at), default=None
        )
        if newest is not None:
            source.last_post_at = newest
            source.activity = SourceActivity.ACTIVE
        source.last_polled_at = datetime.now(UTC)

    return RemoteAck(accepted=accepted, duplicates=duplicates, skipped=skipped)
