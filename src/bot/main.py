"""Бот-редактор: очередь событий на утверждение.

Логика Этапа 2 из PROJECT.md: агент готовит, человек подтверждает
необратимое. Бот присылает по одному событию с кнопками, а не пачкой:
одно решение — действие, без разбора списка.

Почему не FSM с состояниями: очередь хранится в БД (статус Post), а не
в памяти. Перезапуск бота не теряет прогресс и не дублирует сообщения —
это важнее, чем удобство состояний.

Запуск:
    python -m src.bot.main
"""

import uuid
from datetime import datetime

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    CallbackQuery,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
from sqlalchemy import func, select, update
from sqlalchemy.orm import selectinload

from src.bot.catalog import (
    FEED_PAGE,
    _today,
    calendar_keyboard,
    calendar_text,
    categories,
    categories_keyboard,
    day_card,
    day_keyboard,
    day_text,
    days_with_events,
    event_card,
    event_keyboard,
    events_on_day,
    events_without_date,
    feed_events,
    feed_keyboard,
    feed_text,
    week_events,
    week_text,
    without_date_keyboard,
    without_date_text,
)
from src.bot.quality import quality_report
from src.config import settings
from src.db.base import Base
from src.db.session import engine, session_scope
from src.logger import get_logger, setup_logging
from src.models import Event, EventStatus, Post, PostStatus, Venue
from src.pipeline.dedup import normalize_text
from src.pipeline.store_event import find_venue
from src.publishing.render import render_event, render_queue_item
from src.publishing.tg import PublishError, publish_text

logger = get_logger(__name__)

dp = Dispatcher(storage=MemoryStorage())


class EditFlow(StatesGroup):
    """Состояние «жду текст правки».

    Только это и держим в FSM: сам текст правки пишется в БД (Post), поэтому
    перезапуск бота не теряет правку — событие просто останется в черновиках
    с отредактированным текстом.
    """

    waiting_text = State()
    waiting_instruction = State()

# Экземпляр бота на процесс. У aiogram 3 Dispatcher не хранит бота (нет
# атрибута dp.bot — присвоение создаёт мёртвый атрибут-тень, а хендлеры
# падают на нём). Проще держать ссылку явно.
_bot: Bot | None = None


def bot_for(chat_id: int | None = None) -> Bot:
    """Бот для исходящих сообщений.

    Берём зарегистрированный при старте. chat_id оставлен в сигнатуре, чтобы
    не переписывать вызовы, когда появится несколько бизнес-аккаунтов.
    """
    if _bot is None:
        raise RuntimeError("Бот не инициализирован: main() не вызывался")
    return _bot

# Сколько событий показывать в «пакете» и в сводке
QUEUE_PREVIEW = 10


# ── Клавиатуры ─────────────────────────────────────────────────
def decision_keyboard(event_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ Опубликовать", callback_data=f"pub:{event_id}"),
                InlineKeyboardButton(text="⏭ Скип", callback_data=f"skip:{event_id}"),
            ],
            # Ссылка на источник есть в самом тексте поста — прятать её за
            # кнопкой незачем: человеку нужно видеть, откуда афиша, сразу.
            [
                InlineKeyboardButton(text="👁 Как в канале", callback_data=f"prev:{event_id}"),
                InlineKeyboardButton(text="✏️ Правка", callback_data=f"edit:{event_id}"),
            ],
        ]
    )


def next_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="➡️ Следующее", callback_data="next")]]
    )


# ── Выборка из БД ──────────────────────────────────────────────
def pending_events(limit: int = QUEUE_PREVIEW) -> list[Event]:
    """События, ждущие решения: черновики с датой в будущем, ближайшие первыми.

    Сортировка с явным приоритетом: события с датой идут раньше, чем «дата
    уточняется». В SQLite ORDER BY starts_at ставит NULL первыми — в очереди
    бота сверху оказывались бы самые бесполезные записи.
    """
    from datetime import UTC, datetime

    now = datetime.now(UTC)
    with session_scope() as db:
        return list(
            db.scalars(
                select(Event)
                .options(selectinload(Event.venue), selectinload(Event.category))
                .where(
                    Event.status == EventStatus.DRAFT,
                    # Прошедшие и «без даты» в очередь не попадают: публиковать
                    # событие из прошлого нельзя, а без даты нечего показать.
                    Event.starts_at.is_not(None),
                    Event.starts_at >= now,
                )
                .order_by(Event.starts_at)
                .limit(limit)
            ).all()
        )


