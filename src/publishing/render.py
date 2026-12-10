"""Текст поста для события — единая точка рендера.

Одна функция для бота, канала и (позже) сайта: если менять формат поста,
менять здесь, а не в трёх местах.

Правило из PROJECT.md: без эмодзи-мусора, без «Ждём вас!», без призывов.
Дата — главное: читатель должен понять «когда» с первого взгляда.
"""

import re
from datetime import datetime

from src.models import Event

# Ссылки, хэштеги и упоминания в описании — мусор для афиши: ссылку на
# первоисточник пост и так показывает отдельной строкой, а «#квиз» ничего
# не сообщает. Убираем при рендере, а не в промпте: модель всё равно
# иногда переносит их из поста, а чистить регуляркой дешевле и надёжнее.
_DESC_NOISE = re.compile(
    r"(?:https?://|www\.)\S+"          # ссылки
    r"|(?:vk\.cc|clck\.ru|clck\.ru|t\.me)/\S+"  # короткие ссылки
    r"|#\w+"                            # хэштеги
    r"|@\w+"                            # упоминания
)


#: Сколько символов описания влезает в пост и остаётся читаемым.
#: В лимит Telegram (4096 на сообщение) с запасом влезает 900: шапка,
#: расписание и ссылка занимают ещё ~400. Меньше — теряется живость
#: («вспомним, под что зажигали в эпоху кассетников» уже не влезало).
DESCRIPTION_LIMIT = 900


