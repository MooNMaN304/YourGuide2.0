"""Поиск дублей уровня 2 в уже собранной афише — чистые функции, без LLM.

Уровень 1 (точный ключ title|дата|место) ловит только побайтовые совпадения
названий. На реальных данных одно событие приходит с разными названиями:
«Киноклуб Ностальгия: Земля дрожит» и «Кинопоказ Земля дрожит»,
«WANTED: ТВОЯ ЗВЕЗДА В GTA» и «Открытие новой локации Rob Roy Bar в GTA».

Сравнение без модели и без rapidfuzz: пересечение значимых слов названий.
Дёшево, объяснимо, воспроизводимо. Модель здесь не нужна — она давала бы
разные ответы на одном и том же тексте, а дедуп обязан быть стабильным.

Запуск:
    python -m scripts.find_duplicates           # показать пары-кандидаты
    python -m scripts.find_duplicates --merge   # склеить очевидные (>= порога)
"""

import argparse
import sys
from collections import defaultdict

from sqlalchemy import select

from src.db.base import Base
from src.db.session import engine, session_scope
from src.logger import get_logger, setup_logging
from src.models import Event, EventSource
from src.pipeline.dedup import normalize_text

logger = get_logger(__name__)


def token_set(value: str | None) -> set[str]:
    """Значимые слова названия для сравнения.

    Отбрасываем короткие слова (предлоги, «для», «на») — они не различают
    события и только раздувают совпадение.
    """
    return {w for w in normalize_text(value).split() if len(w) > 3}


def similarity(a: str | None, b: str | None) -> float:
    """Насколько одно название содержится в другом.

    Почему не жаккар: «Киноклуб Ностальгия: Земля дрожит» и «Кинопоказ
    Земля дрожит» — одно событие, но объединение множеств даёт всего 0.40.
    Считаем долю общих слов от МЕНЬШЕГО множества: там 2 из 3 = 0.67.

    Защита от ложных склеек: если в меньшем названии меньше 3 значимых слов,
    понимание ненадёжно — «За одним столом» (2 слова) содержится в
    «За одним столом: Кузнецовы, короли фарфора», но это разные выпуски.
    В таком случае считаем по жаккару: короткое название должно покрыть
    и длинное тоже, а оно не покроет.
    """
    ta, tb = token_set(a), token_set(b)
    if not ta or not tb:
        return 0.0

    small, large = sorted((ta, tb), key=len)
    containment = len(small & large) / len(small)

    if len(small) < 3:
        # Короткое название: требовать взаимного покрытия
        return len(ta & tb) / len(ta | tb)

    return containment


def same_day(a: Event, b: Event, tolerance_days: int = 1) -> bool:
    if a.starts_at is None or b.starts_at is None:
        return False
    return abs((a.starts_at.date() - b.starts_at.date()).days) <= tolerance_days


def same_venue(a: Event, b: Event) -> bool:
    """Проверка заведения — только для НЕточных совпадений названий.

    Разные venue_id не гарантируют разные события: у одного поста модель
    могла не распознать место, а название при этом совпадает дословно.
    Поэтому точное совпадение названий склеивается независимо от места,
    а похожесть на уровне слов дополнительно требует одного заведения.
    """
    va = a.venue_id
    vb = b.venue_id
    if va is None or vb is None:
        return True
    return va == vb


def find_pairs(events: list[Event], threshold: float) -> list[tuple[Event, Event, float]]:
    """Пары-кандидаты с похожими названиями в пределах дня и места."""
    # Группируем по дате — сравниваем только внутри дня, это убирает
    # почти все ложные пары и делает поиск линейным по числу событий в дне.
    by_day: dict = defaultdict(list)
    for e in events:
        if e.starts_at is not None:
            by_day[e.starts_at.date()].append(e)

    pairs = []
    seen: set[tuple] = set()
    for group in by_day.values():
        for i, a in enumerate(group):
            for b in group[i + 1:]:
                key = tuple(sorted([str(a.id), str(b.id)]))
                if key in seen:
                    continue
                seen.add(key)

                exact = normalize_text(a.title) == normalize_text(b.title)
                # Точное название + та же дата: место могло не распознаться
                # в одном из постов, склеивать это мешать не должно.
                if not exact and not same_venue(a, b):
                    continue
                score = similarity(a.title, b.title)
                if score >= threshold:
                    pairs.append((a, b, score))
    return sorted(pairs, key=lambda p: -p[2])


def merge(db, keep: Event, drop: Event) -> None:
    """Склеить: связи переносятся, лишнее событие помечается rejected."""
    for link in db.scalars(
        select(EventSource).where(EventSource.event_id == drop.id)
    ).all():
        exists = db.scalar(
            select(EventSource).where(
                EventSource.event_id == keep.id,
                EventSource.raw_item_id == link.raw_item_id,
            )
        )
        if not exists:
            db.add(EventSource(event_id=keep.id, raw_item_id=link.raw_item_id))
        db.delete(link)

    # Берём более длинное описание — оно обычно информативнее
    if (drop.description or "") and len(drop.description) > len(keep.description or ""):
        keep.description = drop.description
    keep.confidence = max(keep.confidence or 0, drop.confidence or 0)
    if drop.starts_at and (keep.starts_at is None or drop.starts_at < keep.starts_at):
        keep.starts_at = drop.starts_at

    drop.status = "rejected"  # noqa: SLF001 — EventStatus.REJECTED строкой безопаснее для SQLite


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--threshold", type=float, default=0.6)
    parser.add_argument("--merge", action="store_true", help="склеить найденные пары")
    parser.add_argument("--show-all", action="store_true", help="печатать все пары")
    args = parser.parse_args()

    setup_logging()
    Base.metadata.create_all(engine)

    with session_scope() as db:
        events = list(
            db.scalars(
                select(Event).where(Event.status.in_(["draft", "approved", "published"]))
            ).all()
        )
        print(f"Событий к проверке: {len(events)}")

        pairs = find_pairs(events, args.threshold)
        print(f"Пар-кандидатов (похожесть >= {args.threshold}): {len(pairs)}\n")

        shown = pairs if args.show_all else pairs[:30]
        for a, b, score in shown:
            day = a.starts_at.date() if a.starts_at else "?"
            print(f"[{score:.2f}] {day}  {a.title[:44]!r}")
            print(f"             vs  {b.title[:44]!r}")
            print(f"             {a.status} / {b.status}")

        if args.merge:
            merged = 0
            for a, b, _score in pairs:
                # Склеиваем только когда оба ещё в черновиках: опубликованное
                # уже ушло в канал, отзывать пост нельзя.
                if a.status == "draft" and b.status == "draft":
                    merge(db, a, b)
                    merged += 1
            print(f"\nСклеено пар: {merged}")
        else:
            print("\nСухо. Склеить: добавь --merge")

    return 0


if __name__ == "__main__":
    sys.exit(main())
