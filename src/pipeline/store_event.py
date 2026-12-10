"""Запись события в БД с кросс-дедупликацией (уровень 1).

Правило: если в базе уже есть событие с тем же нормализованным ключом
(title | день | место), новое событие не создаём — добавляем связь
event_sources к существующему и повышаем его confidence, если новый
источник увереннее.

Если ключ неполный (нет даты) — склеивать вслепую нельзя: событие создаётся
и уходит на ручную проверку. Решение о таких парах принимает человек в боте,
а не код.

Почему не модель: дедуп — повторяемое решение, его нельзя ставить на
недетерминированный компонент. Модель появится только на конфликтных парах
(уровень 3), когда правила реально не справятся.
"""

import re
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from src.logger import get_logger
from src.models import Event, EventSource, EventStatus, RawItem, Venue
from src.pipeline.dedup import (
    dedup_key,
    normalize_text,
    resolve_venue_name,
    starts_at_is_suspicious,
    title_similarity,
)
from src.pipeline.links import extract_ticket_url
from src.pipeline.poster import best_poster_heuristic
from src.schemas.extraction import ExtractedEvent

logger = get_logger(__name__)

# Насколько в прошлом начавшееся событие ещё имеет смысл показывать.
# Афиша — про будущее: пост с прошедшим концертом не публикуется, но
# и терять сырьё нельзя (raw_item остаётся, событие можно пересмотреть).
PAST_EVENT_GRACE_HOURS = 6

# Предлоги и обёртки, которые модель добавляет к названию места:
# «в Прачечной», «у Буксира», «кафе «Вобла»», «клуб Underground»
_VENUE_STOPWORDS = frozenset(
    {
        "в", "во", "на", "у", "при", "около", "возле",
        "кафе", "бар", "клуб", "ресторан", "паб", "кофейня",
        "пространство", "площадка", "зал", "театр", "парк",
        "г", "город", "липецк", "липецке",
    }
)

# Окончания, которые отрезаем, чтобы «Прачечной» и «Прачечная» совпали.
# От длинных к коротким: иначе «-ая» съест часть «-чная».
_VENUE_ENDINGS = (
    "ыми", "ими", "ого", "его", "ому", "ему",
    "ой", "ей", "ом", "ем", "ую", "юю", "ых", "их",
    "ая", "яя", "ые", "ие", "ый", "ий", "а", "я", "ы", "и", "у", "ю", "е", "о",
)


def venue_by_source(db: Session) -> dict[str, str]:
    """Карта vk_screen_name -> название заведения из справочника Venue."""
    rows = db.scalars(select(Venue).where(Venue.vk_screen_name.is_not(None))).all()
    return {v.vk_screen_name: v.name for v in rows if v.vk_screen_name}


def find_venue(db: Session, name: str | None, city: str = "Липецк") -> Venue | None:
    """Найти заведение по имени точно или по вхождению (без создания)."""
    if not name:
        return None
    venue = db.scalar(select(Venue).where(Venue.name == name, Venue.city == city))
    if venue:
        return venue

    # Модель пишет так, как в тексте: «в Прачечной», «у Буксира», «кафе Вобла».
    # Убираем предлоги и приводим к начальной форме — иначе «Прачечной»
    # не совпадёт с «Прачечная», хотя это одно заведение.
    stem = _name_stem(name)
    for candidate in db.scalars(select(Venue).where(Venue.city == city)).all():
        cand_cf = candidate.name.casefold()
        # Другие написания: «Концерт Холл Мегаполис», «Мегаполис» -> КРК Мегаполис
        for alias in venue_aliases(candidate):
            alias_stem = _name_stem(alias)
            if alias_stem and alias_stem == stem:
                return candidate
        # «Концерт Холл Мегаполис» должно найти «КРК Мегаполис» — только если
        # имя заведения целиком есть в строке, не наоборот.
        if cand_cf in name.casefold():
            return candidate
        # «Прачечной» / «Прачечную» / «Прачечная» — одна и та же основа
        if stem and _name_stem(candidate.name) == stem:
            return candidate
        # «Прачечная» внутри «кафе Прачечная, Заводская площадь»
        if cand_cf and cand_cf in stem:
            return candidate
        # «Библиотека» -> «Библиотека (культурное пространство)»:
        # уточнение в скобках не меняет заведение. Сравниваем основное имя.
        main = _name_stem(cand_cf.split("(")[0])
        if main and main in stem:
            return candidate
    return None


