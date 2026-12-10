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
from src.models import RawItem, RawItemStatus, Source, SourceActivity, SourceKind, Venue
from src.pipeline.advertisement import is_advertisement
from src.pipeline.dedup import titles_similar
from src.pipeline.extract import extract_with_fallback, known_venue_names
from src.pipeline.prefilter import is_post_event_summary, prefilter
from src.pipeline.source_rules import assess_source, should_skip_post
from src.pipeline.store import store_collected
from src.pipeline.store_event import store_event

logger = get_logger(__name__)


def ensure_vk_sources(db) -> int:
    """Создать Source для каждого заведения со ссылкой на VK.

    Справочник venue — единственный источник правды: добавляешь заведение
    в venues_data.py и seed, источник появляется сам. Один Source на сообщество:
    BOCCA/NAMI/BECKY делят radio_bnb, парки делят parki48lip.

    Важно: источник, помеченный мёртвым (DEAD) и выключенный, НЕ пересоздаётся
    и не включается обратно. Иначе каждый прогон заново оплачивал бы
    заброшенные паблики. Вернуть вручную: audit_sources --revive <screen_name>.
    """
    created = 0
    revived_blocked = 0
    seen: set[str] = set()
    venues = db.scalars(select(Venue).where(Venue.vk_screen_name.is_not(None))).all()
    existing = {
        s.external_id: s
        for s in db.scalars(select(Source).where(Source.kind == SourceKind.VK)).all()
    }

    for venue in venues:
        screen = venue.vk_screen_name
        if not screen or screen in seen:
            continue
        seen.add(screen)

        known = existing.get(screen)
        if known is not None:
            # Мёртвый источник не трогаем: он выключен осознанно
            if known.activity in (SourceActivity.DEAD, SourceActivity.STALE) or not known.is_active:
                revived_blocked += 1
            continue

        db.add(
            Source(
                kind=SourceKind.VK,
                name=screen,
                external_id=screen,
                url=f"https://vk.com/{screen}",
                poll_interval_min=60,
                # Новые источники стартуют unknown: живость определит аудит
                activity=SourceActivity.UNKNOWN,
            )
        )
        created += 1
    db.flush()
    logger.info(
        "VK-источников создано: %d (пропущено выключенных: %d)", created, revived_blocked
    )
    return created