def count_pending() -> int:
    """Сколько событий реально ждёт решения (с датой в будущем)."""
    from datetime import UTC, datetime

    with session_scope() as db:
        return db.scalar(
            select(func.count())
            .select_from(Event)
            .where(
                Event.status == EventStatus.DRAFT,
                Event.starts_at.is_not(None),
                Event.starts_at >= datetime.now(UTC),
            )
        ) or 0


def daily_cost() -> float:
    """Сколько потрачено на ИИ за последние сутки — по полю cost_usd."""
    from datetime import UTC, datetime, timedelta

    from src.models import RawItem

    since = datetime.now(UTC) - timedelta(days=1)
    with session_scope() as db:
        total = db.scalar(
            select(func.coalesce(func.sum(RawItem.cost_usd), 0)).where(
                RawItem.fetched_at >= since
            )
        )
    return float(total or 0)


# ── Обработчики ────────────────────────────────────────────────
@dp.message(Command("help"))
async def cmd_help(message: Message) -> None:
    """Справка по командам."""
    await message.answer(
        "YourGuide 2.0 — Афиша Липецка.\n\n"
        "Для тех, кто читает:\n"
        "/home — календарь событий\n"
        "/day — события сегодня\n"
        "/list — лента ближайших\n\n"
        "Для тебя как редактора:\n"
        "/queue — события на утверждение\n"
        "/stats — что в базе и сколько потрачено\n"
        "/venues — новые места, которых нет в справочнике"
    )


@dp.message(Command("stats"))
async def cmd_stats(message: Message) -> None:
    with session_scope() as db:
        counts = dict(
            db.execute(select(Event.status, func.count()).group_by(Event.status)).all()
        )
    parts = [f"В базе: {sum(counts.values())} событий"]
    for status in (EventStatus.DRAFT, EventStatus.APPROVED, EventStatus.PUBLISHED,
                   EventStatus.EXPIRED):
        if counts.get(status):
            parts.append(f"  {status.value}: {counts[status]}")
    parts.append(f"\nПотрачено на ИИ за сутки: ${daily_cost():.4f}")
    await message.answer("\n".join(parts))


@dp.message(Command("queue"))
async def cmd_queue(message: Message) -> None:
    await send_next(message.chat.id)


# ── Афиша: календарь, день, лента ─────────────────────────────
@dp.message(Command("start"))
@dp.message(Command("home"))
async def cmd_home(message: Message) -> None:
    """Главный экран: календарь месяца с отметками дней."""
    today = _today()
    await message.answer(
        calendar_text(today.year, today.month, days_with_events(today.year, today.month)),
        reply_markup=calendar_keyboard(
            today.year, today.month, marked=days_with_events(today.year, today.month)
        ),
    )


@dp.callback_query(F.data == "home")
async def on_home(callback: CallbackQuery) -> None:
    await callback.answer()
    today = _today()
    marked = days_with_events(today.year, today.month)
    await callback.message.edit_text(
        calendar_text(today.year, today.month, marked),
        reply_markup=calendar_keyboard(today.year, today.month, marked=marked),
    )


@dp.callback_query(F.data.startswith("cal:"))
async def on_calendar(callback: CallbackQuery) -> None:
    """Переключение месяца и возврат к календарю с экрана дня."""
    await callback.answer()
    _, year_s, month_s, action = callback.data.split(":")
    year, month = int(year_s), int(month_s)
    if action in ("prev", "next"):
        step = -1 if action == "prev" else 1
        month += step
        if month < 1:
            year, month = year - 1, 12
        elif month > 12:
            year, month = year + 1, 1
    marked = days_with_events(year, month)
    await callback.message.edit_text(
        calendar_text(year, month, marked),
        reply_markup=calendar_keyboard(year, month, marked=marked),
    )


@dp.callback_query(F.data == "week")
async def on_week(callback: CallbackQuery) -> None:
    """Неделя вперёд — кнопка с главного."""
    await callback.answer()
    await callback.message.edit_text(
        week_text(week_events()),
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="На главную", callback_data="home")]]
        ),
        disable_web_page_preview=True,
    )