def venue_aliases(venue: Venue) -> list[str]:
    """Другие написания места, хранящиеся через «|»."""
    if not venue.aliases:
        return []
    return [part.strip() for part in venue.aliases.split("|") if part.strip()]


def _name_stem(name: str | None) -> str:
    """Основа имени для сравнения в разных падежах.

    Не полноценная морфология, а грубая обрезка окончаний: для названий
    заведений («Прачечная/Прачечной/Прачечную») этого хватает, а для
    коротких имён («12») отключена, чтобы не склеить лишнее.
    """
    if not name:
        return ""
    text = name.casefold()
    # Предлоги и слова-обёртки: «в Прачечной», «кафе «Вобла»», «у Буксира»
    # Кавычки, запятые и апострофы — в пробел: «Больше Чем Бар» и
    # "Больше Чем Бар" должны дать одну основу.
    text = re.sub(r"[«»\"\'(),.]", " ", text)
    words = [w for w in text.split() if w not in _VENUE_STOPWORDS]
    if not words:
        return ""
    # Окончание срезаем только у ПОСЛЕДНЕГО слова: иначе «Больше Чем Бар»
    # теряло «Чем» (-ем), а «КРК Мегаполис» — ничего лишнего.
    head, last = words[:-1], words[-1]
    for ending in _VENUE_ENDINGS:
        if len(last) - len(ending) >= 4 and last.endswith(ending):
            last = last[: -len(ending)]
            break
    return " ".join(head + [last])


#: Сколько дней событие считается «длительным».
LONG_EVENT_DAYS = 3


def _is_long_event(starts_at, ends_at) -> bool:
    """Идёт ли событие несколько дней подряд.

    Порог в 3 дня: двухиодневный фестиваль ещё воспринимается как событие
    выходных, а выставка на месяц — уже «что идёт сейчас», и в ленте
    сегодняшнего вечера ей не место.
    """
    if starts_at is None or ends_at is None:
        return False
    try:
        return (ends_at - starts_at).days >= LONG_EVENT_DAYS - 1
    except TypeError:
        return False


def _free_word(text: str | None) -> bool:
    """Сказано ли в тексте, что вход бесплатный."""
    if not text:
        return False
    low = text.casefold()
    return any(
        w in low
        for w in ("бесплатн", "вход свободн", "свободный вход", "free entry")
    )


def _clean_price(value, raw_text: str | None):
    """Цена из ответа модели; ноль без подтверждения — это «неизвестно»."""
    if value is None:
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return None
    if numeric == 0 and not _free_word(raw_text):
        return None
    return Decimal(str(value))


def _clean_price_note(note, price_min, price_max, raw_text: str | None) -> str | None:
    """Привести пояснение к цене в вид, годный для афиши.

    Если числа нет, а пояснение говорит о чём-то другом («донат имениннику»),
    оставляем его: это единственное, что известно про деньги. Но когда цены
    не известны вовсе, честнее «уточняется», чем пустота.
    """
    if price_min is not None or price_max is not None:
        return note[:255] if note else None
    if note and note.strip():
        return note[:255]
    return "уточняется"


