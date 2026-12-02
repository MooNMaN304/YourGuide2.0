"""Наполнение venue из scripts/venues_data.py + тестовый опрос VK.

Запуск:
    python -m scripts.seed_venues            # только записать заведения в БД
    python -m scripts.seed_venues --probe    # + опросить 2 VK-сообщества

Без VK_SERVICE_TOKEN собирается только справочник (бесплатно, без сети).
"""

import argparse
import sys

from sqlalchemy import func, select

from src.collectors.base import CollectorError
from src.collectors.vk import VKCollector
from src.config import settings
from src.db.base import Base
from src.db.session import engine, session_scope
from src.logger import get_logger, setup_logging
from src.models import Source, SourceKind, Venue
from src.pipeline.prefilter import prefilter
from src.pipeline.store import store_collected

logger = get_logger(__name__)

# Сообщества для быстрой проверки: одно с заведениями, одно с клубом
PROBE_GROUPS = ["coffeeway", "iconlipetsk"]


def seed(db) -> tuple[int, int]:
    """Вернуть (добавлено, обновлено) по заведениям."""
    from scripts.venues_data import VENUES

    added = updated = 0
    for row in VENUES:
        existing = db.scalar(
            select(Venue).where(Venue.name == row["name"], Venue.city == "Липецк")
        )
        if existing:
            # Дозаполняем соцсети, если раньше не были известны
            changed = False
            for field, value in (("vk_screen_name", row.get("vk")), ("tg_username", row.get("tg"))):
                if value and not getattr(existing, field):
                    setattr(existing, field, value)
                    changed = True
            if row.get("url") and not existing.url:
                existing.url = row["url"]
                changed = True
            updated += int(changed)
            continue

        db.add(
            Venue(
                name=row["name"],
                address=row["address"],
                city="Липецк",
                url=row.get("url"),
                vk_screen_name=row.get("vk"),
                tg_username=row.get("tg"),
            )
        )
        added += 1

    db.flush()
    return added, updated


def get_or_create_vk_source(db, screen_name: str) -> Source:
    src = db.scalar(
        select(Source).where(Source.kind == SourceKind.VK, Source.external_id == screen_name)
    )
    if src:
        return src
    from scripts.venues_data import VK_SOURCES

    src = Source(
        kind=SourceKind.VK,
        name=screen_name,
        external_id=screen_name,
        url=f"https://vk.com/{screen_name}",
        poll_interval_min=60,
    )
    db.add(src)
    db.flush()
    logger.info("Создан VK-источник: %s (заведения: %s)", screen_name,
                ", ".join(VK_SOURCES.get(screen_name, [])))
    return src


def probe(db, screen_name: str) -> None:
    source = get_or_create_vk_source(db, screen_name)
    collector = VKCollector(limit=10)
    try:
        items = collector.fetch(source)
    except CollectorError as exc:
        logger.error("VK %s: %s (blocked=%s)", screen_name, exc, exc.blocked)
        return

    store_collected(db, source, items)

    # Что увидит префильтр: посты с одной картинкой и без текста он срежет,
    # хотя это как раз типичная афиша — такие надо считать отдельно.
    kept = cut = 0
    image_only = [i for i in items if i.payload and i.payload.get("image_only")]
    for item in items:
        if prefilter(item.text).keep:
            kept += 1
        else:
            cut += 1

    logger.info(
        "VK %s: всего %d | пройдут префильтр %d | срежутся %d | из них афиш-картинок %d",
        screen_name, len(items), kept, cut, len(image_only),
    )
    for item in image_only[:3]:
        logger.info("  афиша без текста: %s", item.url)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--probe", action="store_true", help="опросить тестовые VK-сообщества")
    args = parser.parse_args()

    setup_logging()
    Base.metadata.create_all(engine)

    with session_scope() as db:
        added, updated = seed(db)
        total = db.scalar(select(func.count()).select_from(Venue))
        logger.info("Заведения: добавлено %d, обновлено %d, всего в БД %d", added, updated, total)

        if not args.probe:
            return 0

        if not settings.VK_SERVICE_TOKEN:
            logger.warning(
                "VK_SERVICE_TOKEN не задан — пропускаю опрос VK. "
                "Ключ: dev.vk.com → Мои приложения → Standalone → Ключи доступа."
            )
            return 0

        for group in PROBE_GROUPS:
            probe(db, group)

    return 0


if __name__ == "__main__":
    sys.exit(main())
