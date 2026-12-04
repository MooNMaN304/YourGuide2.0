"""Поиск заведений, которых не хватает в справочнике.

Идея: собирать не «от заведений», а «от событий». Агрегаторы афиши (afishalp,
openlip48, invite48) публикуют события десятков мелких мест. Если в событии
названо место, которого нет в venue — это кандидат в справочник, найденный
по факту, а не по догадке.

Выводит список с частотой: место, встречающееся в 3+ событиях, почти наверняка
что-то с живым расписанием, а не случайное слово.

Запуск:
    python -m scripts.find_missing_venues
    python -m scripts.find_missing_venues --apply   # записать кандидатов в файл
"""

import argparse
import sys
from collections import Counter
from pathlib import Path

from sqlalchemy import select

from src.db.base import Base
from src.db.session import engine, session_scope
from src.logger import get_logger, setup_logging
from src.models import Event, Venue
from src.pipeline.dedup import normalize_text

logger = get_logger(__name__)

OUT_FILE = Path("data/missing_venues.txt")
MIN_MENTIONS = 2


def known_venue_names(db) -> set[str]:
    return {normalize_text(v.name) for v in db.scalars(select(Venue)).all() if v.name}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="записать кандидатов в файл")
    parser.add_argument("--min", type=int, default=MIN_MENTIONS, help="минимум упоминаний")
    args = parser.parse_args()

    setup_logging()
    Base.metadata.create_all(engine)

    with session_scope() as db:
        known = known_venue_names(db)
        all_events = db.scalars(select(Event)).all()

    # События без venue_id, но с названием места от модели: место не найдено
    # в справочнике — либо оно новое, либо модель написала его иначе.
    orphans = [e for e in all_events if e.venue_id is None and e.venue_name_raw]

    print(f"\nСобытий всего: {len(all_events)}, с нераспознанным местом: {len(orphans)}\n")
    print("Заведений в справочнике:", len(known))
    print("Кандидаты — места, которые называет модель, но в справочнике их нет:\n")

    counter: Counter[str] = Counter()
    examples: dict[str, str] = {}
    for e in orphans:
        name = e.venue_name_raw.strip()
        key = normalize_text(name)
        if not key or key in known:
            continue
        counter[name] += 1
        examples.setdefault(name, e.title[:60])

    if not counter:
        print("  (не найдено — все упомянутые места уже есть в справочнике)")
        return 0

    print(f"{'место':<40}{'упоминаний':<12}пример события")
    print("-" * 100)
    rows = []
    for name, count in counter.most_common():
        if count < args.min:
            continue
        print(f"{name[:38]:<40}{count:<12}{examples[name]}")
        rows.append(name)

    if not rows:
        print(f"\nНет мест с {args.min}+ упоминаниями — снизь порог через --min 1")

    if args.apply and rows:
        OUT_FILE.parent.mkdir(exist_ok=True)
        with OUT_FILE.open("a", encoding="utf-8") as fh:
            for name in rows:
                fh.write(f"{name} |  |  |  |  | найдено по {counter[name]} упоминаниям\n")
        print(f"\nЗаписано в {OUT_FILE}: {len(rows)} кандидатов")
        print("Разбери файл и проверь: python -m scripts.add_venues data/missing_venues.txt")
    return 0


if __name__ == "__main__":
    sys.exit(main())
