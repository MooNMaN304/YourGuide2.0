"""Восстановление программы события из сырья.

Проблема: старый промпт велел модели выбрать ОДНО событие и «остальное
игнорируй». Посты с программой на день (экскурсия -> обед -> баня) теряли
программу целиком: в description оставалась одна строка.

Хорошая новость: raw_item хранит исходный текст как есть, поэтому ничего
не потеряно — можно пересобрать описание без похода к источнику.

Запуск:
    python -m scripts.rebuild_program            # показать кандидатов
    python -m scripts.rebuild_program --apply    # переписать description
"""

import argparse
import sys

from sqlalchemy import select

from src.db.base import Base
from src.db.session import engine, session_scope
from src.logger import get_logger, setup_logging
from src.models import Event, EventSource, RawItem

logger = get_logger(__name__)

PROGRAM_SYSTEM = """Ты — редактор афиши Липецка. Тебе дан исходный пост и уже
извлечённое из него событие. Задача: восстановить ПОЛНУЮ программу мероприятия.

Если в посте несколько активностей одного мероприятия (экскурсия, обед,
баня, мастер-класс и т.п.) — перечисли их построчно, каждая с временем:
"12:00 Экотропа «...»"
"14:30 Комплексный обед"
"15:00 Баня с пар-мастером"

Правила:
- Только факты из поста. Ничего не выдумывай.
- Если в посте есть телефон для записи или важное условие («запись
  обязательна») — добавь последней строкой.
- После программы — не более 1 строки пояснения, если оно реально важно.
- Если программа уже полностью в описании — верни описание как есть.
- Верни только текст описания, без заголовка и без markdown.

Исходный пост:
{raw}

Сейчас описано так:
{description}
"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="записать в БД")
    parser.add_argument("--limit", type=int, default=30)
    args = parser.parse_args()

    setup_logging()
    Base.metadata.create_all(engine)

    from src.llm.client import LLMClient, LLMError

    client = LLMClient()
    total_cost = 0.0
    changed = 0

    with session_scope() as db:
        # События, у которых сырьё явно богаче описания: в посте есть
        # несколько строк программы, а в description — одна короткая строка.
        events = db.scalars(
            select(Event).where(Event.status.in_(["draft", "approved"]))
        ).all()

        candidates: list[tuple[Event, str]] = []
        for event in events:
            links = db.scalars(
                select(EventSource).where(EventSource.event_id == event.id)
            ).all()
            if not links:
                continue
            raw = db.get(RawItem, links[0].raw_item_id)
            if raw is None:
                continue
            # Признак потери: в сырье есть строки вида "14:30 — ...",
            # а в описании их нет
            if _has_lost_schedule(raw.raw_text, event.description):
                candidates.append((event, raw.raw_text))

        print(f"Кандидатов на восстановление программы: {len(candidates)}\n")

        for event, raw_text in candidates[: args.limit]:
            print(f"— {event.title[:50]} ({event.starts_at})")
            if not args.apply:
                continue
            try:
                text, cost = client.complete_text(
                    system=PROGRAM_SYSTEM.format(
                        raw=raw_text[:3000], description=event.description or "(пусто)"
                    ),
                    user="Восстанови программу.",
                    max_retries=2,
                )
            except LLMError as exc:
                logger.error("Модель недоступна: %s", exc)
                return 1
            total_cost += float(cost)
            if text and text.strip() != (event.description or "").strip():
                event.description = text.strip()
                changed += 1
                print(f"   восстановлено ({len(text)} симв.)")
            else:
                print("   без изменений")

        if args.apply:
            print(f"\nОбновлено описаний: {changed}, стоимость ${total_cost:.4f}")
        else:
            print("\nСухо. Записать: добавь --apply")

    return 0


def _has_lost_schedule(raw_text: str, description: str | None) -> bool:
    """Есть ли в сырье строки расписания, которых нет в описании."""
    import re

    if not raw_text:
        return False
    desc = (description or "").lower()
    lost = 0
    for line in raw_text.splitlines():
        # Строки программы: "14:30 — ..." или "15:00  что-то"
        if re.match(r"^\s*\d{1,2}[:.]\d{2}\s*[—-]", line):
            marker = re.sub(r"\s+", " ", line.lower()).strip()[:25]
            if marker and marker not in desc:
                lost += 1
    return lost > 0


if __name__ == "__main__":
    sys.exit(main())
