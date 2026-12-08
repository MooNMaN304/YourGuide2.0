"""Повторная обработка постов, упавших на LLM.

Посты в статусе FAILED — это не мусор, а потерянная работа: экстракция
не удалась из-за VPN, лимита или разрыва сети. Сырьё сохранено целиком,
поэтому повторная попытка не стоит ничего, кроме вызова модели.

Запуск:
    python -m scripts.retry_failed            # показать, что будет обработано
    python -m scripts.retry_failed --limit 20 # ограничить пачку
"""

import argparse
import sys

from sqlalchemy import select

from src.config import settings
from src.db.base import Base
from src.db.session import engine, session_scope
from src.llm.client import LLMClient, LLMError
from src.logger import get_logger, setup_logging
from src.models import RawItem, RawItemStatus, Source
from src.pipeline.extract import extract_with_fallback, known_venue_names
from src.pipeline.source_rules import should_skip_post
from src.pipeline.store_event import store_event

logger = get_logger(__name__)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=50)
    args = parser.parse_args()

    setup_logging()
    Base.metadata.create_all(engine)

    client = LLMClient()
    processed = skipped = failed = 0
    cost_total = 0.0

    with session_scope() as db:
        items = list(
            db.scalars(
                select(RawItem)
                .where(RawItem.status == RawItemStatus.FAILED)
                .order_by(RawItem.fetched_at)
                .limit(args.limit)
            ).all()
        )
        print(f"Постов в статусе FAILED: {len(items)}")

        for item in items:
            source = db.get(Source, item.source_id)
            screen = source.external_id if source else None

            # Правила проверяем заново: пост мог устареть, пока лежал
            rule = should_skip_post(published_at=item.published_at, text=item.raw_text)
            if not rule.keep:
                item.status = RawItemStatus.SKIPPED
                item.error = f"устарел при повторе: {rule.reason}"
                skipped += 1
                continue

            text = f"Дата публикации: {item.published_at}\nТекст:\n{item.raw_text}"
            try:
                result, cost = extract_with_fallback(
                    client, text=text, venue_names=known_venue_names(db)
                )
            except LLMError as exc:
                # Снова не вышло (VPN, лимит) — оставляем FAILED, попробуем позже
                logger.warning("Повтор не удался для %s: %s", item.external_id, exc)
                failed += 1
                continue

            cost_total += float(cost)
            item.cost_usd = cost

            if not result.is_event or result.event is None:
                if result.is_event:
                    item.status = RawItemStatus.FAILED
                    item.error = "LLM: is_event=true без event"
                    failed += 1
                else:
                    item.status = RawItemStatus.SKIPPED
                    item.error = f"LLM: не событие — {result.reason or ''}"
                    skipped += 1
                continue

            event, created = store_event(
                db,
                raw_item=item,
                event=result.event,
                source_screen_name=screen,
                review_threshold=settings.CONFIDENCE_REVIEW_THRESHOLD,
            )
            item.status = RawItemStatus.PROCESSED
            processed += 1
            mark = "+" if created else "="
            print(f"  {mark} {event.title[:50]} | {event.starts_at}")

        print(
            f"\nОбработано: {processed}, пропущено: {skipped}, "
            f"снова ошибок: {failed}, стоимость ${cost_total:.4f}"
        )

    return 0


if __name__ == "__main__":
    sys.exit(main())