def _is_past(starts_at, now=None, ends_at=None) -> bool:
    """Событие уже прошло (с допуском на «сегодня вечером»).

    Для длительных событий смотрим на конец, а не на начало: выставка
    с 10 декабря по 19 января не «прошла» 11 декабря — она идёт. Без этого
    `maintain_events` переводил её в EXPIRED на второй день, и человеку
    в афише было нечего открыть.
    """
    if starts_at is None:
        return False
    if ends_at is not None and ends_at > starts_at:
        starts_at = ends_at
    from datetime import UTC, datetime, timedelta

    now = now or datetime.now(UTC)
    # starts_at из БД/модели может быть naive — трактуем как локальное время
    if starts_at.tzinfo is None:
        starts_at = starts_at.replace(tzinfo=now.tzinfo)
    return starts_at < now - timedelta(hours=PAST_EVENT_GRACE_HOURS)


def ensure_categories(db: Session) -> dict[str, "Category"]:
    """Создать справочник категорий, если его ещё нет. Возвращает slug -> Category."""
    from src.models import Category
    from src.pipeline.categories import CATEGORIES

    existing = {c.slug: c for c in db.scalars(select(Category)).all()}
    for slug, (name, _order) in CATEGORIES.items():
        if slug not in existing:
            category = Category(slug=slug, name=name)
            db.add(category)
            existing[slug] = category
    db.flush()
    return existing


def _category_id(db: Session, slug: str):
    """id категории по slug, с созданием справочника при первом обращении.

    Без кэша в памяти: категории привязаны к сессии, и кэш на процесс тащит
    объекты из закрытой сессии — это ломается и в тестах, и в планировщике,
    где сессии создаются на каждый цикл. Один SELECT на событие дешевле баги.
    """
    from src.models import Category

    category = db.scalar(select(Category).where(Category.slug == slug))
    if category is None:
        # Справочник ещё не создан: создаём целиком при первом событии
        from src.pipeline.categories import CATEGORIES

        if db.scalar(select(Category).limit(1)) is None:
            for s, (name, _order) in CATEGORIES.items():
                db.add(Category(slug=s, name=name))
            db.flush()
        category = db.scalar(select(Category).where(Category.slug == slug))
    return getattr(category, "id", None)


