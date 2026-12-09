"""Пересборка событий из сырья новым промптом.

Зачем: 144 события из 173 созданы до того, как промпт научился
сохранять место, адрес и программу. Сырьё (raw_item) при этом полное —
оно никогда не перезаписывается. Значит можно разобрать заново, не
обращаясь к VK, и получить недостающие поля без потери исходного.

Что делает:
1. Берёт события в статусе draft/approved (опубликованные не трогаем!)
2. Для каждого находит его сырьё
3. Прогоняет экстрактор заново
4. Обновляет поля СУЩЕСТВУЮЩЕГО события: название, описание, место,
   адрес, цену, категорию

Почему обновляем, а не создаём заново: id события связан с event_sources
и с черновиками постов. Новое событие = потеря связей.

Запуск:
    python -m scripts.reparse_events --dry-run     # показать, что изменится
    python -m scripts.reparse_events --limit 20    # первая пачка
"""

import argparse
import sys

from sqlalchemy import select

from src.config import settings
from src.db.base import Base
from src.db.session import engine, session_scope
from src.llm.client import LLMClient, LLMError
from src.logger import get_logger, setup_logging
from src.models import Event, EventSource, RawItem
from src.pipeline.categories import normalize_category
from src.pipeline.extract import extract_with_fallback, known_venue_names
from src.pipeline.store_event import _category_id, find_venue

logger = get_logger(__name__)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true",
                        help="записать изменения (без флага — только показать)")
    parser.add_argument("--limit", type=int, default=200)
    args = parser.parse_args()

    setup_logging()
    Base.metadata.create_all(engine)

    client = LLMClient()
    updated = unchanged = failed = 0
    cost_total = 0.0

    with session_scope() as db:
        # Только черновики: опубликованное уже ушло в канал, менять нельзя
        events = list(
            db.scalars(
                select(Event).where(Event.status.in_(["draft", "approved"])).limit(args.limit)
            ).all()
        )
        print(f"Событий к пересборке: {len(events)}\n")

        for event in events:
            link = db.scalar(select(EventSource).where(EventSource.event_id == event.id))
            if link is None:
                continue
            raw = db.get(RawItem, link.raw_item_id)
            if raw is None or not raw.raw_text:
                continue

            text = f"Дата публикации: {raw.published_at}\nТекст:\n{raw.raw_text}"
            try:
                result, cost = extract_with_fallback(
                    client, text=text, venue_names=known_venue_names(db)
                )
            except LLMError as exc:
                logger.warning("Не удалось пересобрать %r: %s", event.title[:40], exc)
                failed += 1
                continue
            cost_total += float(cost)

            if not result.is_event or result.event is None:
                continue
            ev = result.event

            changes = []
            # Даты: модель теперь заполняет ends_at у длительных событий
            # («юбилей Синицы» идёт 10-12 декабря). Без этого пересборка
            # оставляла событие однодневным, и оно пропадало 11-го числа.
            if ev.starts_at is not None and ev.starts_at != event.starts_at:
                changes.append(
                    f"начало: {event.starts_at} -> {ev.starts_at}"
                )
                event.starts_at = ev.starts_at
            if ev.ends_at != event.ends_at:
                changes.append(f"конец: {event.ends_at} -> {ev.ends_at}")
                event.ends_at = ev.ends_at
            if ev.title and ev.title.strip() != event.title:
                changes.append(f"название: {event.title[:30]!r} -> {ev.title[:30]!r}")
                event.title = ev.title[:500]
            if ev.venue_name and ev.venue_name != event.venue_name_raw:
                changes.append(f"место: {event.venue_name_raw!r} -> {ev.venue_name!r}")
                event.venue_name_raw = ev.venue_name[:300]
                venue = find_venue(db, ev.venue_name)
                if venue is not None:
                    event.venue_id = venue.id
            if ev.description and ev.description != event.description:
                changes.append("описание")
                event.description = ev.description
            if ev.price_min is not None and event.price_min is None:
                changes.append(f"цена: {ev.price_min}")
                from decimal import Decimal

                event.price_min = Decimal(str(ev.price_min))
            if ev.price_note and ev.price_note != event.price_note:
                changes.append(f"цена-текст: {event.price_note!r} -> {ev.price_note!r}")
                event.price_note = ev.price_note[:255]

            slug = normalize_category(ev.category)
            cat_id = _category_id(db, slug)
            if cat_id is not None and event.category_id != cat_id:
                changes.append(f"категория: {slug}")
                event.category_id = cat_id

            if changes:
                updated += 1
                print(f"~ {event.title[:45]}")
                for ch in changes:
                    print(f"    {ch}")
            else:
                unchanged += 1

        print(
            f"\nОбновлено: {updated}, без изменений: {unchanged}, ошибок: {failed}, "
            f"стоимость ${cost_total:.4f}"
        )
        if not args.apply:
            print("\nПоказан план. Записать: добавь --apply")
            db.rollback()
        else:
            print("\nИзменения сохранены")

    return 0


if __name__ == "__main__":
    sys.exit(main())
