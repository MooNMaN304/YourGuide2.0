"""Кросс-дедупликация: ключ события и запись с склейкой.

Главные гарантии, которые здесь закрепляются:
1. Одно и то же событие из двух постов -> один Event + две связи event_sources.
2. Разные даты одного названия («Выходные в баре» каждую неделю) -> два Event.
3. Событие без даты не склеивается вслепую, а уходит на проверку.
"""

from datetime import datetime, timedelta

import pytest

from src.models import Event, EventSource, RawItem, Source, SourceKind, Venue
from src.pipeline.dedup import dedup_key, normalize_text, titles_similar
from src.pipeline.store_event import find_venue, store_event
from src.schemas.extraction import ExtractedEvent


def make_raw_item(db, screen_name: str = "v_megapolis") -> RawItem:
    source = Source(kind=SourceKind.VK, name=screen_name, external_id=screen_name)
    db.add(source)
    db.flush()
    item = RawItem(
        source_id=source.id,
        content_hash=f"hash-{screen_name}-{db.query(RawItem).count()}",
        raw_text="текст поста",
        raw_payload={"url": "https://vk.com/wall-1_1"},
        # SQLite не умеет server_default now() — задаём явно, как это делает
        # боевой код в store_collected()
        fetched_at=datetime(2026, 12, 1, 12, 0),
    )
    db.add(item)
    db.flush()
    return item


def make_event(
    title="Клубная ностальгия 2.0",
    when=datetime(2026, 12, 5, 20),
    conf=0.8,
    venue=None,
    address=None,
    ends_at=None,
    description=None,
    price=None,
):
    return ExtractedEvent(
        title=title,
        starts_at=when,
        ends_at=ends_at,
        confidence=conf,
        venue_name=venue,
        address=address,
        description=description,
        price_min=price,
    )


@pytest.fixture
def venue(db):
    v = Venue(name="КРК Мегаполис", city="Липецк", vk_screen_name="v_megapolis")
    db.add(v)
    db.flush()
    return v


class TestDedupKey:
    def test_same_event_different_case_and_emoji(self):
        a = dedup_key(title="Клубная ностальгия 2.0", starts_at=datetime(2026, 12, 5), venue_name="КРК Мегаполис")
        b = dedup_key(title="КЛУБНАЯ НОСТАЛЬГИЯ 2.0 ✨", starts_at=datetime(2026, 12, 5, 23), venue_name="крк мегаполис")
        assert a == b

    def test_series_with_different_dates_differ(self):
        a = dedup_key(title="Выходные в баре", starts_at=datetime(2026, 11, 27), venue_name="Синица")
        b = dedup_key(title="Выходные в баре", starts_at=datetime(2026, 11, 14), venue_name="Синица")
        assert a != b

    def test_missing_date_gives_empty_key(self):
        assert dedup_key(title="Вечеринка", starts_at=None, venue_name="Синица") == ""

    def test_normalize_strips_filler_words(self):
        assert normalize_text("Концерт 84 в Липецке!") == "84 в липецке"
        assert normalize_text("Афиша мероприятий «Под куполом»") == "мероприятий под куполом"

    def test_titles_similar_container(self):
        assert titles_similar("Клубная ностальгия", "Клубная ностальгия 2.0")
        assert not titles_similar("Вечер", "Вечер джаза")