def store_event(
    db: Session,
    *,
    raw_item: RawItem,
    event: ExtractedEvent,
    source_screen_name: str | None = None,
    source_url: str | None = None,
    city: str = "Липецк",
    review_threshold: float = 0.7,
) -> tuple[Event, bool]:
    """Создать событие или найти дубль. Возвращает (событие, создано_ли_новое)."""
    # Место для ключа дедупа: если модель не нашла, берём заведение источника.
    # Это нужно только для склейки дублей — отображаемое место считается отдельно.
    venue_name = resolve_venue_name(
        event.venue_name,
        venue_by_source=venue_by_source(db),
        source_screen_name=source_screen_name,
    )
    # Место для показа: ТОЛЬКО то, что сказано в тексте афиши.
    # Поставить сюда заведение источника нельзя — в посте библиотеки может
    # быть афиша «Прачечной» на другом адресе, и человек получит чужое место.
    displayed_venue = event.venue_name
    key = dedup_key(title=event.title, starts_at=event.starts_at, venue_name=venue_name)

    if key:
        existing = _find_by_key(db, key, city=city)
        if existing:
            _link(db, existing, raw_item)
            if event.confidence > existing.confidence:
                existing.confidence = event.confidence
                existing.needs_review = event.confidence < review_threshold
            logger.info("Дубль: %r склеен с событием %s", event.title, existing.id)
            return existing, False

    # Уровень 2: то же событие с другим названием (агрегатор и первоисточник
    # пишут по-разному). Ищем ДО создания, иначе наберём дублей.
    venue_for_match = find_venue(db, venue_name, city=city)
    similar = _find_similar(
        db,
        title=event.title,
        description=event.description,
        starts_at=event.starts_at,
        venue_id=venue_for_match.id if venue_for_match else None,
        city=city,
    )
    if similar is not None:
        _link(db, similar, raw_item)
        if event.confidence > similar.confidence:
            similar.confidence = event.confidence
        # Ссылка на источник: если новый пост действительно описывает это
        # событие, вести должно туда. Живой случай: мастер-классу приклеились
        # 4 поста паблика Буксир, source_url достался от поста про выставку —
        # кнопка «источник» открывала выставку вместо мастер-класса.
        new_url = (raw_item.raw_payload or {}).get("url")
        if new_url and _mentions(similar.title, raw_item.raw_text):
            similar.source_url = new_url
            ticket = extract_ticket_url(raw_item.raw_text)
            if ticket:
                similar.ticket_url = ticket
        # Новый пост может рассказать больше, чем тот, из которого событие
        # создано: у «Автографа вечности» в описании были итоги розыгрыша,
        # а настоящий анонс («Любовь поэта») приклеился и его данные
        # потерялись. Название и описание берём у более подробного.
        if len(event.description or "") > len(similar.description or ""):
            logger.info(
                "Уточняем %r по новому посту: было %r",
                event.title,
                similar.title,
            )
            similar.title = event.title[:500]
            similar.description = event.description
            if event.starts_at is not None:
                similar.starts_at = event.starts_at
            if event.ends_at is not None:
                similar.ends_at = event.ends_at
            if event.price_min is not None:
                similar.price_min = event.price_min
                similar.price_max = event.price_max
                similar.price_note = event.price_note
        logger.info(
            "Похожее событие: %r склеено с %r (уровень 2)", event.title, similar.title
        )
        return similar, False

    # Заведение ищем по тому месту, что сказано в тексте. Подстановка
    # «по источнику» остаётся только запасным вариантом: лучше показать
    # событие без адреса, чем с адресом чужого заведения.
    venue = find_venue(db, displayed_venue, city=city)
    if venue is None and not displayed_venue:
        # Подстановка по источнику — только когда модель места НЕ назвала
        # вообще. Живой случай: пост БрейнСёрфа про вечер в кафе «Вобла»;
        # «Воблы» не было в справочнике, и событие получило адрес
        # БрейнСёрфа — человек пошёл бы в другое место. Названное место
        # важнее удобства: лучше показать «Вобла» без адреса, чем чужой адрес.
        venue = find_venue(
            db,
            resolve_venue_name(
                None,
                venue_by_source=venue_by_source(db),
                source_screen_name=source_screen_name,
            ),
            city=city,
        )
    # Категория: свободный текст модели -> фиксированный slug.
    # Справочник создаём лениво при первом событии.
    from src.pipeline.categories import categorize_by_title, normalize_category

    slug = normalize_category(event.category)
    # Модель часто сдаётся и пишет «другое»: «Почта Деда Мороза» для неё
    # просто текст. По названию видно, что это детская программа.
    if slug == "other":
        slug = categorize_by_title(event.title)
    category_id = _category_id(db, slug)

    # Дата события = дата поста почти наверняка означает подмену published_at.
    # Не отбрасываем событие, но показываем человеку.
    suspicious_date = starts_at_is_suspicious(event.starts_at, raw_item.published_at)
    if suspicious_date:
        logger.warning(
            "Подозрительная дата %r: совпала с датой поста %s — на проверку",
            event.title,
            raw_item.published_at.date() if raw_item.published_at else None,
        )
    created = Event(
        title=event.title[:500],
        description=event.description,
        starts_at=event.starts_at,
        ends_at=event.ends_at,
        city=city,
        venue_id=venue.id if venue else None,
        # Категория: свободный текст модели -> фиксированный slug из справочника.
        # Без этого экран «категории» показать нечем, а свободный текст даёт
        # сотни почти одинаковых пунктов меню.
        category_id=category_id,
        # Исходное название от модели — даже если в справочнике не нашлось
        # Только то, что назвала модель. Подстановка источника сюда не идёт:
        # это имя для показа человеку, а не технический ключ дедупа.
        venue_name_raw=displayed_venue[:300] if displayed_venue else None,
        # Место названо, но в справочнике такого нет — предложим человеку
        # добавить. Считаем по «показываемому» месту: подстановка источника
        # не делает место новым.
        venue_unlisted=bool(displayed_venue) and venue is None,
        is_long=_is_long_event(event.starts_at, event.ends_at),
        venue_address_raw=(event.address or "")[:300] or None,
        # Ноль модели бывает двух смыслов: «вход бесплатный» и «цену не нашла».
        # Отличить можно только по тексту поста: если там нет слова про
        # бесплатный вход, ноль — это пустота, а не цена. В афише «0 ₽»
        # выглядит как ошибка, «уточняется» — честно.
        price_min=_clean_price(event.price_min, raw_item.raw_text),
        price_max=Decimal(str(event.price_max)) if event.price_max is not None else None,
        price_note=_clean_price_note(
            event.price_note,
            _clean_price(event.price_min, raw_item.raw_text),
            event.price_max,
            raw_item.raw_text,
        ),
        # Ссылка на первоисточник — туда, откуда мы взяли пост, а НЕ туда,
        # куда ведёт ссылка изнутри поста. Живой случай: событие собрано из
        # паблика ВК, а модель положила в source_url ссылку на сайт
        # правительства области — человек открывал не то, откуда афиша.
        # Поэтому наша ссылка на пост идёт первой, модель — только запасной.
        source_url=(raw_item.raw_payload.get("url") if raw_item.raw_payload else None)
        or source_url
        or event.source_url,
        # Ссылка на билеты/регистрацию: «билеты здесь: vk.cc/...». Из поста,
        # не от модели — модель придумывает адреса, а билетная ссылка должна
        # вести туда, где действительно продают.
        ticket_url=extract_ticket_url(raw_item.raw_text),
        image_url=best_poster_heuristic(
            (raw_item.raw_payload or {}).get("images") or []
        ),
        confidence=event.confidence,
        # Нет даты — событие нельзя проверить по календарю, покажем человеку.
        # Подозрительная дата — тоже: вероятно, это дата публикации.
        needs_review=(
            event.confidence < review_threshold
            or event.starts_at is None
            or suspicious_date
        ),
        # Прошедшее событие в афишу не пойдёт: сразу expired, а не draft.
        # Сырьё при этом сохраняется — raw_item и связь остаются.
        status=(
            EventStatus.EXPIRED
            if _is_past(event.starts_at, ends_at=event.ends_at)
            else EventStatus.DRAFT
        ),
    )
    db.add(created)
    db.flush()
    _link(db, created, raw_item)
    return created, True


