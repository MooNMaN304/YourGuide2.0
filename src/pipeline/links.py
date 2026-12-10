"""Сылки в постах: где купить билет и куда смотреть афишу.

В посте про концерт часто есть и ссылка на билеты (vk.cc, qtickets,
quicktickets), и ссылка на группу. Первая полезнее человеку: он хочет
купить билет, а не перечитать пост.
"""

from __future__ import annotations

import re

#: Ссылки на продажу билетов.
_TICKET_HOSTS = (
    "qtickets",
    "quicktickets",
    "kassir",
    "ticketland",
    "afisha",
    "vk.cc",
    "clck.ru",
    "timepad",
    "yandex.ru/afisha",
)

#: «билеты здесь: <ссылка>», «купить билет — <ссылка>».
_TICKET_CONTEXT = re.compile(
    r"(билет\w*|купить|регистрац\w*|запись|запис[аь]\w*|приобрести)"
    r"[^.!?\n]{0,60}?"
    r"(https?://[^\s)\]<>]+|vk\.cc/[\w-]+|clck\.ru/[\w-]+)",
    re.IGNORECASE,
)

_URL = re.compile(r"https?://[^\s)\]<>]+|vk\.cc/[\w-]+|clck\.ru/[\w-]+", re.IGNORECASE)


def extract_ticket_url(text: str) -> str | None:
    """Ссылка на покупку билетов из текста поста.

    Без контекста «билеты» берём только явные билетные домены: иначе
    любая ссылка из поста (группа, рассылка, форма) уедет в пост как
    «купить билет».
    """
    body = text or ""

    for match in _TICKET_CONTEXT.finditer(body):
        url = match.group(2)
        if match.group(1).lower().startswith("регистрац") or match.group(1).lower().startswith("запис"):
            # Регистрация на бесплатный мастер-класс — тоже полезна
            return url.rstrip(".,;")
        return url.rstrip(".,;")

    # Явные билетные домены — даже без слова «билет» рядом
    lower = body.casefold()
    for host in _TICKET_HOSTS:
        position = lower.find(host)
        if position < 0:
            continue
        match = _URL.search(body, max(0, position - 30))
        if match and host in match.group(0).casefold():
            return match.group(0).rstrip(".,;)")
    return None
