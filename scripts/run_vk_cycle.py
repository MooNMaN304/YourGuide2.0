"""Полный цикл по VK: справочник → источники → сбор → префильтр → LLM → дедуп → БД.

В отличие от scripts/run_cycle.py (RSS-тест), здесь работает настоящий поток
с кросс-дедупликацией: события из разных постов одного и того же мероприятия
склеиваются в один Event со связями event_sources.

Запуск:
    python -m scripts.run_vk_cycle                     # все активные VK-источники
    python -m scripts.run_vk_cycle --only v_megapolis  # один, для отладки
    python -m scripts.run_vk_cycle --limit 5           # постов с источника
"""

import argparse
import sys
from decimal import Decimal

from sqlalchemy import select

from src.collectors.base import CollectorError
from src.collectors.vk import VKCollector
from src.config import settings
from src.db.base import Base
from src.db.session import engine, session_scope
from src.health.tracker import record_failure, record_success
from src.llm.client import LLMClient, LLMError
from src.logger import get_logger, setup_logging
from src.models import RawItem, RawItemStatus, Source, SourceKind, Venue
from src.pipeline.dedup import titles_similar
from src.pipeline.extract import extract_with_fallback
from src.pipeline.prefilter import prefilter
from src.pipeline.store import store_collected
from src.pipeline.store_event import store_event

logger = get_logger(__name__)


def ensure_vk_sources(db) -> int:
    """Создать Source для каждого заведения со ссылкой на VK.

    Справочник venue — единственный источник правды: добавляешь заведение
    в venues_data.py и seed, источник появляется сам. Один Source на сообщество:
    BOCCA/NAMI/BECKY делят radio_bnb, парки делят parki48lip.
    """
    created = 0
    seen: set[str] = set()
    venues = db.scalars(select(Venue).where(Venue.vk_screen_name.is_not(None))).all()
    existing = set(
        db.scalars(select(Source.external_id).where(Source.kind == SourceKind.VK)).all()
    )

    for venue in venues:
        screen = venue.vk_screen_name
        if not screen or screen in seen or screen in existing:
            continue
        seen.add(screen)
        db.add(
            Source(
                kind=SourceKind.VK,
                name=screen,
                external_id=screen,
                url=f"https://vk.com/{screen}",
                poll_interval_min=60,
            )
        )
        created += 1
    db.flush()
    logger.info("VK-источников создано: %d", created)
    return created


def process_source(db, source: Source, client: LLMClient, limit: int) -> dict:
    """Собрать и обработать один источник. Возвращает сводку."""
    stats = {
        "fetched": 0, "new": 0, "events_new": 0, "events_merged": 0,
        "skipped": 0, "failed": 0, "cost": Decimal(0),
    }

    try:
        items = VKCollector(limit=limit).fetch(source)
        record_success(source, len(items))
    except CollectorError as exc:
        record_failure(source, str(exc), blocked=exc.blocked)
        logger.error("%s: сбор не удался: %s", source.name, exc)
        stats["error"] = str(exc)
        return stats

    stats["fetched"] = len(items)
    stats["new"] = store_collected(db, source, items)
    if stats["new"] == 0:
        return stats

    pending = db.scalars(
        select(RawItem).where(
            RawItem.source_id == source.id, RawItem.status == RawItemStatus.NEW
        )
    ).all()

    for item in pending:
        verdict = prefilter(item.raw_text)
        if not verdict.keep:
            item.status = RawItemStatus.SKIPPED
            item.error = f"префильтр: {verdict.reason}"
            stats["skipped"] += 1
            continue

        text = f"Дата публикации: {item.published_at}\nТекст:\n{item.raw_text}"
        try:
            result, cost = extract_with_fallback(client, text=text)
        except LLMError as exc:
            item.status = RawItemStatus.FAILED
            item.error = str(exc)[:2000]
            stats["failed"] += 1
            logger.error("%s: LLM провалился на %s: %s", source.name, item.external_id, exc)
            continue

        stats["cost"] += cost
        item.cost_usd = cost

        if not result.is_event or result.event is None:
            # is_event=true без event — поломка схемы, а не «не событие».
            if result.is_event:
                item.status = RawItemStatus.FAILED
                item.error = "LLM: is_event=true, но event пустой"
                stats["failed"] += 1
            else:
                item.status = RawItemStatus.SKIPPED
                item.error = f"LLM: не событие — {result.reason or 'без пояснения'}"
                stats["skipped"] += 1
            continue

        event, created = store_event(
            db,
            raw_item=item,
            event=result.event,
            source_screen_name=source.external_id,
            review_threshold=settings.CONFIDENCE_REVIEW_THRESHOLD,
        )
        item.status = RawItemStatus.PROCESSED
        if created:
            stats["events_new"] += 1
            logger.info("  + %r | %s | conf=%.2f", event.title[:50],
                        event.starts_at, event.confidence)
        else:
            stats["events_merged"] += 1
            logger.info("  = дубль %r склеен", event.title[:50])

    return stats


