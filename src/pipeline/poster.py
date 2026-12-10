"""Какую картинку из поста поставить в событие.

В посте афишного паблика 5–10 картинок: сама афиша, фото с прошлого
мероприятия, коллаж, логотип. Для поста в канал нужна афиша.

Без скачивания картинок отличить афишу от фото нельзя, поэтому работаем
по тому, что даёт VK: порядок вложений и размеры. Афиша обычно первая
и крупная; логотип и иконка — мелкие. Это эвристика, и она ошибается,
поэтому человек всегда может заменить картинку в боте.
"""

from __future__ import annotations

#: Минимальный размер по короткой стороне: меньше — логотип или иконка.
MIN_SIDE = 400
#: Минимальное соотношение сторон-«полосок» — иконка группы часто 1:1.
MIN_AREA = 400 * 400


def best_poster_heuristic(images: list[str]) -> str | None:
    """Первая крупная картинка поста — с оговорками.

    images приходят в порядке вложений, как их отдал VK: афиша почти
    всегда идёт первой. Берём первую, исключая явно мелкие — их размер
    известен по параметрам URL (`size=75x75`).
    """
    for url in images:
        if not url:
            continue
        if _is_small(url):
            continue
        return url
    # Всё оказалось мелким — лучше мелкая картинка, чем никакой.
    return images[0] if images else None


def _is_small(url: str) -> bool:
    """URL указывает на маленькую картинку (иконка, превью)."""
    marker = "size="
    position = url.find(marker)
    if position < 0:
        return False
    tail = url[position + len(marker) : position + len(marker) + 20]
    numbers = tail.split("x")
    if len(numbers) < 2:
        return False
    try:
        width = int("".join(ch for ch in numbers[0] if ch.isdigit()))
        height = int("".join(ch for ch in numbers[1].split("?")[0] if ch.isdigit()))
    except ValueError:
        return False
    if width == 0 or height == 0:
        return False
    return width * height < MIN_AREA or min(width, height) < MIN_SIDE