@dp.callback_query(F.data == "nodate")
async def on_without_date(callback: CallbackQuery) -> None:
    """События без даты: дату не из чего взять, решает человек."""
    await callback.answer()
    events = events_without_date()
    await callback.message.edit_text(
        without_date_text(events),
        reply_markup=without_date_keyboard(events),
        disable_web_page_preview=True,
    )


@dp.callback_query(F.data == "today")
async def on_today(callback: CallbackQuery) -> None:
    """Сегодняшние события — самая частая кнопка на главном."""
    await callback.answer()
    today = _today()
    events = events_on_day(today)
    await callback.message.edit_text(
        day_text(today, events),
        reply_markup=day_keyboard(today, events),
        disable_web_page_preview=True,
    )


@dp.callback_query(F.data.startswith("day:"))
async def on_day(callback: CallbackQuery) -> None:
    """Экран дня: события по времени, стрелки на соседние дни."""
    await callback.answer()
    raw = callback.data.split(":", 1)[1]
    try:
        day = datetime.strptime(raw, "%Y-%m-%d").date()
    except ValueError:
        await callback.answer("Дата не распознана", show_alert=True)
        return
    events = events_on_day(day)
    await callback.message.edit_text(
        day_text(day, events),
        reply_markup=day_keyboard(day, events),
        disable_web_page_preview=True,
    )


@dp.callback_query(F.data == "cats")
async def on_categories(callback: CallbackQuery) -> None:
    await callback.answer()
    await callback.message.edit_text(
        "Категории\n\nВыбери раздел.",
        reply_markup=categories_keyboard(),
    )


@dp.callback_query(F.data.startswith("cat:"))
async def on_category(callback: CallbackQuery) -> None:
    """Лента одной категории."""
    await callback.answer()
    slug = callback.data.split(":", 1)[1]
    events = feed_events(slug=slug, offset=0)
    title = next((c.name for c in categories() if c.slug == slug), slug)
    await callback.message.edit_text(
        feed_text(title, events),
        reply_markup=feed_keyboard(
            slug=slug, offset=0, has_more=len(events) == FEED_PAGE, events=events
        ),
        disable_web_page_preview=True,
    )


@dp.callback_query(F.data.startswith("feed:"))
async def on_feed(callback: CallbackQuery) -> None:
    """Лента всех событий с подгрузкой по 10."""
    await callback.answer()
    offset = int(callback.data.split(":", 1)[1])
    events = feed_events(offset=offset)
    await callback.message.edit_text(
        feed_text("Ближайшие события", events, offset),
        reply_markup=feed_keyboard(
            slug=None, offset=offset, has_more=len(events) == FEED_PAGE, events=events
        ),
        disable_web_page_preview=True,
    )


@dp.callback_query(F.data.startswith("cfeed:"))
async def on_category_feed(callback: CallbackQuery) -> None:
    """Подгрузка следующей страницы внутри категории."""
    await callback.answer()
    _, slug, offset_s = callback.data.split(":")
    offset = int(offset_s)
    events = feed_events(slug=slug, offset=offset)
    title = next((c.name for c in categories() if c.slug == slug), slug)
    await callback.message.edit_text(
        feed_text(title, events, offset),
        reply_markup=feed_keyboard(
            slug=slug, offset=offset, has_more=len(events) == FEED_PAGE, events=events
        ),
        disable_web_page_preview=True,
    )


@dp.callback_query(F.data.startswith("ev:"))
async def on_event_card(callback: CallbackQuery) -> None:
    """Карточка события: полный текст, цена, источник, назад."""
    await callback.answer()
    raw_id = callback.data.split(":", 1)[1]
    try:
        event_id = uuid.UUID(raw_id)
    except ValueError:
        await callback.answer("Событие не найдено", show_alert=True)
        return

    with session_scope() as db:
        event = db.scalar(
            select(Event)
            .options(selectinload(Event.venue), selectinload(Event.category))
            .where(Event.id == event_id)
        )
        if event is None:
            await callback.answer("Событие не найдено", show_alert=True)
            return
        # Копируем в память: после закрытия сессии ленивая подгрузка упадёт
        text = event_card(event)
        markup = event_keyboard(event, back_to="home")
        day = event.starts_at.date() if event.starts_at else None

    if day is not None:
        markup = event_keyboard(event, back_to=f"day:{day:%Y-%m-%d}")

    await callback.message.edit_text(
        text, reply_markup=markup, disable_web_page_preview=True
    )


