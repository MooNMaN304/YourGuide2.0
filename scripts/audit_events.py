"""Аудит черновиков: что не так с каждым событием.

Смотрит глазами редактора: дата, место, цена, описание, ссылка, повторы.
Печатает список проблем по каждому событию, чтобы человек не искал их сам.

    python -m scripts.audit_events
"""

import re
import sys

from sqlalchemy import select

from src.db.base import Base
from src.db.session import engine, session_scope
from src.logger import get_logger, setup_logging
from src.models import Event, EventStatus
from src.publishing.render import render_event

logger = get_logger(__name__)

# Мусор, который не должен попадать в описание афиши.
NOISE = [
    (r"подпиш\w*", "призыв подписаться"),
    (r"репост", "просьба репостить"),
    (r"розыгрыш|разыгра\w+", "розыгрыш"),
    (r"https?://|vk\.cc|\bclck\.ru", "ссылка в описании"),
    (r"#\w+", "хэштег"),
    (r"@\w+", "упоминание"),
    (r"запис\w+ через \w+чку", "запись через человека"),
]


def check(event: Event) -> list[str]:
    """Проблемы события человеческим языком."""
    issues: list[str] = []

    if event.starts_at is None:
        issues.append("нет даты — в афишу не попадёт")
    if event.venue_id is None:
        issues.append("нет заведения")
    elif event.venue is not None and not event.venue.address and not event.venue_address_raw:
        issues.append(f"у заведения «{event.venue.name}» нет адреса")

    if event.price_min is None and not event.price_note:
        issues.append("нет цены")
    if event.price_note and len(event.price_note) > 60:
        issues.append(f"цена-текст слишком длинная: {event.price_note[:50]!r}")
    if event.price_min is not None and event.price_min == 0:
        issues.append("цена 0 — вероятно, ошибка разбора")

    desc = event.description or ""
    if not desc:
        issues.append("нет описания")
    if len(desc) > 700:
        issues.append(f"описание длинное ({len(desc)} симв.)")
    for pattern, label in NOISE:
        if re.search(pattern, desc, re.IGNORECASE):
            issues.append(f"в описании {label}")

    title = event.title or ""
    if len(title) > 90:
        issues.append(f"название длинное ({len(title)} симв.)")
    if title and title == title.lower():
        issues.append("название всё строчными")
    if re.search(r"[\U0001F300-\U0001FAFF]", title):
        issues.append("эмодзи в названии")

    if not event.source_url:
        issues.append("нет ссылки на источник")
    elif "vk.com/" not in event.source_url:
        issues.append(f"ссылка не на паблик: {event.source_url[:50]}")

    return issues


def main() -> int:
    setup_logging()
    Base.metadata.create_all(engine)

    total = 0
    clean = 0
    with session_scope() as db:
        events = db.scalars(
            select(Event)
            .where(Event.status == EventStatus.DRAFT)
            .order_by(Event.starts_at)
        ).all()

        for event in events:
            total += 1
            issues = check(event)
            if not issues:
                clean += 1
                continue
            day = event.starts_at.strftime("%d.%m") if event.starts_at else "  ?  "
            print(f"\n[{day}] {event.title[:70]}")
            for issue in issues:
                print(f"    ! {issue}")

    print(f"\n{'=' * 60}")
    print(f"Всего черновиков: {total}")
    print(f"Без замечаний:    {clean}")
    print(f"С замечаниями:    {total - clean}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
