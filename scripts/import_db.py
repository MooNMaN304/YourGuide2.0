"""Импорт базы из JSON, выгруженного export_db.

Порядок вставки важен: сначала то, на что ссылаются (venue, category,
source), потом то, что ссылается (raw_item, event, post).

Связи восстанавливаются по исходным UUID — их можно не генерировать заново.
Если событие уже есть (тот же id), пропускаем: повторный импорт не должен
плодить дубли.
"""

import argparse
import json
import sys
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID

from src.db.base import Base
from src.db.session import engine, session_scope
from src.logger import get_logger, setup_logging
from src.models import (
    Category,
    Event,
    EventSource,
    EventStatus,
    Post,
    PostStatus,
    RawItem,
    RawItemStatus,
    Source,
    SourceActivity,
    SourceHealth,
    SourceKind,
    Venue,
)

logger = get_logger(__name__)


def revive(value):
    """Обратная операция к сериализатору export_db."""
    if isinstance(value, dict) and "__type__" in value:
        if value["__type__"] == "datetime":
            return datetime.fromisoformat(value["value"])
        if value["__type__"] == "decimal":
            return Decimal(value["value"])
        if value["__type__"] == "uuid":
            return UUID(value["value"])
    if isinstance(value, list):
        return [revive(v) for v in value]
    if isinstance(value, dict):
        return {k: revive(v) for k, v in value.items()}
    return value


def revive_row(row: dict) -> dict:
    return {k: revive(v) for k, v in row.items()}


# Значения enum хранятся именами (SQLAlchemy Enum), а в дампе — значениями
ENUM_FIELDS = {
    "source": {"kind": SourceKind, "health": SourceHealth, "activity": SourceActivity},
    "event": {"status": EventStatus},
    "post": {"status": PostStatus},
    "raw_item": {"status": RawItemStatus},
}


def coerce_enums(table: str, row: dict) -> dict:
    for field, enum_cls in ENUM_FIELDS.get(table, {}).items():
        value = row.get(field)
        if value is None:
            continue
        if isinstance(value, enum_cls):
            continue
        # значение вида 'draft' -> член enum
        row[field] = enum_cls(value)
    return row


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--in", dest="infile", type=Path, required=True)
    parser.add_argument("--wipe", action="store_true",
                        help="удалить существующие данные перед импортом")
    args = parser.parse_args()

    setup_logging()
    Base.metadata.create_all(engine)

    if not args.infile.exists():
        logger.error("файл не найден: %s", args.infile)
        return 1

    data = json.loads(args.infile.read_text(encoding="utf-8"))
    counts = data.get("meta", {}).get("counts", {})
    print(f"Импорт из {args.infile}")
    print(f"  выгружено: {counts}")

    model_map = {
        "venue": (Venue, "venue"),
        "category": (Category, "category"),
        "source": (Source, "source"),
        "raw_item": (RawItem, "raw_item"),
        "event": (Event, "event"),
        "post": (Post, "post"),
    }

    added = {}
    skipped = {}

    with session_scope() as db:
        if args.wipe:
            # Обратный порядок относительно ссылок
            for name in ("event_sources", "post", "event", "raw_item", "source",
                         "category", "venue"):
                if name == "event_sources":
                    db.query(EventSource).delete()
                else:
                    model = model_map[name][0]
                    db.query(model).delete()
            db.flush()
            print("  существующие данные удалены (--wipe)")

        for _name, (model, table) in model_map.items():
            rows = data.get(table, [])
            table_added = table_skipped = 0
            for raw_row in rows:
                row = coerce_enums(table, revive_row(raw_row))
                existing_id = row.get("id")
                if existing_id is not None and db.get(model, existing_id) is not None:
                    table_skipped += 1
                    continue
                db.add(model(**row))
                table_added += 1
            db.flush()
            added[table] = table_added
            skipped[table] = table_skipped

        # Связи — после обеих сторон
        link_added = 0
        for link in data.get("event_sources", []):
            link = revive_row(link)
            exists = db.get(EventSource, (link["event_id"], link["raw_item_id"]))
            if exists is None:
                db.add(EventSource(**link))
                link_added += 1
        db.flush()
        added["event_sources"] = link_added

    print("\nДобавлено:")
    for name, count in added.items():
        skip = skipped.get(name, 0)
        print(f"  {name:<14}{count:>5}  (пропущено существующих: {skip})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