@dp.callback_query(F.data == "noop")
async def on_noop(callback: CallbackQuery) -> None:
    """Пустые ячейки календаря: отвечаем, чтобы часики не крутились."""
    await callback.answer()


@dp.message(Command("day"))
async def cmd_day(message: Message) -> None:
    """События на сегодня — для тех, кто не любит жать кнопки."""
    today = _today()
    await message.answer(
        day_text(today, events_on_day(today)),
        reply_markup=day_keyboard(today),
        disable_web_page_preview=True,
    )


@dp.message(Command("audit"))
async def cmd_audit(message: Message) -> None:
    """Сколько событий готово к публикации, а сколько с проблемами."""
    await message.answer(quality_report())


@dp.message(Command("week"))
async def cmd_week(message: Message) -> None:
    """Что будет на неделю вперёд."""
    await message.answer(
        week_text(week_events()),
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="На главную", callback_data="home")]]
        ),
        disable_web_page_preview=True,
    )


@dp.message(Command("list"))
async def cmd_list(message: Message) -> None:
    """Лента ближайших событий."""
    events = feed_events(offset=0)
    await message.answer(
        _feed_text("Ближайшие события", events),
        reply_markup=feed_keyboard(slug=None, offset=0, has_more=len(events) == FEED_PAGE),
        disable_web_page_preview=True,
    )


# ── Новые места: предложить добавить в справочник ──────────────
def unlisted_venues(limit: int = 15) -> list[tuple[str, int]]:
    """Названия мест от модели, которых нет в справочнике: (название, сколько).

    Нужно, чтобы «Концерт Холл Мегаполис» не появлялся как новое место каждый
    раз: человек один раз добавляет, а дальше его ловят алиасы.
    """
    with session_scope() as db:
        rows = db.execute(
            select(Event.venue_name_raw, func.count())
            .where(Event.venue_unlisted.is_(True), Event.venue_name_raw.is_not(None))
            .group_by(Event.venue_name_raw)
            .order_by(func.count().desc())
            .limit(limit)
        ).all()
    return [(name, count) for name, count in rows if name]