def _mentions(title: str, text: str) -> bool:
    """Название события действительно встречается в тексте поста.

    Нужно, чтобы ссылка «источник» не открывала чужой пост: мастер-классу
    приклеился пост про выставку, и кнопка вела на выставку.
    """
    if not title or not text:
        return False
    from src.pipeline.dedup import normalize_text

    haystack = normalize_text(text)
    # От названия берём значимые слова: «Мастер-класс „Подпольная типография“»
    # -> «мастер класс подпольная типография»
    words = [w for w in normalize_text(title).split() if len(w) > 4]
    if not words:
        return False
    hits = sum(1 for word in words if word in haystack)
    return hits * 2 >= len(words)


def _link(db: Session, event: Event, raw_item: RawItem) -> None:
    """Создать связь event_sources, если её ещё нет."""
    exists = db.scalar(
        select(EventSource).where(
            EventSource.event_id == event.id,
            EventSource.raw_item_id == raw_item.id,
        )
    )
    if not exists:
        db.add(EventSource(event_id=event.id, raw_item_id=raw_item.id))
        db.flush()


def _find_by_key(db: Session, key: str, *, city: str) -> Event | None:
    """Найти событие с тем же ключом.

    Перебираем только события того же дня — их единицы на город, поэтому
    сравнение в Python дешевле, чем хранить отдельную нормализованную колонку
    (на старте это преждевременная оптимизация).
    """
    _title_part, day_part, _venue_part = key.split("|", 2)

    candidates = db.scalars(
        select(Event).where(
            Event.starts_at.is_not(None),
            Event.city == city,
        )
    ).all()

    for candidate in candidates:
        if candidate.starts_at is None:
            continue
        if candidate.starts_at.date().isoformat() != day_part:
            continue
        candidate_venue = candidate.venue.name if candidate.venue else None
        if dedup_key(
            title=candidate.title,
            starts_at=candidate.starts_at,
            venue_name=candidate_venue,
        ) == key:
            return candidate
    return None