def _read_poster_date(item) -> tuple[object, float]:
    """Прочитать дату с первой попавшейся афиши поста.

    Пробуем до трёх картинок: в карусели первая часто обложка альбома,
    а не афиша события. Возвращаем (PosterReading | None, стоимость).
    """
    from src.llm.vision import read_poster

    images = (item.raw_payload or {}).get("images") or []
    cost = 0.0
    for url in images[:3]:
        result = read_poster(url)
        if result is None:
            continue
        cost += result.cost_usd
        if result.reading.is_poster and result.reading.starts_at is not None:
            return result.reading, cost
    return None, cost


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
        record_failure(
            source, str(exc), blocked=exc.blocked, token_problem=exc.token_problem
        )
        logger.error("%s: сбор не удался: %s", source.name, exc)
        stats["error"] = str(exc)
        return stats

    stats["fetched"] = len(items)

    # Обновляем живость по факту: самый свежий пост и решение active/stale/dead.
    # Пустая выборка при живом источнике — тоже сигнал (пишут реже окна).
    newest = max((i.published_at for i in items if i.published_at), default=None)
    if newest is not None:
        source.last_post_at = newest
        verdict = assess_source(newest)
        source.activity = SourceActivity(verdict.activity)
        source.reviewed = False
        if verdict.activity == "dead":
            source.is_active = False
            source.blocked_reason = verdict.reason
            logger.warning("%s: помечен мёртвым — %s", source.name, verdict.reason)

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

        # Бесплатная проверка на свежесть, длину и заглушки — до оплаты LLM
        rule = should_skip_post(published_at=item.published_at, text=item.raw_text)
        if not rule.keep:
            item.status = RawItemStatus.SKIPPED
            item.error = f"правила: {rule.reason}"
            stats["skipped"] += 1
            continue

        # Итоги розыгрыша: событие уже прошло, дата в посте — дата итогов.
        if is_post_event_summary(item.raw_text):
            item.status = RawItemStatus.SKIPPED
            item.error = "правила: итоги прошедшего розыгрыша"
            stats["skipped"] += 1
            continue

        # Реклама услуги: «осталось несколько мест», «резерв: телефон»,
        # «корпоративы». Дата в таком посте есть, но это продажа, а не
        # афиша — человек ищет «куда сходить», а не «что заказать».
        if is_advertisement(item.raw_text):
            item.status = RawItemStatus.SKIPPED
            item.error = "правила: реклама услуги"
            stats["skipped"] += 1
            continue

        text = f"Дата публикации: {item.published_at}\nТекст:\n{item.raw_text}"
        try:
            result, cost = extract_with_fallback(
                client, text=text, venue_names=known_venue_names(db)
            )
        except LLMError as exc:
            item.status = RawItemStatus.FAILED
            item.error = str(exc)[:2000]
            stats["failed"] += 1
            logger.error("%s: LLM провалился на %s: %s", source.name, item.external_id, exc)
            continue

        stats["cost"] += cost
        item.cost_usd = cost

        if not result.is_event or not result.events:
            # is_event=true без событий — поломка схемы, а не «не событие».
            if result.is_event:
                item.status = RawItemStatus.FAILED
                item.error = "LLM: is_event=true, но список событий пуст"
                stats["failed"] += 1
            else:
                item.status = RawItemStatus.SKIPPED
                item.error = f"LLM: не событие — {result.reason or 'без пояснения'}"
                stats["skipped"] += 1
            continue

        # Один пост может описывать серию: «12 декабря обвесы, 13 декабря
        # пряники» в разных кофейнях. Модель возвращает их списком, и каждое
        # сохраняем отдельным событием — иначе второе уезжает в описание
        # мусором и теряется.
        # Дата есть только на картинке-афише? Спрашиваем vision. Стоит
        # ~$0.0017 за картинку и только когда даты нет в тексте — не тратим
        # на каждый пост подряд.
        needs_vision = [e for e in result.events if e.starts_at is None]
        if needs_vision and (item.raw_payload or {}).get("images"):
            reading, vision_cost = _read_poster_date(item)
            # stats["cost"] — Decimal (деньги), cost_usd из vision — float.
            # Складывать нельзя: Decimal + float -> TypeError, и прогон падал
            # целиком уже после того, как события созданы.
            stats["cost"] += Decimal(str(vision_cost))
            if reading is not None:
                # Дату с афиши ставим всем «бездатым» этой серии: если пост
                # описывает серию, афиша относится к первому событию.
                needs_vision[0].starts_at = reading.starts_at
                if reading.ends_at and len(result.events) == 1:
                    needs_vision[0].ends_at = reading.ends_at
                if reading.venue_name and not needs_vision[0].venue_name:
                    needs_vision[0].venue_name = reading.venue_name
                if reading.address and not needs_vision[0].address:
                    needs_vision[0].address = reading.address
                if reading.price_min and needs_vision[0].price_min is None:
                    needs_vision[0].price_min = reading.price_min
                logger.info(
                    "  📷 дата с афиши: %s (%s)", reading.starts_at, reading.venue_name
                )

        created_any = False
        for extracted in result.events:
            event, created = store_event(
                db,
                raw_item=item,
                event=extracted,
                source_screen_name=source.external_id,
                review_threshold=settings.CONFIDENCE_REVIEW_THRESHOLD,
            )
            created_any = created_any or created
            if created:
                stats["events_new"] += 1
                logger.info(
                    "  + %r | %s | conf=%.2f",
                    event.title[:50],
                    event.starts_at,
                    event.confidence,
                )
            else:
                stats["events_merged"] += 1
                logger.info("  = дубль %r склеен", event.title[:50])

        item.status = RawItemStatus.PROCESSED
        if not created_any:
            stats.setdefault("all_dupes", 0)
            stats["all_dupes"] += 1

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

            query = select(Source).where(Source.kind == SourceKind.VK)
            if args.only:
                query = query.where(Source.external_id == args.only)
            sources = db.scalars(query.order_by(Source.name)).all()

            # Только живые: активные, с постами внутри окна, не заблокированные.
            # Это фильтр до оплаты — мёртвые паблики не стоят ни рубля.
            usable = [s for s in sources if args.only or s.is_usable]
            skipped = len(sources) - len(usable)
            logger.info(
                "Источников всего: %d, в работе: %d, пропущено (мёртвые/выключенные): %d",
                len(sources), len(usable), skipped,
            )
            if skipped and not args.only:
                logger.info("Проверь список: python -m scripts.audit_sources --report")

            for source in usable:
                logger.info("=== %s", source.name)
                stats = process_source(db, source, client, args.limit)
                for key in total:
                    if key in stats:
                        total[key] += stats[key]
                # Коммит по источнику: прогон на 42 источника идёт десятки минут,
                # и одна транзакция на всё означала бы потерю всей работы при
                # обрыве (таймаут, Ctrl+C, разрыв сети). Цена — больше коммитов.
                db.commit()
                logger.info(
                    "  итого по %s: новых %d, событий %d, склеено %d, стоимость $%.4f",
                    source.name, stats.get("new", 0), stats.get("events_new", 0),
                    stats.get("events_merged", 0), float(stats.get("cost", 0)),
                )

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