def venue_keyboard(names: list[str]) -> InlineKeyboardMarkup:
    """Кнопки «добавить» на каждое новое место. callback_data ограничен 64 байт."""
    rows = []
    for index, name in enumerate(names):
        label = name if len(name) <= 40 else name[:37] + "…"
        rows.append(
            [InlineKeyboardButton(text=f"➕ {label}", callback_data=f"vnew:{index}")]
        )
    rows.append([InlineKeyboardButton(text="🔄 Обновить", callback_data="vlist")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def send_venue_list(chat_id: int, *, edit_message_id: int | None = None) -> None:
    items = unlisted_venues()
    if not items:
        text = "Новых мест нет — все заведения из афиш уже в справочнике."
        keyboard = None
    else:
        lines = ["Новые места, которых нет в справочнике:\n"]
        for name, count in items:
            lines.append(f"• {name} — {count} соб.")
        lines.append("\nНажми «➕», чтобы добавить заведение в справочник.")
        text = "\n".join(lines)
        keyboard = venue_keyboard([name for name, _ in items])

    bot_instance = bot_for(chat_id)
    if edit_message_id:
        await bot_instance.edit_message_text(
            text, chat_id=chat_id, message_id=edit_message_id, reply_markup=keyboard
        )
    else:
        await bot_instance.send_message(chat_id, text, reply_markup=keyboard)


@dp.message(Command("venues"))
async def cmd_venues(message: Message) -> None:
    await send_venue_list(message.chat.id)


@dp.callback_query(F.data == "vlist")
async def on_venue_list(callback: CallbackQuery) -> None:
    await callback.answer()
    await send_venue_list(
        callback.message.chat.id, edit_message_id=callback.message.message_id
    )


@dp.callback_query(F.data.startswith("vnew:"))
async def on_venue_add(callback: CallbackQuery) -> None:
    """Добавить место в справочник и привязать к нему события."""
    try:
        index = int(callback.data.split(":", 1)[1])
        items = unlisted_venues()
        if index >= len(items):
            await callback.answer("Список устарел, нажми «Обновить»", show_alert=True)
            return
        name, count = items[index]

        with session_scope() as db:
            existing = find_venue(db, name)
            if existing is None:
                venue = Venue(name=name[:200], city="Липецк")
                db.add(venue)
                db.flush()
                linked = 0
                for event in db.scalars(
                    select(Event).where(
                        Event.venue_name_raw == name, Event.venue_id.is_(None)
                    )
                ).all():
                    event.venue_id = venue.id
                    linked += 1
                db.execute(
                    update(Event)
                    .where(Event.venue_name_raw == name)
                    .values(venue_unlisted=False)
                )
            else:
                linked = 0
                db.execute(
                    update(Event)
                    .where(Event.venue_name_raw == name)
                    .values(venue_unlisted=False, venue_id=existing.id)
                )

        await callback.answer(f"Добавлено: {name} (событий привязано: {linked})")
        await send_venue_list(
            callback.message.chat.id, edit_message_id=callback.message.message_id
        )
    except Exception as exc:  # noqa: BLE001 — без answer кнопка «висит»
        logger.exception("Не удалось добавить заведение")
        await callback.answer(f"Ошибка: {exc}"[:200], show_alert=True)


@dp.callback_query(F.data == "next")
async def on_next(callback: CallbackQuery) -> None:
    await callback.answer()
    await send_next(callback.message.chat.id, edit_message_id=callback.message.message_id)


async def send_next(chat_id: int, *, edit_message_id: int | None = None) -> None:
    """Показать ближайшее событие, ждущее решения."""
    events = pending_events(limit=QUEUE_PREVIEW)
    if not events:
        text = "Очередь пуста. Все события обработаны."
        if edit_message_id:
            await bot_for(chat_id).edit_message_text(
                text, chat_id=chat_id, message_id=edit_message_id
            )
        else:
            await bot_for(chat_id).send_message(chat_id, text)
        return

    event = events[0]
    total = count_pending()
    text = render_queue_item(event, 1, total)
    keyboard = decision_keyboard(str(event.id))

    if edit_message_id:
        await bot_for(chat_id).edit_message_text(
            text, chat_id=chat_id, message_id=edit_message_id, reply_markup=keyboard
        )
    else:
        await bot_for(chat_id).send_message(chat_id, text, reply_markup=keyboard)


@dp.callback_query(F.data.startswith("src:"))
async def on_source(callback: CallbackQuery) -> None:
    event_id = _parse_event_id(callback.data)
    if event_id is None:
        await callback.answer("Кнопка устарела — откройте /queue заново", show_alert=True)
        return
    with session_scope() as db:
        event = db.get(Event, event_id)
        url = event.source_url if event else None
    await callback.answer()
    await callback.message.answer(url or "Ссылка на источник не сохранена")


@dp.callback_query(F.data.startswith("skip:"))
async def on_skip(callback: CallbackQuery) -> None:
    event_id = _parse_event_id(callback.data)
    if event_id is None:
        await callback.answer("Кнопка устарела — откройте /queue заново", show_alert=True)
        return
    with session_scope() as db:
        event = db.get(Event, event_id)
        if event:
            event.status = EventStatus.REJECTED
    await callback.answer("Пропущено")
    await send_next(callback.message.chat.id, edit_message_id=callback.message.message_id)


def _parse_event_id(data: str | None) -> uuid.UUID | None:
    """Достать UUID из 'pub:<uuid>'. None, если данные битые.

    Telegram крутит «часики» на кнопке, пока хендлер не вызовет callback.answer.
    Если сюда придёт мусор, падение внутри хендлера оставит кнопку висеть —
    поэтому мусор отсекаем здесь и отвечаем явно.

    Возвращаем объект uuid.UUID, а не строку: UUIDType в запросе требует
    .hex у значения, и строка падает с "'str' object has no attribute 'hex'".
    """
    if not data or ":" not in data:
        return None
    value = data.split(":", 1)[1]
    try:
        return uuid.UUID(value)
    except (ValueError, TypeError):
        return None


@dp.callback_query(F.data.startswith("prev:"))
async def on_preview(callback: CallbackQuery) -> None:
    """Показать пост ровно так, как он уйдёт в канал — с картинкой.

    В карточке очереди картинки не видно и текст подрезан лимитом
    Telegram. Здесь отправляем то же самое, что получит подписчик:
    фото с подписью, обрезанной до 1024 знаков, как в публикации.
    """
    event_id = _parse_event_id(callback.data)
    if event_id is None:
        await callback.answer("Кнопка устарела — откройте /queue заново", show_alert=True)
        return
    await callback.answer()

    from src.publishing.media import local_path
    from src.publishing.tg import CAPTION_LIMIT, _shorten_caption

    with session_scope() as db:
        event = db.get(Event, event_id)
        if event is None:
            await callback.message.answer("Событие не найдено")
            return
        text = render_event(event)
        image_url = event.image_url
        title = event.title

    caption = _shorten_caption(text)
    note = ""
    if len(text) > CAPTION_LIMIT:
        note = (
            f"\n\n<i>Подпись обрезана до {CAPTION_LIMIT} символов — "
            f"в посте {len(text)}, при публикации с фото останется "
            f"{len(caption)}.</i>"
        )

    local = local_path(image_url) if image_url else None
    try:
        if local is not None:
            await bot_for(callback.message.chat.id).send_photo(
                callback.message.chat.id, FSInputFile(str(local)), caption=caption
            )
        elif image_url:
            await bot_for(callback.message.chat.id).send_photo(
                callback.message.chat.id, image_url, caption=caption
            )
        else:
            await bot_for(callback.message.chat.id).send_message(
                callback.message.chat.id, caption
            )
    except TelegramBadRequest as exc:
        # У ВК хотлинки умирают: показываем хотя бы текст
        logger.warning("Предпросмотр %r без картинки: %s", title[:40], exc)
        await bot_for(callback.message.chat.id).send_message(
            callback.message.chat.id,
            f"{caption}\n\n<i>Картинка недоступна — в канале её не будет.</i>",
        )

    if note:
        await callback.message.answer(note, parse_mode=ParseMode.HTML)


@dp.callback_query(F.data.startswith("pub:"))
async def on_publish(callback: CallbackQuery) -> None:
    event_id = _parse_event_id(callback.data)
    if event_id is None:
        await callback.answer(
            "Кнопка устарела — откройте /queue заново", show_alert=True
        )
        return

    if not settings.PUBLISH_CHANNEL_ID:
        await callback.answer(
            "PUBLISH_CHANNEL_ID не задан в .env — некуда публиковать", show_alert=True
        )
        return

    with session_scope() as db:
        event = db.scalar(
            select(Event).options(selectinload(Event.venue)).where(Event.id == event_id)
        )
        if event is None:
            await callback.answer("Событие не найдено", show_alert=True)
            return
        # Уже опубликованное повторно не уходит: двойная кнопка «Опубликовать»
        # или старое сообщение в чате давали два одинаковых поста в канале.
        if event.status == EventStatus.PUBLISHED:
            await callback.answer(
                "Это событие уже опубликовано в канале", show_alert=True
            )
            return
        text = render_event(event)
        image = event.image_url
        title = event.title

    try:
        message_id = publish_text(text, image_url=image)
    except PublishError as exc:
        await callback.answer(f"Ошибка публикации: {exc}", show_alert=True)
        logger.error("Публикация %s не удалась: %s", event_id, exc)
        return

    with session_scope() as db:
        event = db.get(Event, event_id)
        event.status = EventStatus.PUBLISHED
        from datetime import UTC, datetime

        event.published_at = datetime.now(UTC)
        db.add(
            Post(
                event_id=event.id,
                text=text,
                image_url=image,
                status=PostStatus.PUBLISHED,
                created_by="human",
                external_post_id=str(message_id),
                published_at=event.published_at,
            )
        )

    await callback.answer("Опубликовано")
    logger.info("Событие %r опубликовано (msg %s)", title, message_id)
    await send_next(callback.message.chat.id, edit_message_id=callback.message.message_id)


@dp.callback_query(F.data.startswith("edit:"))
async def on_edit(callback: CallbackQuery, state: FSMContext) -> None:
    """Выбор способа правки: своими руками или инструкцией модели."""
    event_id = _parse_event_id(callback.data)
    if event_id is None:
        await callback.answer("Кнопка устарела — откройте /queue заново", show_alert=True)
        return
    await callback.answer()

    await callback.message.answer(
        "Как правим текст?",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="✍️ Напишу сам", callback_data=f"edm:{event_id}"
                    )
                ],
                [
                    InlineKeyboardButton(
                        text="🤖 Попросить ИИ", callback_data=f"edi:{event_id}"
                    )
                ],
            ]
        ),
    )