def report_unmerged_similar(db) -> None:
    """Показать пары похожих событий, которые правила уровня 1 не склеили.

    Это кандидаты для уровня 2 (rapidfuzz) — печатаем, но не склеиваем:
    лучше увидеть список и решить, чем молча ошибиться.
    """
    from src.models import Event

    events = db.scalars(select(Event)).all()
    pairs = []
    for i, a in enumerate(events):
        for b in events[i + 1:]:
            if a.id == b.id:
                continue
            a_date = a.starts_at.date() if a.starts_at else None
            b_date = b.starts_at.date() if b.starts_at else None
            if a_date is not None and b_date is not None and a_date != b_date:
                continue
            if titles_similar(a.title, b.title):
                pairs.append((a, b))

    if not pairs:
        logger.info("Похожих не слитых событий нет")
        return
    logger.info("Похожие события, не слитые правилами уровня 1: %d", len(pairs))
    for a, b in pairs[:20]:
        logger.info(
            "  ? %r (%s)  <->  %r (%s)",
            a.title[:45], a.starts_at.date() if a.starts_at else "без даты",
            b.title[:45], b.starts_at.date() if b.starts_at else "без даты",
        )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", help="только этот screen_name")
    parser.add_argument("--limit", type=int, default=10, help="постов с источника")
    parser.add_argument("--report", action="store_true", help="показать похожие события")
    args = parser.parse_args()

    setup_logging()
    Base.metadata.create_all(engine)

    if not settings.VK_SERVICE_TOKEN:
        logger.error("VK_SERVICE_TOKEN не задан в .env")
        return 1

    client = LLMClient()
    total = {"fetched": 0, "new": 0, "events_new": 0, "events_merged": 0,
             "skipped": 0, "failed": 0, "cost": Decimal(0)}

    try:
        with session_scope() as db:
            ensure_vk_sources(db)

            query = select(Source).where(Source.kind == SourceKind.VK, Source.is_active.is_(True))
            if args.only:
                query = query.where(Source.external_id == args.only)
            sources = db.scalars(query.order_by(Source.name)).all()

            logger.info("Обрабатываю источников: %d", len(sources))
            for source in sources:
                logger.info("=== %s", source.name)
                stats = process_source(db, source, client, args.limit)
                for key in total:
                    if key in stats:
                        total[key] += stats[key]

            if args.report:
                report_unmerged_similar(db)
    except KeyboardInterrupt:
        logger.warning("Остановлено пользователем; обработанное сохранено")

    logger.info(
        "ИТОГ: собрано %d, новых %d, событий создано %d, склеено дублей %d, "
        "пропущено %d, ошибок %d, стоимость $%.4f",
        total["fetched"], total["new"], total["events_new"], total["events_merged"],
        total["skipped"], total["failed"], float(total["cost"]),
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
