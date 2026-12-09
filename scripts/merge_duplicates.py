"""Склейка дублей, которые уже лежат в базе.

Дедуп работает только при создании события: всё, что попало в базу до
появления правил, остаётся копиями (выставка «Хоровод» лежала пятью
записями из пяти пабликов).

Скрипт идёт по событиям и для каждого ищет уже принятую «каноническую»
запись. Совпало — сливает в неё связи и помечает копию отклонённой.
Записи без даты тоже участвуют: иначе выставку не склеить, а дату ей
всё равно не поставить.

    python -m scripts.merge_duplicates
    python -m scripts.merge_duplicates --apply
"""

import argparse
import sys

from sqlalchemy import select

from src.db.base import Base
from src.db.session import engine, session_scope
from src.logger import get_logger, setup_logging
from src.models import Event, EventSource
from src.pipeline.store_event import (
    _is_same_title_extended,
    _texts_share_topic,
    normalize_text,
    title_similarity,
)

logger = get_logger(__name__)


def _fullness(event: Event) -> int:
    """Насколько запись полна: дата, диапазон, цена, описание, место, ссылка."""
    score = 0
    score += 100 if event.starts_at else 0
    score += 50 if event.ends_at else 0
    score += 30 if event.price_min is not None else 0
    score += 20 if event.venue_id else 0
    score += 10 if event.description else 0
    score += 5 if event.source_url else 0
    return score


def _same_event(a: Event, b: Event) -> bool:
    """Одно событие, пришедшее из разных пабликов.

    Осторожность важнее полноты: ложная склейка теряет событие молча,
    а дубль человек увидит в очереди и просто скипнет. Поэтому требуем
    совпадения названий; описание проверяем только когда совпали и дата,
    и заведение — без обоих якорей тексты двух разных афиш неизбежно
    пересекаются («традиции России», «новогодняя программа»).
    """
    # Разные даты — разные события (один бар, два разных вечера).
    if a.starts_at and b.starts_at and a.starts_at.date() != b.starts_at.date():
        return False
    # Разные заведения — разные события.
    if a.venue_id and b.venue_id and a.venue_id != b.venue_id:
        return False

    if normalize_text(a.title) == normalize_text(b.title):
        return True
    if _is_same_title_extended(a.title, b.title):
        return True

    # Похожие описания принимаем только при двух якорях сразу.
    same_day = bool(a.starts_at and b.starts_at)
    same_venue = bool(a.venue_id and b.venue_id)
    if same_day and same_venue:
        return _texts_share_topic(a.description, b.description)
    # Без даты у обоих заведение — единственный якорь, и его одного мало:
    # в театре кукол под одним пабликом идут и «Айболит», и выставка
    # художников, у обоих в описаниях «театр кукол». Требуем почти равное
    # название — общее слово в описании здесь ничего не доказывает.
    if same_venue and not a.starts_at and not b.starts_at:
        return title_similarity(a.title, b.title) >= 0.75
    return False


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()

    setup_logging()
    Base.metadata.create_all(engine)

    with session_scope() as db:
        events = list(
            db.scalars(select(Event).where(Event.status.in_(["draft", "approved"]))).all()
        )
        print(f"Событий к проверке: {len(events)}\n")

        canon: list[Event] = []
        plan: list[tuple[Event, Event]] = []

        for event in events:
            target = next((c for c in canon if _same_event(event, c)), None)
            if target is None:
                canon.append(event)
                continue
            # Оставляем более полную запись; копию помечаем к слиянию.
            if _fullness(event) > _fullness(target):
                canon.remove(target)
                canon.append(event)
                plan.append((target, event))
            else:
                plan.append((event, target))

        for drop, keep in plan:
            print(f"СКЛЕЙКА: {drop.title[:44]!r}")
            print(f"     в:  {keep.title[:44]!r}")

        if not args.apply:
            print(f"\nК склейке: {len(plan)}. Записать: добавь --apply")
            db.rollback()
            return 0

        for drop, keep in plan:
            for link in db.scalars(
                select(EventSource).where(EventSource.event_id == drop.id)
            ).all():
                exists = db.scalar(
                    select(EventSource).where(
                        EventSource.event_id == keep.id,
                        EventSource.raw_item_id == link.raw_item_id,
                    )
                )
                if exists is None:
                    link.event_id = keep.id
            drop.status = "REJECTED"
            drop.needs_review = False

        print(f"\nСклеено: {len(plan)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