# Порог похожести названий для уровня 2. Проверен на 97 событиях Липецка:
# 0.65 ловит все настоящие дубли («Киноклуб Ностальгия» / «Кинопоказ Земля
# дрожит») и не трогает разные выпуски одного формата («За одним столом»
# и «За одним столом: Кузнецовы»). Ниже — начинаются ложные склейки.
SIMILARITY_THRESHOLD = 0.65


def _find_similar(
    db: Session,
    *,
    title: str,
    starts_at,
    venue_id,
    city: str,
    description: str | None = None,
    tolerance_days: int = 1,
) -> Event | None:
    """Найти событие с похожим названием в пределах пары дней.

    Закрывает случай, который уровень 1 не видит: одно мероприятие приходит
    из разных постов с разными названиями. Дорого в поиске — только события
    вокруг даты, поэтому сначала отбираем по дате в SQL.
    """
    if starts_at is None:
        return None

    from datetime import timedelta

    day = starts_at.date()
    low = day - timedelta(days=tolerance_days)
    high = day + timedelta(days=tolerance_days)

    candidates = db.scalars(
        select(Event).where(
            Event.starts_at.is_not(None),
            Event.starts_at >= datetime_from_date(low),
            Event.starts_at <= datetime_from_date(high, end_of_day=True),
            Event.city == city,
            Event.status.in_(["draft", "approved"]),
        )
    ).all()

    best: Event | None = None
    best_score = 0.0
    for candidate in candidates:
        # Разные заведения — разные события. Исключение: место не распозналось
        # у одного из них, тогда название решает.
        same_venue = (
            venue_id is not None
            and candidate.venue_id is not None
            and candidate.venue_id == venue_id
        )
        if (
            venue_id is not None
            and candidate.venue_id is not None
            and not same_venue
        ):
            continue
        score = title_similarity(title, candidate.title)
        if score > best_score and score >= SIMILARITY_THRESHOLD:
            best, best_score = candidate, score
            continue
        # Одно событие из разных источников зовут по-разному: «Выставка Падал
        # снег» и «Персональная выставка Павла Бессонова» — похожесть 0, но
        # это одно и то же. Признак — то же заведение в тот же день плюс
        # общие значимые слова названий (автор, имя выставки).
        # Общее слово в названии — слишком слабый признак: «За одним столом»
        # и «За одним столом: Кузнецовы» делят половину слов, но это разные
        # выпуски. Название решает только через title_similarity выше.
        # Названия совсем разные («Падал снег» / «Выставка Бессонова»), но
        # то же место и тот же день — сверяем описания: одно событие из
        # двух источников всегда говорит об одном и том же (автор, программа).
        if same_venue and _texts_share_topic(description, candidate.description):
            best, best_score = candidate, max(score, 0.98)
            continue
        # «Хоровод» целиком входит в «Выставка Хоровод» — это не уточнение
        # выпуска, а то же событие. Отличать от «За одним столом» vs
        # «За одним столом: Кузнецовы»: там название ДОПОЛНЕНО новым
        # значимым словом в конце, а здесь дописано только слово-категория.
        if same_venue and _is_same_title_extended(title, candidate.title):
            best, best_score = candidate, max(score, 0.97)

    return best