@dp.callback_query(F.data.startswith("edm:"))
async def on_edit_manual(callback: CallbackQuery, state: FSMContext) -> None:
    """Режим «напишу сам»: ответ считается готовым текстом поста."""
    event_id = _parse_event_id(callback.data)
    if event_id is None:
        await callback.answer("Кнопка устарела — откройте /queue заново", show_alert=True)
        return

    with session_scope() as db:
        event = db.scalar(
            select(Event).options(selectinload(Event.venue)).where(Event.id == event_id)
        )
        if event is None:
            await callback.answer("Событие не найдено", show_alert=True)
            return
        current = render_event(event)

    await state.set_state(EditFlow.waiting_text)
    await state.update_data(event_id=str(event_id))
    await callback.answer()

    await callback.message.answer(
        "✍️ Пришлите готовый текст поста — он заменит автоматический.\n"
        "Отмена: /cancel\n\n"
        f"Сейчас текст такой:\n\n{current}"
    )


@dp.callback_query(F.data.startswith("edi:"))
async def on_edit_ai(callback: CallbackQuery, state: FSMContext) -> None:
    """Режим «попросить ИИ»: ответ считается инструкцией модели."""
    event_id = _parse_event_id(callback.data)
    if event_id is None:
        await callback.answer("Кнопка устарела — откройте /queue заново", show_alert=True)
        return

    await state.set_state(EditFlow.waiting_instruction)
    await state.update_data(event_id=str(event_id))
    await callback.answer()

    await callback.message.answer(
        "🤖 Напишите, что изменить — модель перепишет пост.\n\n"
        "Примеры:\n"
        "• назови просто «Выходные в баре», убери эмодзи\n"
        "• сократи до 3 строк, оставь расписание\n"
        "• добавь «вход свободный», если он есть в тексте\n\n"
        "Отмена: /cancel"
    )


