"""Пересчёт флагов у уже лежащих событий.

is_long появился позже самих событий, у старых записей он False даже у
месячных выставок. Здесь пересчитываем по датам и заодно убираем «цену 0»,
если в тексте поста не сказано про бесплатный вход.

    python -m scripts.recalc_flags
"""

import sys

from sqlalchemy import select

from src.db.base import Base
from src.db.session import engine, session_scope
from src.logger import get_logger, setup_logging
from src.models import Event, EventSource, RawItem
from src.pipeline.store_event import LONG_EVENT_DAYS, _free_word

logger = get_logger(__name__)


def main() -> int:
    setup_logging()
    Base.metadata.create_all(engine)

    long_marked = long_cleared = zero_fixed = note_filled = 0
    with session_scope() as db:
        for event in db.scalars(select(Event)).all():
            # ── длительное событие ──────────────────────────
            if event.starts_at and event.ends_at:
                should_be_long = (event.ends_at - event.starts_at).days >= LONG_EVENT_DAYS - 1
            else:
                should_be_long = False
            if should_be_long and not event.is_long:
                event.is_long = True
                long_marked += 1
            elif not should_be_long and event.is_long:
                event.is_long = False
                long_cleared += 1

            # ── цена 0 без подтверждения ────────────────────
            if event.price_min is not None and float(event.price_min) == 0:
                link = db.scalar(
                    select(EventSource).where(EventSource.event_id == event.id)
                )
                raw = db.get(RawItem, link.raw_item_id) if link else None
                if not _free_word(raw.raw_text if raw else None):
                    event.price_min = None
                    zero_fixed += 1

            # ── пустое пояснение к цене ─────────────────────
            if (
                event.price_min is None
                and event.price_max is None
                and not (event.price_note or "").strip()
            ):
                event.price_note = "уточняется"
                note_filled += 1

        print(f"Помечено длительными: {long_marked}")
        print(f"Снят флаг длительного: {long_cleared}")
        print(f"Убрана цена 0 без подтверждения: {zero_fixed}")
        print(f"Поставлено «уточняется»: {note_filled}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