# Слова, которые встречаются в половине афиш: по ним нельзя опознать событие.
_TOPIC_STOPWORDS = frozenset(
    {
        "выставка", "выставки", "концерт", "концерты", "вечер", "вечера",
        "спектакль", "премьера", "встреча", "программа", "мероприятие",
        "фестиваль", "показ", "мастер", "класс", "игра", "игры",
        "персональная", "персональный", "новый", "новогодний", "новогодняя",
        "концертный", "музыкальный", "музыка", "живой", "живое",
        "в", "на", "по", "и", "с", "для", "от", "к", "the",
    }
)


def _texts_share_topic(a: str | None, b: str | None) -> bool:
    """Совпадает ли тема описаний: имя автора, название программы.

    «Выставка Падал снег» и «Персональная выставка Павла Бессонова» —
    в названиях общего нет, но оба описания говорят о работах Павла
    Бессонова. Два разных события одного вечера в одном зале с одним
    автором — редкость, а дубль из двух источников — обычное дело.
    """
    if not a or not b:
        return False
    ta = {
        w for w in normalize_text(a).split()
        if len(w) >= 5 and w not in _TOPIC_STOPWORDS
    }
    tb = {
        w for w in normalize_text(b).split()
        if len(w) >= 5 and w not in _TOPIC_STOPWORDS
    }
    if not ta or not tb:
        return False
    common = 0
    for wa in ta:
        for wb in tb:
            if wa[:6] == wb[:6]:
                common += 1
                break
    # Одного совпадения мало (может быть «концерт»), двух — достаточно:
    # имя автора + название цикла почти всегда идут вместе.
    return common >= 2


def _is_same_title_extended(a: str, b: str) -> bool:
    """Одно название — другое плюс слово-категория: «Хоровод» / «Выставка Хоровод».

    Отличать от разных выпусков: «За одним столом» и «За одним столом:
    Кузнецовы» — там добавлено СОДЕРЖАТЕЛЬНОЕ слово (гость, тема), и это
    другое событие. Здесь дописано только слово-категория из _TOPIC_STOPWORDS
    («выставка», «концерт», «вечер»): оно не меняет, о чём событие.
    """
    na = normalize_text(a)
    nb = normalize_text(b)
    short, long_ = (na, nb) if len(na) <= len(nb) else (nb, na)
    if len(short) < 4 or short not in long_:
        return False
    # Всё, что дописано к короткому названию, должно быть словами-категориями
    extra = long_.replace(short, " ", 1)
    words = [w for w in extra.split() if w]
    if not words:
        return True
    return all(w in _TOPIC_STOPWORDS or len(w) <= 3 for w in words)


def _titles_share_topic(a: str, b: str) -> bool:
    """Есть ли в названиях общее значимое слово (имя автора, топоним).

    «Выставка Падал снег» и «Персональная выставка Павла Бессонова» делят
    только слово «выставка» — его отбрасываем. А имя автора или название
    экспозиции остаётся и говорит, что перед нами одно событие.
    """
    ta = {
        w for w in normalize_text(a).split()
        if len(w) >= 4 and w not in _TOPIC_STOPWORDS
    }
    tb = {
        w for w in normalize_text(b).split()
        if len(w) >= 4 and w not in _TOPIC_STOPWORDS
    }
    if not ta or not tb:
        return False
    # Совпадение основой: «Бессонова» и «Бессонов» — одно слово.
    for wa in ta:
        for wb in tb:
            if wa.startswith(wb[:6]) or wb.startswith(wa[:6]):
                return True
    return False


def datetime_from_date(day, *, end_of_day: bool = False):
    """Начало или конец дня как naive datetime для сравнения в SQL.

    starts_at в SQLite хранится naive — сравнивать с tz-aware нельзя.
    """
    from datetime import datetime, time

    return datetime.combine(day, time(23, 59, 59) if end_of_day else time(0, 0, 0))
