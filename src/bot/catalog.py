"""Экраны просмотра афиши: календарь, день, лента по категориям.

Утверждение событий живёт в main.py — там одна карточка и кнопки решения.
Здесь другое: человек хочет ПОСМОТРЕТЬ, что вообще есть. Для этого нужен
обзор, а не очередь по одной записи.

Календарь в Telegram — это сетка inline-кнопок 7 в ряд. Точка в подписи
означает «в этот день что-то есть»: без неё человек тыкает все 31 день
подряд. Формат подписи — '9' и '9●': чем короче, тем ровнее сетка.
"""

from __future__ import annotations

import calendar
from datetime import UTC, date, datetime, timedelta

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import selectinload

from src.db.session import session_scope
from src.logger import get_logger
from src.models import Category, Event, EventStatus
from src.publishing.render import clean_description, format_price, format_when

logger = get_logger(__name__)

_MONTHS_NOM = (
    "январь", "февраль", "март", "апрель", "май", "июнь",
    "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь",
)
_MONTHS_NOM_PREP = (
    "январе", "феврале", "марте", "апреле", "мае", "июне",
    "июле", "августе", "сентябре", "октябре", "ноябре", "декабре",
)
_MONTHS_GEN = (
    "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
)
_WEEKDAYS_SHORT = ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")

#: Сколько событий показывать в ленте за раз.
FEED_PAGE = 10
#: Сколько событий показывать на экране дня.
DAY_LIMIT = 15


def _today() -> date:
    """Сегодня по Москве: сервер живёт в UTC, афиша — в Липецке."""
    return (datetime.now(UTC) + timedelta(hours=3)).date()


def _month_title(year: int, month: int) -> str:
    return f"{_MONTHS_NOM[month - 1].capitalize()} {year}"


# ── Календарь ────────────────────────────────────────────────
def days_with_events(year: int, month: int) -> set[int]:
    """Числа месяца, где есть хотя бы одно событие.

    Длительное событие занимает каждый свой день, а не только первый:
    выставка «10 декабря – 19 января» должна светиться и в январе.
    """
    first = date(year, month, 1)
    last_day = calendar.monthrange(year, month)[1]
    last = date(year, month, last_day)
    with session_scope() as db:
        rows = db.execute(
            select(Event.starts_at, Event.ends_at).where(
                Event.status.in_(
                    [EventStatus.DRAFT, EventStatus.APPROVED, EventStatus.PUBLISHED]
                ),
                Event.starts_at.is_not(None),
                Event.starts_at <= datetime.combine(last, datetime.max.time()),
                (Event.ends_at.is_(None))
                | (Event.ends_at >= datetime.combine(first, datetime.min.time())),
            )
        ).all()

    days: set[int] = set()
    for start, _end in rows:
        # Точка — день, когда событие НАЧИНАЕТСЯ. Иначе одна выставка на
        # полтора месяца ставит точку на все 31 день и метка теряет смысл.
        begin = start.date()
        if first <= begin <= last:
            days.add(begin.day)
    return days


def calendar_keyboard(year: int, month: int, *, marked: set[int]) -> InlineKeyboardMarkup:
    """Сетка месяца: 7 колонок, точки у дней с событиями."""
    rows: list[list[InlineKeyboardButton]] = []

    # Заголовок месяца с переключением
    rows.append(
        [
            InlineKeyboardButton(text="‹", callback_data=f"cal:{year}:{month}:prev"),
            InlineKeyboardButton(text=_month_title(year, month), callback_data="noop"),
            InlineKeyboardButton(text="›", callback_data=f"cal:{year}:{month}:next"),
        ]
    )
    rows.append(
        [InlineKeyboardButton(text=d, callback_data="noop") for d in _WEEKDAYS_SHORT]
    )

    today = _today()
    week: list[InlineKeyboardButton] = []
    # Пустые ячейки до первого числа: неделя начинается с понедельника
    first_weekday = date(year, month, 1).weekday()
    for _ in range(first_weekday):
        week.append(InlineKeyboardButton(text=" ", callback_data="noop"))

    for day in range(1, calendar.monthrange(year, month)[1] + 1):
        label = f"{day}●" if day in marked else str(day)
        # Сегодня — выделено скобками: в Telegram нельзя подсветить кнопку
        if (year, month, day) == (today.year, today.month, today.day):
            label = f"[{label}]"
        week.append(
            InlineKeyboardButton(text=label, callback_data=f"day:{year}-{month:02d}-{day:02d}")
        )
        if len(week) == 7:
            rows.append(week)
            week = []
    if week:
        rows.append(week + [InlineKeyboardButton(text=" ", callback_data="noop")] * (7 - len(week)))

    # Категории прямо с главного: в макете это пилюли над календарём,
    # в боте — строки кнопок. Берём самые полные и только непустые.
    counts = category_counts()
    top_cats = sorted(
        (c for c in categories() if counts.get(c.slug)),
        key=lambda c: -counts[c.slug],
    )[:6]
    cat_buttons = [
        InlineKeyboardButton(
            text=f"{c.name} · {counts[c.slug]}", callback_data=f"cat:{c.slug}"
        )
        for c in top_cats
    ]
    for i in range(0, len(cat_buttons), 2):
        rows.append(cat_buttons[i : i + 2])

    rows.append(
        [
            InlineKeyboardButton(text="Лента", callback_data="feed:0"),
            InlineKeyboardButton(text="Неделя", callback_data="week"),
        ]
    )
    # Если есть события с датой только на картинке — даём вход, чтобы
    # человек про них знал, а не натыкался случайно.
    nodate = _count_without_date()
    if nodate:
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"Без даты · {nodate}", callback_data="nodate"
                )
            ]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _count_without_date() -> int:
    with session_scope() as db:
        return db.scalar(
            select(func.count())
            .select_from(Event)
            .where(Event.status == EventStatus.DRAFT, Event.starts_at.is_(None))
        ) or 0


