"""Убрать из очереди объявления, которые не являются событиями.

«Расписание занятий на декабрь», «ЦифрАтест», «Декабрь в Rob Roy Bar» —
это режим работы, акция и обзор месяца. Человеку некуда прийти «на
расписание», а в ленте они занимают место каждый день.

Правило консервативное: помечаем только явные случаи по названию,
чтобы не задеть настоящие события.

    python -m scripts.drop_announcements
    python -m scripts.drop_announcements --apply
"""

import argparse
import re
import sys

from sqlalchemy import select

from src.db.base import Base
from src.db.session import engine, session_scope
from src.logger import get_logger, setup_logging
from src.models import Event, EventStatus

logger = get_logger(__name__)

#: Названия-объявления: (регулярка, почему не событие)
ANNOUNCEMENTS = [
    (r"^расписание", "режим занятий, а не мероприятие"),
    (r"расписание (занятий|курсов|мероприят)", "расписание, а не мероприятие"),
    (r"график работы", "график работы"),
    (r"абонемент", "продажа абонементов"),
    (r"набор в (кружок|секцию|студию)", "набор, а не событие"),
    (r"цифратест|цифровой диктант", "всероссийское тестирование"),
    (r"^декабрь в |^январь в |^ноябрь в |в бар$", "обзор месяца"),
    (r"^новогодние каникулы", "период, а не событие"),
]


def _why_announcement(title: str) -> str | None:
    low = (title or "").lower().replace("ё", "е")
    for pattern, reason in ANNOUNCEMENTS:
        if re.search(pattern, low):
            return reason
    return None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()

    setup_logging()
    Base.metadata.create_all(engine)

    found = 0
    with session_scope() as db:
        for event in db.scalars(
            select(Event).where(Event.status.in_([EventStatus.DRAFT, EventStatus.APPROVED]))
        ).all():
            reason = _why_announcement(event.title)
            if reason is None:
                continue
            found += 1
            print(f"  {event.title[:60]!r} — {reason}")
            if args.apply:
                event.status = EventStatus.REJECTED
                event.needs_review = False

        print(f"\nНайдено объявлений: {found}")
        if not args.apply:
            print("Записать: добавь --apply")
            db.rollback()
    return 0


if __name__ == "__main__":
    sys.exit(main())