@dp.message(EditFlow.waiting_text, Command("cancel"))
async def on_edit_cancel(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("Правка отменена")
    await send_next(message.chat.id)


@dp.message(EditFlow.waiting_text)
async def on_edit_text(message: Message, state: FSMContext) -> None:
    """Получили новый текст: сохраняем в событие и показываем результат."""
    data = await state.get_data()
    raw_event_id = data.get("event_id")
    await state.clear()

    try:
        event_id = uuid.UUID(str(raw_event_id))
    except (ValueError, TypeError):
        await message.answer("Не понял, какое событие править — откройте /queue заново")
        return

    text = (message.text or "").strip()
    if len(text) < 10:
        await message.answer("Слишком коротко — пришлите текст постом (10+ символов)")
        return

    with session_scope() as db:
        event = db.scalar(
            select(Event).options(selectinload(Event.venue)).where(Event.id == event_id)
        )
        if event is None:
            await message.answer("Событие не найдено")
            return
        # Если человек прислал ровно то, что бот показал, — он ничего не
        # изменил. Молча записать тот же текст значит создать видимость
        # правки: в канал уйдёт старый пост, а человек будет уверен, что
        # исправил. Лучше сказать прямо и показать выход.
        current = event.post_text_override or render_event(event)
        if normalize_text(text) == normalize_text(current):
            await message.answer(
                "Текст не изменился — сохранять нечего.\n\n"
                "Если хочешь поправить формулировки, нажми ✏️ и выбери "
                "«🤖 Попросить ИИ»: напиши, что поменять, своими словами.",
                reply_markup=InlineKeyboardMarkup(
                    inline_keyboard=[
                        [
                            InlineKeyboardButton(
                                text="✏️ Поправить снова", callback_data=f"edit:{event_id}"
                            )
                        ]
                    ]
                ),
            )
            return
        # Правка заменяет весь текст поста, а не только описание:
        # в канал уйдёт ровно то, что человек написал.
        event.post_text_override = text
        event.needs_review = False
        title = event.title

    logger.info("Текст события %r отредактирован вручную (%d симв.)", title, len(text))

    await message.answer(
        f"✅ Текст сохранён. В канал уйдёт именно он:\n\n{text}",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="✅ Опубликовать", callback_data=f"pub:{event_id}"
                    ),
                    InlineKeyboardButton(text="⏭ Скип", callback_data=f"skip:{event_id}"),
                ]
            ]
        ),
    )


