"""Проставить категории у уже собранных событий.

События, созданные до появления категорий, имеют category_id = NULL.
Категория модели не сохранялась, поэтому восстанавливаем её по названию
и описанию — тем же правилом normalize_category.

Отдельный скрипт, а не миграция: категория угадывается по тексту, и
результат надо один раз посмотреть глазами.

Запуск:
    python -m scripts.backfill_categories           # показать, что получится
    python -m scripts.backfill_categories --apply   # записать
"""

import argparse
import sys

from sqlalchemy import select

from src.db.base import Base
from src.db.session import engine, session_scope
from src.logger import get_logger, setup_logging
from src.models import Category, Event
from src.pipeline.categories import CATEGORIES, normalize_category

logger = get_logger(__name__)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="записать в БД")
    args = parser.parse_args()

    setup_logging()
    Base.metadata.create_all(engine)

    with session_scope() as db:
        # Справочник категорий — если его ещё нет
        by_slug = {c.slug: c for c in db.scalars(select(Category)).all()}
        created = 0
        for slug, (name, _order) in CATEGORIES.items():
            if slug not in by_slug:
                category = Category(slug=slug, name=name)
                db.add(category)
                by_slug[slug] = category
                created += 1
        db.flush()
        if created:
            print(f"Создано категорий: {created}")

        events = db.scalars(select(Event).where(Event.category_id.is_(None))).all()
        print(f"Событий без категории: {len(events)}\n")

        stats: dict[str, int] = {}
        for event in events:
            # Ищем признаки и в названии, и в описании: «Кинопоказ» часто
            # только в описании, а заголовок — просто название фильма
            slug = normalize_category(f"{event.title} {event.description or ''}")
            stats[slug] = stats.get(slug, 0) + 1

            if args.apply:
                category = by_slug.get(slug)
                if category is not None:
                    event.category_id = category.id

        print(f"{'категория':<12}{'событий':>8}")
        print("-" * 24)
        for slug, count in sorted(stats.items(), key=lambda x: -x[1]):
            name = CATEGORIES.get(slug, ("?", 0))[0]
            print(f"{name:<28}{count:>8}")

        if args.apply:
            print(f"\nЗаписано категорий: {len(events)}")
        else:
            print("\nСухо. Записать: добавь --apply")

    return 0


if __name__ == "__main__":
    sys.exit(main())