class TestStoreEventDedup:
    def test_same_event_from_two_posts_creates_one_event(self, db, venue):
        item_a = make_raw_item(db)
        item_b = make_raw_item(db)

        first, created_a = store_event(
            db, raw_item=item_a, event=make_event(), source_screen_name="v_megapolis"
        )
        second, created_b = store_event(
            db, raw_item=item_b,
            event=make_event(title="КЛУБНАЯ НОСТАЛЬГИЯ 2.0"),
            source_screen_name="v_megapolis",
        )

        assert created_a is True
        assert created_b is False
        assert first.id == second.id
        assert db.query(Event).count() == 1
        assert db.query(EventSource).count() == 2

    def test_series_creates_separate_events(self, db, venue):
        item_a = make_raw_item(db)
        item_b = make_raw_item(db)

        store_event(db, raw_item=item_a, event=make_event(title="Выходные в баре", when=datetime(2026, 11, 27)), source_screen_name="v_megapolis")
        store_event(db, raw_item=item_b, event=make_event(title="Выходные в баре", when=datetime(2026, 11, 14)), source_screen_name="v_megapolis")

        assert db.query(Event).count() == 2

    def test_event_without_date_not_merged_and_needs_review(self, db, venue):
        item = make_raw_item(db)
        event, created = store_event(
            db, raw_item=item, event=make_event(when=None, conf=0.95), source_screen_name="v_megapolis"
        )
        assert created is True
        assert event.needs_review is True

    def test_higher_confidence_updates_existing(self, db, venue):
        item_a = make_raw_item(db)
        item_b = make_raw_item(db)

        store_event(db, raw_item=item_a, event=make_event(conf=0.5), source_screen_name="v_megapolis")
        merged, _ = store_event(db, raw_item=item_b, event=make_event(conf=0.95), source_screen_name="v_megapolis")

        assert merged.confidence == 0.95

    def test_venue_resolved_from_source_screen_name(self, db, venue):
        item = make_raw_item(db)
        event, _ = store_event(
            db, raw_item=item, event=make_event(venue=None), source_screen_name="v_megapolis"
        )
        assert event.venue_id == venue.id

    def test_venue_named_but_unknown_stays_empty(self, db, venue):
        """Место названо, но его нет в справочнике — не подменять чужим.

        Живой случай: пост БрейнСёрфа про вечер в кафе «Вобла». «Воблы» не
        было в справочнике, и событие получило адрес БрейнСёрфа — человек
        пошёл бы в другое место. Лучше без адреса, но с верным названием.
        """
        item = make_raw_item(db)
        event, _ = store_event(
            db, raw_item=item,
            event=make_event(venue="Кафе Вобла"),
            source_screen_name="v_megapolis",
        )
        assert event.venue_id is None
        assert event.venue_name_raw == "Кафе Вобла"
        assert event.venue_unlisted is True

    def test_venue_not_named_falls_back_to_source(self, db, venue):
        """Модель места не назвала вовсе — тогда заведение источника.

        Событие из поста Синицы всё равно происходит в Синице.
        """
        item = make_raw_item(db)
        event, _ = store_event(
            db, raw_item=item, event=make_event(venue=None),
            source_screen_name="v_megapolis",
        )
        assert event.venue_id == venue.id

    def test_source_venue_not_shown_as_event_place(self, db, venue):
        """Место источника — только для склейки дублей, не для показа.

        Живой случай: пост из паблика «Библиотека» про вечер в «Прачечной».
        Модель место не нашла, и событие получило адрес библиотеки —
        человек пошёл бы не туда.
        """
        item = make_raw_item(db)
        event, _ = store_event(
            db, raw_item=item,
            event=make_event(venue=None),
            source_screen_name="v_megapolis",
        )
        # Заведение подставлено для дедупа...
        assert event.venue_id == venue.id
        # ...но в поле «где» его нет: модель место не называла.
        assert event.venue_name_raw is None

    def test_address_from_post_stored_on_event(self, db, venue):
        """Адрес из поста хранится отдельно и точнее справочника."""
        item = make_raw_item(db)
        event, _ = store_event(
            db, raw_item=item, event=make_event(address="Заводская площадь, 9")
        )
        assert event.venue_address_raw == "Заводская площадь, 9"

    def test_alias_matches_same_venue(self, db):
        """Алиасы: «Концерт Холл Мегаполис» — это «КРК Мегаполис».

        Без них одно место из пяти пабликов превращалось в пять «новых»,
        и человек разбирал мусор в очереди.
        """
        megapolis = Venue(
            name="КРК Мегаполис",
            city="Липецк",
            aliases="Концерт Холл Мегаполис|Мегаполис|Концерт Холл",
        )
        db.add(megapolis)
        db.flush()

        assert find_venue(db, "Концерт Холл Мегаполис").id == megapolis.id
        assert find_venue(db, "Мегаполис").id == megapolis.id

    def test_unknown_venue_marked_unlisted(self, db, venue):
        """Место названо, но его нет в справочнике — флаг для экрана /venues."""
        item = make_raw_item(db)
        event, _ = store_event(
            db, raw_item=item, event=make_event(venue="Совсем новое место")
        )
        assert event.venue_unlisted is True
        assert event.venue_name_raw == "Совсем новое место"

    def test_known_venue_not_unlisted(self, db, venue):
        """Известное место новым не считается."""
        item = make_raw_item(db)
        event, _ = store_event(
            db, raw_item=item, event=make_event(venue="КРК Мегаполис")
        )
        assert event.venue_unlisted is False

    def test_two_halls_of_one_library_not_confused(self, db):
        """«Прачечная» и «Библиотека» — разные площадки одного учреждения.

        Живой случай: пост из паблика библиотеки про вечер в «Прачечной»
        (Заводская площадь, 9). Место события — Прачечная, а не библиотека
        на Октябрьской, 28.
        """
        prachechnaya = Venue(
            name="Прачечная", city="Липецк", address="Заводская площадь, 9, 3 этаж"
        )
        biblioteka = Venue(
            name="Библиотека (культурное пространство)",
            city="Липецк",
            address="ул. Октябрьская, 28",
        )
        db.add_all([prachechnaya, biblioteka])
        db.flush()

        assert find_venue(db, "Прачечная").id == prachechnaya.id
        assert find_venue(db, "в Прачечной").id == prachechnaya.id
        assert find_venue(db, "Библиотека").id == biblioteka.id



    def test_source_url_taken_from_raw_payload(self, db, venue):
        """Ссылка на пост сохраняется в событие — без неё пост не показать."""
        item = make_raw_item(db)
        event, _ = store_event(
            db, raw_item=item, event=make_event(), source_screen_name="v_megapolis"
        )
        assert event.source_url == "https://vk.com/wall-1_1"

    def test_similar_title_different_wording_merged(self, db, venue):
        """Уровень 2: то же событие, названное по-разному, не создаёт второй Event."""
        from datetime import timedelta

        item_a = make_raw_item(db)
        item_b = make_raw_item(db)
        # Дата берётся от сегодняшнего дня: фиксированная дата через месяц
        # окажется в прошлом, событие уйдёт в expired, и тест сломается
        # не от регрессии, а от календаря.
        when = datetime.now() + timedelta(days=30)

        store_event(
            db, raw_item=item_a,
            event=make_event(title="Киноклуб «Ностальгия»: «Земля дрожит»", when=when),
            source_screen_name="v_megapolis",
        )
        merged, created = store_event(
            db, raw_item=item_b,
            event=make_event(title="Кинопоказ «Земля дрожит»", when=when),
            source_screen_name="v_megapolis",
        )

        assert created is False
        assert db.query(Event).count() == 1
        assert db.query(EventSource).count() == 2

    def test_same_event_different_title_from_two_sources_merged(self, db, venue):
        """«Падал снег» и «Персональная выставка Бессонова» — одно событие.

        Живой случай: выставка пришла из VK и с новостного сайта. Названия
        не пересекаются, но место и день те же, и в описаниях один автор.
        """
        item_a = make_raw_item(db)
        item_b = make_raw_item(db)
        when = datetime.now() + timedelta(days=30)

        store_event(
            db, raw_item=item_a,
            event=make_event(
                title="Выставка Падал снег",
                when=when,
                venue="КРК Мегаполис",
                description="Дом музыки представит около 30 работ Павла Бессонова.",
            ),
            source_screen_name="v_megapolis",
        )
        _, created = store_event(
            db, raw_item=item_b,
            event=make_event(
                title="Персональная выставка Павла Бессонова",
                when=when,
                venue="КРК Мегаполис",
                description="Открытие выставки Павла Бессонова. Вход свободный.",
            ),
            source_screen_name="v_megapolis",
        )

        assert created is False
        assert db.query(Event).count() == 1

    def test_same_venue_same_day_different_topics_not_merged(self, db, venue):
        """Один зал, один вечер, разные события — не склеивать."""
        item_a = make_raw_item(db)
        item_b = make_raw_item(db)
        when = datetime.now() + timedelta(days=30)

        store_event(
            db, raw_item=item_a,
            event=make_event(
                title="Концерт органной музыки", when=when, venue="КРК Мегаполис",
                description="Бах и его современники в исполнении органиста.",
            ),
            source_screen_name="v_megapolis",
        )
        _, created = store_event(
            db, raw_item=item_b,
            event=make_event(
                title="Лекция о космосе", when=when, venue="КРК Мегаполис",
                description="Астроном расскажет о строении галактик.",
            ),
            source_screen_name="v_megapolis",
        )

        assert created is True
        assert db.query(Event).count() == 2

    def test_first_of_month_midnight_is_suspicious(self):
        """«Спектакли декабря» -> 1 декабря 00:00 — выдуманная дата."""
        from src.pipeline.dedup import starts_at_is_suspicious

        assert starts_at_is_suspicious(datetime(2026, 12, 1), None) is True
        # Реальное событие первого числа вечером — не подозрительно
        assert starts_at_is_suspicious(datetime(2026, 12, 1, 19), None) is False
        assert starts_at_is_suspicious(datetime(2026, 12, 10), None) is False

    def test_exhibition_marked_long(self, db, venue):
        """Выставка на месяц — длительное событие, концерт — нет."""
        item = make_raw_item(db)
        event, _ = store_event(
            db, raw_item=item,
            event=make_event(
                when=datetime(2026, 12, 10), ends_at=datetime(2027, 1, 19), conf=0.95
            ),
            source_screen_name="v_megapolis",
        )
        assert event.is_long is True

    def test_single_concert_not_long(self, db, venue):
        item = make_raw_item(db)
        event, _ = store_event(
            db, raw_item=item,
            event=make_event(when=datetime(2026, 12, 20, 19), conf=0.95),
            source_screen_name="v_megapolis",
        )
        assert event.is_long is False

    def test_zero_price_without_free_word_dropped(self, db, venue):
        """Ноль от модели без слова «бесплатно» — это «неизвестно».

        Живой случай: «ЦифрАтест» — бесплатный онлайн-тест, но в тексте про
        цену ни слова. «0 ₽» в афише читается как ошибка.
        """
        item = make_raw_item(db)
        item.raw_text = "Онлайн-тест по цифровым навыкам. За 20 минут проверьте себя."
        db.flush()
        event, _ = store_event(
            db, raw_item=item,
            event=make_event(venue="КРК Мегаполис", price=0),
            source_screen_name="v_megapolis",
        )
        assert event.price_min is None
        assert event.price_note == "уточняется"

    def test_zero_price_kept_when_text_says_free(self, db, venue):
        """Ноль сохраняется, если в тексте сказано про свободный вход."""
        item = make_raw_item(db)
        item.raw_text = "Выставка работ художников. Вход свободный для всех."
        db.flush()
        event, _ = store_event(
            db, raw_item=item,
            event=make_event(venue="КРК Мегаполис", price=0),
            source_screen_name="v_megapolis",
        )
        assert event.price_min is not None
        assert float(event.price_min) == 0.0

    def test_title_with_extra_category_word_merged(self, db, venue):
        """«Хоровод» и «Выставка Хоровод» — одно событие из разных пабликов.

        Живой случай: одна выставка пришла из пяти пабликов, в очереди
        висело четыре копии.
        """
        item_a = make_raw_item(db)
        item_b = make_raw_item(db)
        when = datetime.now() + timedelta(days=30)

        store_event(
            db, raw_item=item_a,
            event=make_event(title="Хоровод", when=when, venue="КРК Мегаполис"),
            source_screen_name="v_megapolis",
        )
        _, created = store_event(
            db, raw_item=item_b,
            event=make_event(title="Выставка Хоровод", when=when, venue="КРК Мегаполис"),
            source_screen_name="v_megapolis",
        )

        assert created is False
        assert db.query(Event).count() == 1

    def test_different_editions_not_merged(self, db, venue):
        """«За одним столом» и «За одним столом: Кузнецовы» — разные выпуски."""
        from datetime import timedelta

        item_a = make_raw_item(db)
        item_b = make_raw_item(db)
        when = datetime.now() + timedelta(days=30)

        store_event(db, raw_item=item_a, event=make_event(title="За одним столом", when=when),
                    source_screen_name="v_megapolis")
        _, created = store_event(
            db, raw_item=item_b,
            event=make_event(title="За одним столом: Кузнецовы, короли фарфора", when=when),
            source_screen_name="v_megapolis",
        )

        assert created is True
        assert db.query(Event).count() == 2

    def test_past_event_is_created_as_expired(self, db, venue):
        """Прошедший концерт не должен висеть в очереди на публикацию."""
        from src.models import EventStatus

        item = make_raw_item(db)
        event, _ = store_event(
            db, raw_item=item,
            event=make_event(when=datetime(2020, 1, 15, 20), conf=0.95),
            source_screen_name="v_megapolis",
        )
        assert event.status == EventStatus.EXPIRED

    def test_running_exhibition_is_draft(self, db, venue):
        """Выставка началась вчера, идёт до января — она не прошедшая.

        Живой случай: «Падал снег» с 10 декабря по 19 января. По starts_at
        событие «сгорало» на второй день, хотя идёт полтора месяца.
        """
        from src.models import EventStatus

        item = make_raw_item(db)
        event, _ = store_event(
            db, raw_item=item,
            event=make_event(
                when=datetime(2026, 12, 10),
                ends_at=datetime(2027, 1, 19),
                conf=0.95,
            ),
            source_screen_name="v_megapolis",
        )
        assert event.status == EventStatus.DRAFT
        assert event.ends_at == datetime(2027, 1, 19)

    def test_future_event_is_draft(self, db, venue):
        from src.models import EventStatus

        item = make_raw_item(db)
        event, _ = store_event(
            db, raw_item=item,
            event=make_event(when=datetime(2030, 6, 1, 20), conf=0.95),
            source_screen_name="v_megapolis",
        )
        assert event.status == EventStatus.DRAFT

    def test_date_equal_to_post_date_goes_to_review(self, db, venue):
        """Дата события = дата поста — вероятно подмена published_at, нужна проверка."""
        item = make_raw_item(db)
        item.published_at = datetime(2026, 12, 5, 10)
        db.flush()

        event, created = store_event(
            db, raw_item=item,
            event=make_event(when=datetime(2026, 12, 5, 20), conf=0.99),
            source_screen_name="v_megapolis",
        )

        assert created is True
        assert event.needs_review is True

    def test_normal_future_date_does_not_force_review(self, db, venue):
        item = make_raw_item(db)
        item.published_at = datetime(2026, 11, 20, 10)
        db.flush()

        event, _ = store_event(
            db, raw_item=item,
            event=make_event(when=datetime(2026, 12, 5, 20), conf=0.95),
            source_screen_name="v_megapolis",
        )

        assert event.needs_review is False
