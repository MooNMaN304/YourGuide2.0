"""Экспорт базы в JSON для переноса между машинами.

Нужен один раз — при переезде с SQLite на сервер. Из SQLite в PostgreSQL
напрямую не перенести, поэтому выгружаем через общий формат.

Экспортируется:
- venom (заведения), category (категории), source (источники)
- event (события) — кроме того, что уже устарело
- raw_item — только по событиям в очереди (сырьё всей истории не нужно,
  оно весит больше всего и для работы не требуется)
- event_sources — связи

Post — черновики публикаций — тоже переносится: по нему видно, что уже ушло.

Запуск:
    python -m scripts.export_db --out dump.json
    python -m scripts.export_db --out dump.json --all-raw   # с полным сырьём
"""

import argparse
import json
import sys
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from sqlalchemy import select

from src.db.base import Base
from src.db.session import engine, session_scope
from src.logger import get_logger, setup_logging
from src.models import (
    Category,
    Event,
    EventSource,
    EventStatus,
    Post,
    RawItem,
    Source,
    Venue,
)

logger = get_logger(__name__)


def _default(value):
    """Сериализация типов, которые json не знает."""
    if isinstance(value, (datetime, date)):
        return {"__type__": "datetime", "value": value.isoformat()}
    if isinstance(value, Decimal):
        return {"__type__": "decimal", "value": str(value)}
    if hasattr(value, "hex"):  # UUID
        return {"__type__": "uuid", "value": str(value)}
    raise TypeError(f"не сериализуется: {type(value)} {value!r}")


def dump_rows(rows, columns: list[str]) -> list[dict]:
    return [{c: getattr(row, c) for c in columns} for row in rows]


VENUE_COLS = ["id", "name", "address", "city", "lat", "lon", "url", "phone",
              "vk_screen_name", "tg_username"]
CATEGORY_COLS = ["id", "slug", "name", "parent_id"]
SOURCE_COLS = ["id", "kind", "name", "external_id", "url", "poll_interval_min",
               "is_active", "health", "activity", "last_post_at", "last_success_at",
               "last_error", "consecutive_failures", "last_items_count",
               "avg_items_per_run", "blocked_reason", "reviewed"]
RAW_COLS = ["id", "source_id", "external_id", "content_hash", "raw_text", "raw_html",
            "raw_payload", "published_at", "fetched_at", "status", "error", "cost_usd"]
EVENT_COLS = ["id", "title", "description", "starts_at", "ends_at", "is_all_day", "city",
              "venue_id", "venue_name_raw", "post_text_override", "category_id",
              "price_min", "price_max", "price_note", "source_url", "image_url",
              "confidence", "needs_review", "status", "published_at", "created_at"]
POST_COLS = ["id", "event_id", "text", "image_url", "status", "created_by",
             "external_post_id", "published_at"]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=Path("dump.json"))
    parser.add_argument("--all-raw", action="store_true",
                        help="включить всё сырьё, не только по событиям в очереди")
    args = parser.parse_args()

    setup_logging()
    Base.metadata.create_all(engine)

    with session_scope() as db:
        venues = db.scalars(select(Venue)).all()
        categories = db.scalars(select(Category)).all()
        sources = db.scalars(select(Source)).all()
        events = db.scalars(select(Event)).all()
        posts = db.scalars(select(Post)).all()
        links = db.scalars(select(EventSource)).all()

        if args.all_raw:
            raw = db.scalars(select(RawItem)).all()
        else:
            # Только сырьё, нужное для событий, которые ещё не опубликованы:
            # старые посты для работы не нужны и весят больше всего.
            active_ids = {
                link.raw_item_id
                for link in links
                if any(e.id == link.event_id and e.status != EventStatus.EXPIRED
                       for e in events)
            }
            raw = [db.get(RawItem, rid) for rid in active_ids]
            raw = [r for r in raw if r is not None]

    payload = {
        "meta": {
            "exported_at": datetime.now().isoformat(),
            "app": "YourGuide2.0",
            "counts": {
                "venues": len(venues), "categories": len(categories),
                "sources": len(sources), "events": len(events),
                "raw_items": len(raw), "posts": len(posts), "links": len(links),
            },
        },
        "venue": dump_rows(venues, VENUE_COLS),
        "category": dump_rows(categories, CATEGORY_COLS),
        "source": dump_rows(sources, SOURCE_COLS),
        "raw_item": dump_rows(raw, RAW_COLS),
        "event": dump_rows(events, EVENT_COLS),
        "post": dump_rows(posts, POST_COLS),
        "event_sources": [
            {"event_id": link.event_id, "raw_item_id": link.raw_item_id} for link in links
            if any(r.id == link.raw_item_id for r in raw)
        ],
    }

    args.out.write_text(
        json.dumps(payload, ensure_ascii=False, default=_default, indent=1),
        encoding="utf-8",
    )

    size_mb = args.out.stat().st_size / 1024 / 1024
    print(f"Выгружено в {args.out} ({size_mb:.2f} МБ)")
    for name, count in payload["meta"]["counts"].items():
        print(f"  {name:<12}{count}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
