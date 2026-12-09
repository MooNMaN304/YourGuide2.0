"""Отчёт о качестве очереди: что готово, а что нет.

Нужен, чтобы человек видел состояние сам, не дожидаясь разбора в чате:
сколько событий можно публиковать сразу, сколько ждёт уточнения.

    /audit в боте
"""

import re
from datetime import UTC, datetime

from sqlalchemy import select

from src.db.session import session_scope
from src.models import Event
from src.publishing.render import clean_description

#: Мусор, который не должен попадать в описание афиши.
_NOISE = (
    (r"подпиш", "призыв подписаться"),
    (r"репост", "просьба репостить"),
    (r"розыгрыш|разыгра", "розыгрыш"),
    (r"https?://|vk\.cc|clck\.ru", "ссылка в описании"),
)


def _problems(event: Event) -> list[str]:
    issues: list[str] = []
    if event.starts_at is None:
        issues.append("без даты")
    if event.venue_id is None:
        issues.append("без места")
    if event.price_min is None and not (event.price_note or "").strip():
        issues.append("без цены")
    desc = clean_description(event.description) if event.description else ""
    if not desc:
        issues.append("без описания")
    for pattern, label in _NOISE:
        if re.search(pattern, desc, re.IGNORECASE):
            issues.append(label)
    if not event.source_url:
        issues.append("без ссылки")
    return issues


def quality_report() -> str:
    """Сводка по черновикам: готово к публикации и что мешает остальным."""
    now = datetime.now(UTC)
    with session_scope() as db:
        drafts = db.scalars(select(Event).where(Event.status == "DRAFT")).all()

    total = len(drafts)
    ready = 0
    reasons: dict[str, int] = {}
    for event in drafts:
        issues = _problems(event)
        # Событие можно показать, если есть дата и место — остальное косметика
        if event.starts_at is not None and event.venue_id is not None and not issues:
            ready += 1
            continue
        for issue in issues:
            reasons[issue] = reasons.get(issue, 0) + 1

    # starts_at в SQLite хранится naive — сравнивать с aware нельзя
    upcoming = sum(
        1
        for e in drafts
        if e.starts_at is not None
        and e.starts_at.replace(tzinfo=UTC) >= now
    )

    lines = [
        "<b>Качество очереди</b>",
        "",
        f"Всего черновиков: {total}",
        f"Полностью готовы: {ready}",
        f"С будущей датой (видно в афише): {upcoming}",
    ]
    if reasons:
        lines.append("")
        lines.append("Мешает публикации:")
        for label, count in sorted(reasons.items(), key=lambda x: -x[1]):
            lines.append(f"  · {label}: {count}")
    lines.append("")
    lines.append("Проверить: /queue — очередь, /list — лента, /home — календарь")
    return "\n".join(lines)
