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
from src.pipeline.categories import CATEGORIES, categorize_by_title, normalize_category

logger = get_logger(__name__)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="записать в БД")
    parser.add_argument(
        "--from-other",
        action="store_true",
        help="переразложить и те, что лежат в «Другом»",
    )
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

        query = select(Event).where(Event.category_id.is_(None))
        if args.from_other:
            other = by_slug.get("other")
            if other is not None:
                query = select(Event).where(
                    (Event.category_id.is_(None)) | (Event.category_id == other.id)
                )
        events = db.scalars(query).all()
        print(f"Событий на пересчёт: {len(events)}\n")

        stats: dict[str, int] = {}
        moved = 0
        for event in events:
            # Ищем признаки и в названии, и в описании: «Кинопоказ» часто
            # только в описании, а заголовок — просто название фильма
            slug = normalize_category(f"{event.title} {event.description or ''}")
            # Не распозналось по описанию — смотрим одно название
            if slug == "other":
                slug = categorize_by_title(event.title)
            stats[slug] = stats.get(slug, 0) + 1

            if args.apply and slug != "other":
                category = by_slug.get(slug)
                if category is not None and event.category_id != category.id:
                    event.category_id = category.id
                    moved += 1

        print(f"{'категория':<12}{'событий':>8}")
        print("-" * 24)
        for slug, count in sorted(stats.items(), key=lambda x: -x[1]):
            name = CATEGORIES.get(slug, ("?", 0))[0]
            print(f"{name:<28}{count:>8}")

        if args.apply:
            print(f"\nЗаписано категорий: {moved}")
        else:
            print("\nСухо. Записать: добавь --apply")

    return 0


if __name__ == "__main__":
    sys.exit(main())