@dp.message(EditFlow.waiting_instruction, Command("cancel"))
async def on_edit_ai_cancel(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("Правка отменена")
    await send_next(message.chat.id)


@dp.message(EditFlow.waiting_instruction)
async def on_edit_instruction(message: Message, state: FSMContext) -> None:
    """Инструкция получена: переписываем пост моделью и показываем результат."""
    data = await state.get_data()
    raw_event_id = data.get("event_id")
    await state.clear()

    try:
        event_id = uuid.UUID(str(raw_event_id))
    except (ValueError, TypeError):
        await message.answer("Не понял, какое событие править — откройте /queue заново")
        return

    instruction = (message.text or "").strip()
    if len(instruction) < 5:
        await message.answer("Опишите, что изменить (минимум пара слов)")
        return

    with session_scope() as db:
        event = db.scalar(
            select(Event).options(selectinload(Event.venue)).where(Event.id == event_id)
        )
        if event is None:
            await message.answer("Событие не найдено")
            return
        current = render_event(event)

    await message.answer("🤖 Переписываю…")

    from src.llm.client import LLMClient, LLMError
    from src.llm.post_edit import POST_EDIT_SYSTEM

    try:
        text, cost = LLMClient().complete_text(
            system=POST_EDIT_SYSTEM,
            user=f"Текст поста:\n\n{current}\n\nПросьба редактора:\n{instruction}",
        )
    except LLMError as exc:
        # Модель недоступна (нет ключа, VPN, лимит) — человек не должен
        # остаться без выхода: предлагаем написать вручную
        logger.error("Правка моделью не удалась: %s", exc)
        await message.answer(
            f"⚠️ Модель недоступна: {exc}\n\n"
            "Можно поправить вручную — нажмите ✏️ ещё раз и выберите «Напишу сам»."
        )
        return

    with session_scope() as db:
        event = db.get(Event, event_id)
        if event is not None:
            event.post_text_override = text
            event.needs_review = False

    logger.info("Пост правлен моделью по инструкции: %r ($%.5f)", instruction[:60], float(cost))

    await message.answer(
        f"Готово (${float(cost):.5f}). В канал уйдёт этот текст:\n\n{text}",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="✅ Опубликовать", callback_data=f"pub:{event_id}"
                    ),
                    InlineKeyboardButton(text="🔄 Переписать", callback_data=f"edi:{event_id}"),
                ],
                [InlineKeyboardButton(text="⏭ Скип", callback_data=f"skip:{event_id}")],
            ]
        ),
    )


@dp.message()
async def fallback(message: Message) -> None:
    await message.answer("Не понял. /queue — очередь, /stats — статистика.")


@dp.channel_post()
async def on_channel_post(message: Message) -> None:
    """Служебный хендлер: узнаём chat_id канала по первому посту.

    Нужен один раз при настройке: приватный канал не имеет @username, и
    numeric id иначе не узнать. Печатаем в лог, чтобы можно было прописать
    PUBLISH_CHANNEL_ID.
    """
    logger.info(
        "CHANNEL_ID: %s | %r", message.chat.id, message.chat.title
    )


async def main() -> None:
    setup_logging()
    Base.metadata.create_all(engine)

    if not settings.BOT_TOKEN:
        logger.error("BOT_TOKEN не задан в .env")
        return
    if not settings.ADMIN_CHAT_ID:
        logger.error("ADMIN_CHAT_ID не задан в .env")
        return

    # HTML по умолчанию: карточки событий размечены <b> и <i>, а без
    # parse_mode Telegram показывает теги как текст.
    bot = Bot(
        token=settings.BOT_TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    global _bot
    _bot = bot
    me = await bot.get_me()
    logger.info("Бот @%s запущен, админ %s", me.username, settings.ADMIN_CHAT_ID)

    try:
        await bot.send_message(
            settings.ADMIN_CHAT_ID, "Бот-редактор запущен. /queue — очередь событий."
        )
    except Exception as exc:  # noqa: BLE001 — бот может стартовать без доступа к чату
        logger.warning("Не смог написать админу при старте: %s", exc)

    await dp.start_polling(bot)


if __name__ == "__main__":
    import asyncio

    asyncio.run(main())
