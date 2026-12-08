"""Сквозной прогон: RSS → префильтр → LLM → БД.

Запуск:
    python -m scripts.run_cycle

Без OPENROUTER_API_KEY прогонит только сбор и префильтр (бесплатная часть).
"""

import sys

from sqlalchemy import select

from src.collectors.rss import RssCollector
from src.config import settings
from src.db.base import Base
from src.db.session import engine, session_scope
from src.health.tracker import record_failure, record_success
from src.llm.client import LLMClient, LLMError
from src.llm.prompts import EXTRACTION_SYSTEM
from src.logger import get_logger, setup_logging
from src.models import Event, EventStatus, RawItem, RawItemStatus, Source, SourceKind
from src.pipeline.extract import extract_with_fallback, known_venue_names
from src.pipeline.prefilter import prefilter
from src.pipeline.store import store_collected
from src.schemas.extraction import ExtractionResult

logger = get_logger(__name__)

TEST_SOURCE = {
    "kind": SourceKind.RSS,
    "name": "moe-lipetsk.ru",
    "url": "https://moe-lipetsk.ru/rss",
    "poll_interval_min": 60,
}


def get_or_create_source(db) -> Source:
    src = db.scalar(select(Source).where(Source.url == TEST_SOURCE["url"]))
    if src:
        return src
    src = Source(**TEST_SOURCE)
    db.add(src)
    db.flush()
    logger.info("Создан источник: %s", src.name)
    return src


def main() -> int:
    setup_logging()
    Base.metadata.create_all(engine)

    with session_scope() as db:
        source = get_or_create_source(db)

        # ── 1. Сбор ────────────────────────────────────────────
        try:
            items = RssCollector(limit=10).fetch(source)
            record_success(source, len(items))
        except Exception as exc:  # noqa: BLE001
            blocked = getattr(exc, "blocked", False)
            alert = record_failure(source, str(exc), blocked=blocked)
            logger.error("Сбор не удался: %s (алерт=%s)", exc, alert)
            return 1

        new_count = store_collected(db, source, items)
        logger.info("Новых записей в БД: %d", new_count)
        if new_count == 0:
            logger.info("Всё уже собрано ранее — цикл завершён")
            return 0

        # ── 2. Префильтр и экстракция ──────────────────────────
        pending = db.scalars(
            select(RawItem).where(
                RawItem.status == RawItemStatus.NEW,
                RawItem.source_id == source.id,
            )
        ).all()

        kept = [item for item in pending if prefilter(item.raw_text).keep]
        logger.info("Префильтр: %d из %d прошли", len(kept), len(pending))

        for skipped in set(pending) - set(kept):
            skipped.status = RawItemStatus.SKIPPED
            skipped.error = prefilter(skipped.raw_text).reason

        if not settings.OPENROUTER_API_KEY:
            logger.warning(
                "OPENROUTER_API_KEY не задан — LLM-часть пропущена. "
                "Записи остались в статусе new, обработаются после заполнения ключа."
            )
            return 0

        client = LLMClient()
        total_cost = 0.0
        events_created = 0

        for item in kept:
            try:
                result, cost = extract_with_fallback(
                    client,
                    text=f"Дата публикации: {item.published_at}\nТекст:\n{item.raw_text}",
                    venue_names=known_venue_names(db),
                )
                total_cost += float(cost)
                item.cost_usd = cost

                if not result.is_event or not result.event:
                    # is_event=true без event — модель пообещала событие и не дала
                    # полей. Это не «не событие», это поломка схемы: такой пост
                    # нельзя выбрасывать молча, иначе теряются настоящие афиши.
                    if result.is_event:
                        item.status = RawItemStatus.FAILED
                        item.error = "LLM: is_event=true, но event пустой (рассогласование схемы)"
                        logger.warning("Схема: %s — событие без полей", item.id)
                    else:
                        item.status = RawItemStatus.SKIPPED
                        item.error = "LLM: не событие"
                    continue

                ev = result.event
                needs_review = ev.confidence < settings.CONFIDENCE_REVIEW_THRESHOLD
                db.add(
                    Event(
                        title=ev.title[:500],
                        description=ev.description,
                        starts_at=ev.starts_at,
                        ends_at=ev.ends_at,
                        city="Липецк",
                        price_min=ev.price_min,
                        price_max=ev.price_max,
                        price_note=ev.price_note,
                        source_url=ev.source_url or item.raw_payload.get("url") if item.raw_payload else ev.source_url,
                        confidence=ev.confidence,
                        needs_review=needs_review,
                        status=EventStatus.DRAFT,
                    )
                )
                item.status = RawItemStatus.PROCESSED
                events_created += 1
                logger.info(
                    "Событие: %r | %s | conf=%.2f | %s",
                    ev.title[:50],
                    ev.starts_at,
                    ev.confidence,
                    "на проверку" if needs_review else "уверено",
                )
            except LLMError as exc:
                item.status = RawItemStatus.FAILED
                item.error = str(exc)[:2000]
                logger.error("LLM провалился на %s: %s", item.id, exc)

        logger.info(
            "Итог цикла: событий %d, стоимость $%.4f",
            events_created,
            total_cost,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
