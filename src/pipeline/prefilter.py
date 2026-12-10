"""Префильтр — бесплатное отсечение мусора ДО вызова LLM.

Это главная экономия бюджета: платим только за то, что прошло этот фильтр.
Правила намеренно грубые. Лучше пропустить лишнее, чем выкинуть событие.
"""

import re
from dataclasses import dataclass

# Слишком короткий текст: приветствие, эмодзи, одно слово
MIN_TEXT_LENGTH = 40
# Слишком длинный: простыня без структуры, дорого и обычно не событие
MAX_TEXT_LENGTH = 8000

# Явный рекламный/служебный шум
_NOISE_PATTERNS = re.compile(
    r"(подпис\w*\s+на\s+(наш\s+)?(канал|группу|сообщество)"
    r"|реклама\s*[:.]?\s*$"
    r"|розыгрыш\s+подпис"
    r"|заработок\s+без\s+вложений"
    r"|оплата\s+только\s+переводом)",
    re.IGNORECASE,
)

# Слова-маркеры события. Наличие хотя бы одного — повод отдать LLM
_EVENT_MARKERS = re.compile(
    r"(\d{1,2}[.:]\d{2}"  # время
    r"|\d{1,2}\s+(январ|феврал|март|апрел|ма[йя]|июн|июл|август|сентябр|октябр|ноябр|декабр)"
    r"|концерт|спектакл|выставк|фестивал|экскурси|лекци|мастер.?класс"
    r"|встреч|премьер|показ|турнир|соревнован|ярмарк|игра|афиш"
    r"|билет|вход\s+(бесплат|свобод)|регистрац)",
    re.IGNORECASE,
)


@dataclass(slots=True)
class PrefilterResult:
    """Решение префильтра по одному тексту."""

    keep: bool
    reason: str = ""
    # Есть ли в тексте явные признаки события — используется для логов и статистики
    has_event_marker: bool = False


#: «Подводим итоги розыгрыша», «победитель определён» — событие уже прошло,
#: и дата в таком посте — дата подведения итогов, а не концерта. Живой случай:
#: «Автограф вечности» собрался из поста с итогами розыгрыша, к нему
#: приклеился настоящий анонс «Любовь поэта», человек отклонил розыгрыш —
#: и концерт пропал из афиши вместе с ним.
_AFTER_EVENT = (
    r"подводим итоги",
    r"итоги розыгрыша",
    r"победител\w* (определ|стал|стала)",
    r"розыгрыш заверш",
    r"спасибо всем,? кто участвов",
    r"генератор случайных чисел (определил|выбрал)",
    r"от всего сердца поздравляем победител",
)


def is_post_event_summary(text: str) -> bool:
    """Пост — итоги уже прошедшего розыгрыша, а не анонс."""
    lower = (text or "").casefold()
    return any(re.search(pattern, lower) for pattern in _AFTER_EVENT)


def prefilter(text: str) -> PrefilterResult:
    """Решить, стоит ли отдавать текст экстрактору.

    Сама функция зовёт LLM.
    """
    if not text or not text.strip():
        return PrefilterResult(keep=False, reason="пустой текст")

    stripped = text.strip()
    if len(stripped) < MIN_TEXT_LENGTH:
        return PrefilterResult(keep=False, reason=f"слишком короткий ({len(stripped)} симв.)")

    if len(stripped) > MAX_TEXT_LENGTH:
        return PrefilterResult(keep=False, reason=f"слишком длинный ({len(stripped)} симв.)")

    if _NOISE_PATTERNS.search(stripped):
        return PrefilterResult(keep=False, reason="рекламный/служебный текст")

    has_marker = bool(_EVENT_MARKERS.search(stripped))
    return PrefilterResult(keep=True, reason="", has_event_marker=has_marker)
