"""Детерминированный ключ дедупликации события — уровень 1.

Идея: два события из разных постов — одно и то же, если после нормализации
совпадают название, дата (день) и место. Никакой модели, никакой платы:
решение воспроизводимо и объяснимо.

Нормализация намеренно агрессивная: афиши одного события в разных группах
почти никогда не совпадают побайтово («КЛУБНАЯ НОСТАЛЬГИЯ 2.0» / «Клубная
ностальгия 2.0 ✨» / «Клубная ностальгия — вечеринка»).

Что ключ НЕ делает: не склеивает серии («Выходные в баре» каждую неделю) —
разные даты дают разные ключи. И не угадывает при отсутствии даты.
"""

import re
import unicodedata

# Слова, которые не различают события, а только украшают название
_FILLER_WORDS = {
    "концерт", "вечеринка", "афиша", "праздник", "мероприятие", "встреча",
    "вечер", "шоу", "программа", "фестиваль", "экскурсия", "мастер",
    "класс", "лекция", "выступление", "приглашаем", "ждем", "ждём",
    "подробности", "фото", "билеты", "вход", "начало",
}

_PUNCT = re.compile(r"[^\w\s]+", re.UNICODE)
_WHITESPACE = re.compile(r"\s+")


def normalize_text(value: str | None) -> str:
    """Привести текст к сравнимому виду: регистр, ё→е, без пунктуации и лишних слов."""
    if not value:
        return ""

    text = unicodedata.normalize("NFKC", value).casefold()
    text = text.replace("ё", "е")
    text = _PUNCT.sub(" ", text)
    words = [w for w in _WHITESPACE.sub(" ", text).split() if w and w not in _FILLER_WORDS]
    return " ".join(words)


def normalize_venue(value: str | None) -> str:
    """Место: убираем кавычки, «в», название города и типовые обёртки."""
    text = normalize_text(value)
    for word in ("г", "город", "липецк", "ул", "улица"):
        text = re.sub(rf"\b{word}\b", " ", text)
    return _WHITESPACE.sub(" ", text).strip()


def dedup_key(
    *,
    title: str | None,
    starts_at,
    venue_name: str | None,
) -> str:
    """Ключ уровня 1. Пустая дата или название делает ключ неполным.

    Возвращает строку 'title|YYYY-MM-DD|venue'. Если чего-то не хватает —
    пустая строка: такой случай решается выше правилами уровня 2 или вручную,
    а не склейкой вслепую.
    """
    norm_title = normalize_text(title)
    norm_venue = normalize_venue(venue_name)

    if not norm_title or starts_at is None:
        return ""

    day = starts_at.date().isoformat()
    return f"{norm_title}|{day}|{norm_venue}"


def titles_similar(a: str | None, b: str | None) -> bool:
    """Мягкое сравнение названий без rapidfuzz: одно содержимое в другом.

    Закрывает случай «Клубная ностальгия» vs «Клубная ностальгия 2.0»
    без внешних зависимостей. Случай, где порядок слов разный и лишних слов
    много, останется на уровень 2 (rapidfuzz) или ручную проверку.
    """
    na, nb = normalize_text(a), normalize_text(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    shorter, longer = sorted((na, nb), key=len)
    # Разрешаем отличие не больше 30% длины — иначе «вечер» склеится с «вечер джаза»
    return len(shorter) >= 0.7 * len(longer) and shorter in longer


def resolve_venue_name(
    extracted_venue: str | None,
    *,
    venue_by_source: dict[str, str] | None = None,
    source_screen_name: str | None = None,
) -> str | None:
    """Какое место писать в ключ.

    Приоритет: место, названное в тексте афиши; если его нет — заведение,
    которому принадлежит сам источник. Без этого события из v_megapolis
    сравнивались бы по строке 'v_megapolis', а из другого источника того же
    клуба — по 'КРК Мегаполис', и дубль бы не склеился.
    """
    if extracted_venue:
        return extracted_venue
    if venue_by_source and source_screen_name:
        return venue_by_source.get(source_screen_name)
    return None


def starts_at_is_suspicious(starts_at, published_at) -> bool:
    """Похожа ли дата события на выдуманную.

    Два признака:
    1. Совпадает с датой поста — модель подставила published_at (проверено
       на живых данных: 4 из 16 событий получали ровно эту дату).
    2. Ровно полночь 1-го числа — модель не нашла дату и взяла начало
       месяца, о котором шла речь в тексте («спектакли декабря» -> 1.12).

    Совпадение дня, а не времени: афиша «сегодня» вполне может иметь дату,
    равную дате поста. Флаг — повод для взгляда человека, а не отказ.
    """
    if starts_at is None:
        return False
    # Полночь первого числа — почти всегда подстановка, а не реальное время
    if starts_at.day == 1 and starts_at.hour == 0 and starts_at.minute == 0:
        return True
    if published_at is None:
        return False
    return starts_at.date() == published_at.date()


# ── Уровень 2: похожесть названий ──────────────────────────────
def title_tokens(value: str | None) -> set[str]:
    """Значимые слова названия: короткие (предлоги, «на», «для») отбрасываем."""
    return {w for w in normalize_text(value).split() if len(w) > 3}


def title_similarity(a: str | None, b: str | None) -> float:
    """Насколько одно название содержится в другом (0..1).

    Почему не сравнение строк и не жаккар: «Киноклуб Ностальгия: Земля дрожит»
    и «Кинопоказ Земля дрожит» — одно событие, но объединение множеств даёт
    всего 0.40. Считаем долю общих слов от МЕНЬШЕГО множества: 2 из 3 = 0.67.

    Защита от ложных склеек: если в меньшем названии меньше 3 значимых слов,
    покрытие ненадёжно — «За одним столом» (2 слова) целиком входит в
    «За одним столом: Кузнецовы, короли фарфора», но это разные выпуски.
    Для коротких названий требуем взаимного покрытия (жаккар).
    """
    ta, tb = title_tokens(a), title_tokens(b)
    if not ta or not tb:
        return 0.0

    small, large = sorted((ta, tb), key=len)
    if len(small) < 3:
        return len(ta & tb) / len(ta | tb)
    return len(small & large) / len(small)