def calendar_text(year: int, month: int, marked: set[int]) -> str:
    today = _today()
    count = len(marked)
    # 1 день / 2 дня / 5 дней — иначе «31 дней»
    if count % 10 == 1 and count % 100 != 11:
        noun = "день"
    elif 2 <= count % 10 <= 4 and not 12 <= count % 100 <= 14:
        noun = "дня"
    else:
        noun = "дней"
    lines = [
        "События Липецка",
        "",
        f"{_MONTHS_NOM_PREP[month - 1].capitalize()} {year}: {count} {noun} с афишей",
    ]
    if (year, month) == (today.year, today.month):
        lines.append("Выбери день или открой ленту.")
    else:
        lines.append(f"Сегодня — {today.day} {_MONTHS_GEN[today.month - 1]}.")
    return "\n".join(lines)


# ── Экран дня ────────────────────────────────────────────────
def events_on_day(day: date, limit: int = DAY_LIMIT) -> list[Event]:
    """События дня, включая длительные, которые идут в этот день."""
    start = datetime.combine(day, datetime.min.time())
    end = datetime.combine(day, datetime.max.time())
    with session_scope() as db:
        rows = db.scalars(
            select(Event)
            .options(selectinload(Event.venue), selectinload(Event.category))
            .where(
                Event.status.in_([EventStatus.DRAFT, EventStatus.APPROVED, EventStatus.PUBLISHED]),
                Event.starts_at.is_not(None),
                # Началось не позже конца этого дня…
                Event.starts_at <= end,
                # …и идёт в этот день. Событие без конца живёт один день:
                # концерт 9 декабря не должен висеть 10-го и 11-го.
                or_(
                    and_(Event.ends_at.is_not(None), Event.ends_at >= start),
                    and_(Event.ends_at.is_(None), Event.starts_at >= start),
                ),
            )
            .order_by(Event.starts_at)
            .limit(limit)
        ).all()
        return list(rows)


def day_card(event: Event, *, with_day: bool = False) -> str:
    """Карточка события: время, название, место, тег.

    with_day — для ленты, где события из разных дней: «9 дек, 19:00».
    """
    when = event.starts_at
    if when is None:
        time_part = "—"
    elif when.hour or when.minute:
        time_part = f"{when:%H:%M}"
    else:
        time_part = "весь день"
    if with_day and when is not None:
        time_part = f"{when.day} {_MONTHS_GEN[when.month - 1]}, {time_part}"
    parts = [f"<b>{time_part}</b>  {_escape(event.title)}"]
    venue = event.venue.name if event.venue is not None else event.venue_name_raw
    if venue:
        parts.append(f"     📍 {_escape(venue)}")
    tag = event.category.name if event.category is not None else None
    if tag:
        parts.append(f"     <i>{_escape(tag)}</i>")
    return "\n".join(parts)