def clean_description(text: str | None, limit: int = DESCRIPTION_LIMIT) -> str:
    """Описание для афиши: без ссылок, тегов и лишней длины.

    Длинное перечисление («лекторий, конные прогулки, турниры, мистерия…»)
    в посте превращается в простыню, которую никто не читает. Обрезаем по
    границе предложения, а не посреди слова.
    """
    if not text:
        return ""
    cleaned = _DESC_NOISE.sub(" ", text)
    # Пустые скобки и двойные пробелы после вырезания
    cleaned = re.sub(r"\(\s*\)|\[\s*\]", " ", cleaned)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    cleaned = cleaned.strip(" \n,;—-")

    if limit and len(cleaned) > limit:
        # Режем по границе предложения, иначе по строке-абзацу, иначе
        # по последнему пробелу — но только если он после последней
        # открывающей скобки: иначе получалось «по телефону +7 (».
        cut = cleaned.rfind(". ", 0, limit)
        if cut < limit * 0.6:
            cut = cleaned.rfind("\n", 0, limit)
        if cut < limit * 0.6:
            cut = cleaned.rfind(
                " ",
                max(limit // 3, cleaned.rfind("(", 0, limit) + 1),
                limit,
            )
        if cut <= 0:
            cut = limit
        cleaned = cleaned[:cut].rstrip(" ,;:—(") + "…"
    return cleaned

# Русские месяцы в родительном падеже — для «3 декабря»
_MONTHS = (
    "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
)

_WEEKDAYS = ("понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье")


def format_when(starts_at: datetime | None, ends_at: datetime | None = None) -> str:
    """'3 декабря, среда, 20:00' — или 'дата уточняется'.

    Длительное событие — «10–12 декабря»: в шапке только диапазон, без
    времени начала. У многодневного события время одно на все дни не имеет
    смысла — «10 декабря, 19:00 — 12 декабря» читается как ошибка, а время
    каждой активности всё равно перечислено в описании.
    Год добавляем, только если событие переходит на следующий.
    """
    if starts_at is None:
        return "дата уточняется"

    # Многодневное: «10–12 декабря», «28 декабря — 8 января 2027»
    if ends_at is not None and ends_at.date() > starts_at.date():
        head = f"{starts_at.day}"
        if starts_at.month != ends_at.month:
            head = f"{head} {_MONTHS[starts_at.month - 1]}"
        tail = f"{ends_at.day} {_MONTHS[ends_at.month - 1]}"
        if ends_at.year != starts_at.year:
            tail += f" {ends_at.year}"
        # «10–12 декабря» — без пробелов; «10 декабря – 19 января» — с пробелами,
        # иначе месяц слипается с тире.
        joiner = " – " if starts_at.month != ends_at.month else "–"
        return f"{head}{joiner}{tail}"

    day = f"{starts_at.day} {_MONTHS[starts_at.month - 1]}"
    weekday = _WEEKDAYS[starts_at.weekday()]
    # Полночь почти всегда означает «время не указано», а не «ровно в 00:00»
    if starts_at.hour == 0 and starts_at.minute == 0:
        return f"{day}, {weekday}"
    return f"{day}, {weekday}, {starts_at:%H:%M}"


def format_price(event: Event) -> str | None:
    """'от 1200 ₽', '1200–2500 ₽', 'на входе 700 ₽', 'вход свободный'.

    Сумма главнее заметки: модель пишет price_note='на входе' и price_min=700,
    и заметка затирала число — в карточке стояло «Цена: на входе» без суммы,
    хотя сумма известна.
    """
    note = (event.price_note or "").strip()

    # price_min = 0 — это «цена не найдена», а не «бесплатно». Модель ставит
    # 0 как заглушку, и в карточке появлялось «уточняется от 0 ₽» или
    # «цены разные 0–7000 ₽». Бесплатный вход пишется словами в price_note.
    low = event.price_min if (event.price_min or 0) > 0 else None
    high = event.price_max if (event.price_max or 0) > 0 else None

    if low is not None and high is not None:
        amount = f"{int(low)} ₽" if low == high else f"{int(low)}–{int(high)} ₽"
    elif low is not None:
        amount = f"от {int(low)} ₽"
    else:
        amount = None

    if amount is None:
        return note or None

    # Заметка, которая уже содержит сумму или говорит о бесплатном входе,
    # не требует добавки: «вход свободный», «500 ₽ с человека».
    if not note:
        return amount
    if any(ch.isdigit() for ch in note):
        return note
    lower = note.casefold()
    if "свобод" in lower or "бесплат" in lower:
        return note
    # «уточняется 600 ₽» — заметка говорит, что цена неизвестна, а число
    # есть: сумма конкретнее, оставляем её одну.
    if "уточня" in lower:
        return amount
    return f"{note} {amount}"


def render_event(event: Event) -> str:
    """Полный текст поста для одного события.

    Если человек отредактировал текст в боте, публикуется его вариант —
    иначе он увидел бы в канале не то, что сохранял.
    """
    override = getattr(event, "post_text_override", None)
    # Пробельная строка — не правка, а мусор: публиковать пустой пост нельзя
    if override and override.strip():
        return override.strip()

    # Категория сверху: по заголовку вроде «Земля Эльзы» не понять,
    # спектакль это или квиз, а человек решает, открывать ли пост, за секунду.
    # <small> Telegram не поддерживает — "can't parse entities: Unsupported
    # start tag", пост не отправлялся вовсе. Существующие теги: b, i, u, s,
    # code, pre, a. Курсив читается как уточнение и POST не ломает.
    category = getattr(event.category, "name", None) if event.category else None
    title_line = f"{event.title}\n<i>{category}</i>" if category else event.title

    lines = [title_line, ""]

    when = format_when(event.starts_at, event.ends_at)
    lines.append(f"Когда: {when}")

    # Заведение найдено в справочнике — его адрес проверен человеком.
    # Адрес «из поста» может прийти с картинки и оказаться опечаткой
    # распознавания: у симфонического оркестра vision прочитал
    # «Октябрьская, 18» вместо «Осипенко, 18». Поэтому справочник главнее,
    # а адрес из поста — только когда заведения нет.
    place = (
        event.venue.name
        if event.venue is not None
        else event.venue_name_raw
    )
    if event.venue is not None and event.venue.address:
        address = event.venue.address
    else:
        address = event.venue_address_raw
    # Заведения нет, но адрес известен — показываем адрес как место
    if not place and address:
        place, address = address, None
    if place and address:
        lines.append(f"Где: {place}, {address}")
    elif place:
        lines.append(f"Где: {place}")
    elif event.city:
        lines.append(f"Где: {event.city}")

    price = format_price(event)
    if price:
        lines.append(f"Цена: {price}")

    # Билеты и регистрация — прямо в шапке, до описания: человек решает
    # «пойду или нет» по дате, месту и цене, и сразу ищет, где взять билет.
    ticket_url = getattr(event, "ticket_url", None)
    if ticket_url:
        lines.append(f"Билеты: {ticket_url}")

    description = clean_description(event.description)
    if description:
        lines.append("")
        lines.append(description)

    if event.source_url:
        lines.append("")
        lines.append(f"Источник: {event.source_url}")

    return "\n".join(lines).strip()


def render_queue_item(event: Event, index: int, total: int) -> str:
    """Текст карточки в боте: номер в очереди + предупреждения."""
    parts = [f"[{index} из {total}]", "", render_event(event)]

    if event.needs_review:
        parts.append("")
        parts.append("⚠️ На проверку: если что — правь перед публикацией")

    return "\n".join(parts).strip()