def day_card_html(event: Event, number: int, *, with_day: bool = False) -> str:
    """Карточка для списка: номер, время, название, место, категория.

    Нумеруем — по номеру строится кнопка «открыть». Без номера человек
    видит список, из которого невозможно провалиться в событие.
    """
    when = event.starts_at
    if when is None:
        when_part = "дата не указана"
    elif when.hour or when.minute:
        when_part = f"{when:%H:%M}"
    else:
        when_part = "весь день"
    if with_day and when is not None:
        when_part = f"{when.day} {_MONTHS_GEN[when.month - 1]} · {when_part}"

    venue = event.venue.name if event.venue is not None else event.venue_name_raw
    tag = event.category.name if event.category is not None else None

    lines = [f"<b>{number}.</b> {_escape(event.title)}"]
    meta = [when_part]
    if venue:
        meta.append(_escape(venue))
    lines.append("   " + " · ".join(meta))
    if tag:
        lines.append(f"   <i>{_escape(tag)}</i>")
    return "\n".join(lines)


def day_keyboard(day: date, events: list[Event] | None = None) -> InlineKeyboardMarkup:
    """Кнопки открытия событий, затем стрелки дней и навигация."""
    rows: list[list[InlineKeyboardButton]] = []
    # По кнопке на событие: без этого из списка некуда провалиться
    for number, event in enumerate(events or [], 1):
        short = event.title if len(event.title) <= 28 else event.title[:26] + "…"
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"{number}. {short}",
                    callback_data=f"ev:{event.id}",
                )
            ]
        )

    prev_day = day - timedelta(days=1)
    next_day = day + timedelta(days=1)
    rows.append(
        [
            InlineKeyboardButton(
                text=f"‹ {prev_day.day} {_MONTHS_GEN[prev_day.month - 1]}",
                callback_data=f"day:{prev_day:%Y-%m-%d}",
            ),
            InlineKeyboardButton(
                text=f"{next_day.day} {_MONTHS_GEN[next_day.month - 1]} ›",
                callback_data=f"day:{next_day:%Y-%m-%d}",
            ),
        ]
    )
    rows.append(
        [
            InlineKeyboardButton(text="Календарь", callback_data=f"cal:{day.year}:{day.month}:show"),
            InlineKeyboardButton(text="На главную", callback_data="home"),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _events_word(count: int) -> str:
    if count % 10 == 1 and count % 100 != 11:
        return "событие"
    if 2 <= count % 10 <= 4 and not 12 <= count % 100 <= 14:
        return "события"
    return "событий"


def day_text(day: date, events: list[Event]) -> str:
    header = f"{day.day} {_MONTHS_GEN[day.month - 1]}, {_weekday(day)}"
    if not events:
        return f"<b>{header}</b>\n\nВ этот день событий нет."
    blocks = [f"<b>{header}</b>  ·  {len(events)} {_events_word(len(events))}", ""]
    for number, event in enumerate(events, 1):
        blocks.append(day_card_html(event, number))
        blocks.append("")
    return "\n".join(blocks).strip()


# ── Лента по категориям ──────────────────────────────────────
def categories() -> list[Category]:
    with session_scope() as db:
        return list(db.scalars(select(Category).order_by(Category.name)).all())


def category_counts() -> dict[str, int]:
    """Сколько ближайших событий в каждой категории.

    Пустые категории в меню не показываем, а рядом с названием пишем число —
    иначе человек жмёт «Спорт» и видит пустоту.
    """
    now = datetime.now(UTC)
    with session_scope() as db:
        rows = db.execute(
            select(Category.slug, func.count(Event.id))
            .join(Event, Event.category_id == Category.id)
            .where(
                Event.status.in_(
                    [EventStatus.DRAFT, EventStatus.APPROVED, EventStatus.PUBLISHED]
                ),
                Event.starts_at.is_not(None),
                (Event.starts_at >= now) | (Event.ends_at >= now),
            )
            .group_by(Category.slug)
        ).all()
    return {slug: count for slug, count in rows}


def feed_events(*, slug: str | None = None, offset: int = 0, limit: int = FEED_PAGE) -> list[Event]:
    """Ближайшие события, по желанию — одной категории."""
    now = datetime.now(UTC)
    with session_scope() as db:
        query = (
            select(Event)
            .options(selectinload(Event.venue), selectinload(Event.category))
            .where(
                Event.status.in_([EventStatus.DRAFT, EventStatus.APPROVED, EventStatus.PUBLISHED]),
                Event.starts_at.is_not(None),
                # Показываем и то, что идёт сейчас (длительные события)
                (Event.starts_at >= now) | (Event.ends_at >= now),
            )
        )
        if slug:
            query = query.join(Category, Event.category_id == Category.id).where(
                Category.slug == slug
            )
        rows = db.scalars(query.order_by(Event.starts_at).offset(offset).limit(limit)).all()
        return list(rows)


def week_events(days: int = 7) -> list[Event]:
    """События на ближайшую неделю — по дням."""
    # С начала СЕГОДНЯ, а не с текущей минуты: событие в 14:00 сегодня
    # должно быть видно и в 15:00 — оно ещё идёт.
    start = datetime.combine(_today(), datetime.min.time())
    end = start + timedelta(days=days)
    with session_scope() as db:
        return list(
            db.scalars(
                select(Event)
                .options(selectinload(Event.venue), selectinload(Event.category))
                .where(
                    Event.status.in_(
                        [EventStatus.DRAFT, EventStatus.APPROVED, EventStatus.PUBLISHED]
                    ),
                    Event.starts_at.is_not(None),
                    Event.starts_at < end,
                    (Event.ends_at.is_(None)) | (Event.ends_at >= start),
                )
                .order_by(Event.starts_at)
            ).all()
        )


def week_text(events: list[Event]) -> str:
    """Неделя вперёд: заголовок дня, затем события этого дня.

    Прошедшие дни отбрасываем: старты бывают в прошлом (событие уже идёт),
    и без фильтра неделя начиналась с понедельника недельной давности.
    """
    today = _today()
    events = [
        e
        for e in events
        if e.starts_at is not None
        and (
            e.starts_at.date() >= today
            or (e.ends_at is not None and e.ends_at.date() >= today)
        )
    ]
    if not events:
        return "<b>Неделя</b>\n\nНа эту неделю событий нет."
    blocks: list[str] = []
    current = None
    for event in events:
        # День показа: для идущего фестиваля — сегодня, а не день открытия
        start_day = event.starts_at.date()
        day = start_day if start_day >= today else today
        if day != current:
            current = day
            if blocks:
                blocks.append("")
            blocks.append(f"<b>{day.day} {_MONTHS_GEN[day.month - 1]}, {_weekday(day)}</b>")
        when = f"{event.starts_at:%H:%M}" if (event.starts_at.hour or event.starts_at.minute) else "весь день"
        venue = event.venue.name if event.venue is not None else event.venue_name_raw
        line = f"  {when} — {_escape(event.title)}"
        if venue:
            line += f" · {_escape(venue)}"
        blocks.append(line)
    return "\n".join(blocks)


def events_without_date(limit: int = 20) -> list[tuple[Event, str]]:
    """События без даты с причиной: реклама, идёт сейчас, не событие.

    Дату взять неоткуда, но причины разные: «идёт сейчас» можно публиковать
    с пометкой, а рекламный пост и мусор — только скипать.
    """
    from src.pipeline.no_date import NoDateKind, classify

    with session_scope() as db:
        events = db.scalars(
            select(Event)
            .options(selectinload(Event.venue), selectinload(Event.category))
            .where(Event.status == EventStatus.DRAFT, Event.starts_at.is_(None))
            .order_by(Event.created_at.desc())
            .limit(limit)
        ).all()
        result: list[tuple[Event, str]] = []
        for event in events:
            text = _post_text(db, event)
            kind = classify(text, has_venue=bool(event.venue_name_raw))
            result.append((event, kind.value))
        return result


def _post_text(db, event: Event) -> str:
    """Текст поста, из которого пришло событие."""
    from src.models import EventSource, RawItem

    link = db.scalar(select(EventSource).where(EventSource.event_id == event.id))
    raw = db.get(RawItem, link.raw_item_id) if link else None
    return (raw.raw_text or "") if raw else ""


#: Как объяснить человеку причину, по которой у события нет даты.
_NO_DATE_LABELS = {
    "ongoing": "идёт сейчас",
    "advertising": "реклама, не анонс",
    "not_event": "даты в посте нет",
}


def without_date_text(events: list[tuple[Event, str]]) -> str:
    if not events:
        return "<b>Без даты</b>\n\nТаких событий нет."
    ongoing = [pair for pair in events if pair[1] == "ongoing"]
    blocks = [
        "<b>Без даты</b>",
        "",
        f"Всего: {len(events)} · идёт сейчас: {len(ongoing)}",
        "",
    ]
    for number, (event, kind) in enumerate(events, 1):
        venue = event.venue.name if event.venue is not None else event.venue_name_raw
        label = _NO_DATE_LABELS.get(kind, kind)
        blocks.append(f"<b>{number}.</b> {_escape(event.title)}")
        line = f"   <i>{label}</i>"
        if venue:
            line += f" · {_escape(venue)}"
        blocks.append(line)
        blocks.append("")
    blocks.append("«Идёт сейчас» можно публиковать без даты — открытие уже было.")
    return "\n".join(blocks).strip()


def without_date_keyboard(events: list[tuple[Event, str]]) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(
                text=f"{i}. {(e.title[:26] + '…') if len(e.title) > 26 else e.title}",
                callback_data=f"ev:{e.id}",
            )
        ]
        for i, (e, _kind) in enumerate(events, 1)
    ]
    rows.append([InlineKeyboardButton(text="На главную", callback_data="home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def event_card(event: Event) -> str:
    """Подробная карточка события — то, во что проваливается человек."""
    when = format_when(event.starts_at, event.ends_at)
    venue = event.venue.name if event.venue is not None else event.venue_name_raw
    address = event.venue_address_raw or (
        event.venue.address if event.venue is not None else None
    )
    place = venue or ""
    if address:
        place = f"{place}, {address}" if place else address

    lines = [f"<b>{_escape(event.title)}</b>", ""]
    lines.append(f"Когда: {_escape(when)}")
    if place:
        lines.append(f"Где: {_escape(place)}")
    price = format_price(event)
    if price:
        lines.append(f"Цена: {_escape(price)}")
    if event.category is not None:
        lines.append(f"Раздел: {_escape(event.category.name)}")

    description = clean_description(event.description)
    if description:
        lines.append("")
        lines.append(_escape(description))

    if event.source_url:
        lines.append("")
        lines.append(f"Источник: {_escape(event.source_url)}")
    return "\n".join(lines)


def event_keyboard(event: Event, *, back_to: str = "home") -> InlineKeyboardMarkup:
    """Под карточкой: вернуться туда, откуда пришли, и открыть источник."""
    rows: list[list[InlineKeyboardButton]] = []
    if event.source_url:
        rows.append(
            [InlineKeyboardButton(text="Открыть источник", url=event.source_url)]
        )
    rows.append([InlineKeyboardButton(text="‹ Назад", callback_data=back_to)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def feed_text(title: str, events: list[Event], offset: int = 0) -> str:
    if not events:
        return f"<b>{title}</b>\n\nЗдесь пока пусто."
    blocks = [f"<b>{title}</b>", ""]
    for number, event in enumerate(events, offset + 1):
        blocks.append(day_card_html(event, number, with_day=True))
        blocks.append("")
    return "\n".join(blocks).strip()


def feed_keyboard(
    *, slug: str | None, offset: int, has_more: bool, events: list[Event] | None = None
) -> InlineKeyboardMarkup:
    """Кнопки открытия событий, затем «назад/ещё» и навигация.

    short — чтобы кнопка влезала. В ленте номера продолжаются с offset,
    чтобы человек не путался при подгрузке.
    """
    prefix = "cfeed" if slug else "feed"
    rows: list[list[InlineKeyboardButton]] = []
    for number, event in enumerate(events or [], offset + 1):
        short = event.title if len(event.title) <= 28 else event.title[:26] + "…"
        rows.append(
            [InlineKeyboardButton(text=f"{number}. {short}", callback_data=f"ev:{event.id}")]
        )
    nav: list[InlineKeyboardButton] = []
    if offset > 0:
        nav.append(
            InlineKeyboardButton(
                text="‹ Назад", callback_data=f"{prefix}:{max(offset - FEED_PAGE, 0)}"
            )
        )
    if has_more:
        nav.append(
            InlineKeyboardButton(text="Ещё ›", callback_data=f"{prefix}:{offset + FEED_PAGE}")
        )
    if nav:
        rows.append(nav)
    rows.append(
        [
            InlineKeyboardButton(text="Категории", callback_data="cats"),
            InlineKeyboardButton(text="Календарь", callback_data="home"),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def categories_keyboard(active: str | None = None) -> InlineKeyboardMarkup:
    """Пилюли категорий: 2-3 в ряд, чтобы подписи не обрезались."""
    counts = category_counts()
    # Только категории, где есть что смотреть, и с числом событий
    items = [c for c in categories() if counts.get(c.slug)]
    buttons = [
        InlineKeyboardButton(
            text=f"{'• ' if c.slug == active else ''}{c.name} · {counts[c.slug]}",
            callback_data=f"cat:{c.slug}",
        )
        for c in items
    ]
    rows: list[list[InlineKeyboardButton]] = []
    for i in range(0, len(buttons), 2):
        rows.append(buttons[i : i + 2])
    rows.append(
        [
            InlineKeyboardButton(text="Все события", callback_data="feed:0"),
            InlineKeyboardButton(text="Сегодня", callback_data="home"),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _weekday(day: date) -> str:
    names = ("понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье")
    return names[day.weekday()]


def _escape(text: str | None) -> str:
    """Экранирование HTML: названия приходят из постов с < и &."""
    if not text:
        return ""
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
