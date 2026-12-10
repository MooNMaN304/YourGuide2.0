"""Рендер поста: автогенерация и приоритет ручной правки.

Критично: если человек отредактировал текст в боте, в канал должен уйти
именно его текст. Иначе он утвердил одно, а читатели увидели другое.
"""

from datetime import datetime

from src.models import Event
from src.publishing.render import format_price, format_when, render_event


def make_event(**kwargs) -> Event:
    defaults = {
        "title": "Концерт 84",
        "starts_at": datetime(2026, 12, 3, 20, 0),
        "city": "Липецк",
        "confidence": 0.95,
        "description": "Концерт в рамках тура.",
    }
    defaults.update(kwargs)
    return Event(**defaults)


class TestRenderEvent:
    def test_generated_text_has_when_and_title(self):
        text = render_event(make_event())
        assert "Концерт 84" in text
        assert "3 декабря" in text
        assert "20:00" in text

    def test_override_wins_over_generated(self):
        text = render_event(
            make_event(post_text_override="Мой текст поста\n\nСвоя верстка")
        )
        assert text == "Мой текст поста\n\nСвоя верстка"
        assert "Концерт 84" not in text

    def test_empty_override_falls_back_to_generated(self):
        text = render_event(make_event(post_text_override=None))
        assert "Концерт 84" in text

    def test_whitespace_override_falls_back(self):
        text = render_event(make_event(post_text_override="   "))
        assert "Концерт 84" in text

    def test_description_included(self):
        text = render_event(make_event(description="Подробности внутри."))
        assert "Подробности внутри." in text


class TestFormatWhen:
    def test_with_time(self):
        assert format_when(datetime(2026, 12, 3, 20, 0)) == "3 декабря, четверг, 20:00"

    def test_midnight_means_no_time(self):
        """Полночь почти всегда «время не указано», а не ровно 00:00."""
        assert format_when(datetime(2026, 12, 3, 0, 0)) == "3 декабря, четверг"

    def test_none(self):
        assert format_when(None) == "дата уточняется"

    def test_long_event_shows_range(self):
        """Выставка 10 декабря — 19 января не выглядит однодневной."""
        when = format_when(
            datetime(2026, 12, 10, 0, 0),
            datetime(2027, 1, 19, 0, 0),
        )
        # Многодневное — только диапазон, без времени и дня недели
        assert when == "10 декабря – 19 января 2027"

    def test_long_description_cut_at_sentence(self):
        """Простыня обрезается по концу предложения, а не посреди слова."""
        from src.publishing.render import clean_description

        text = ("Первое предложение про выставку. " * 3) + ("Ещё одно. " * 40)
        cleaned = clean_description(text)
        assert len(cleaned) <= 610
        assert "Первое предложение" in cleaned
        assert cleaned.endswith(("…", "."))

    def test_description_strips_links_and_tags(self):
        """Ссылки, хэштеги и упоминания в описании — мусор для афиши."""
        from src.publishing.render import clean_description

        raw = "Выставка про город. Подробнее: https://example.ru/a #выставка @gallery"
        cleaned = clean_description(raw)
        assert "https" not in cleaned
        assert "#" not in cleaned
        assert "@" not in cleaned
        assert "Выставка про город" in cleaned

    def test_vague_note_yields_to_amount(self):
        """«уточняется» + 600 ₽ — сумма конкретнее, заметка лишняя."""
        event = make_event(price_min=600, price_note="уточняется")
        text = render_event(event)
        assert "600" in text
        assert "уточняется" not in text

    def test_zero_price_is_not_a_price(self):
        """price_min=0 — заглушка модели, а не «бесплатно»."""
        event = make_event(price_min=0, price_note="уточняется")
        text = render_event(event)
        assert "от 0" not in text
        assert "0 ₽" not in text
        assert "уточняется" in text

    def test_zero_range_gives_note_only(self):
        event = make_event(price_min=0, price_max=7000, price_note="цены разные")
        text = render_event(event)
        assert "0–7000" not in text
        assert "цены разные" in text

    def test_note_does_not_swallow_amount(self):
        """«на входе» + 700 ₽ -> сумма показывается, а не теряется.

        Живой случай: модель пишет price_note='на входе' и price_min=700,
        и в карточке стояло «Цена: на входе» без числа.
        """
        event = make_event(price_min=700, price_note="на входе")
        assert "700" in render_event(event)

    def test_amount_without_note(self):
        assert "700 ₽" in render_event(make_event(price_min=700))

    def test_free_entry_note_stays(self):
        event = make_event(price_note="вход свободный")
        assert "вход свободный" in render_event(event)

    def test_note_with_number_kept_as_is(self):
        """«500 ₽ с человека» — заметка уже содержит сумму."""
        event = make_event(price_note="500 ₽ с человека")
        assert "500 ₽ с человека" in render_event(event)
        assert "от 700" not in render_event(make_event(price_min=700, price_note="500 ₽ с человека"))

    def test_category_shown_under_title(self):
        """По названию «Земля Эльзы» не понять формат — нужна категория."""
        from src.models import Category

        event = make_event(category=Category(name="Театр", slug="theatre"))
        text = render_event(event)
        assert "<i>Театр</i>" in text

    def test_no_category_no_empty_markup(self):
        assert "<i>" not in render_event(make_event(category=None))

    def test_only_tags_telegram_supports(self):
        """Telegram не знает <small> — пост падал с «can't parse entities»."""
        from src.models import Category

        text = render_event(make_event(category=Category(name="Театр", slug="theatre")))
        for tag in ("small", "span", "div", "p", "h1", "br"):
            assert f"<{tag}" not in text

    def test_venue_address_beats_poster_address(self):
        """Адрес заведения из справочника важнее адреса с картинки.

        Живой случай: vision прочитал с афиши «Октябрьская, 18» вместо
        «Осипенко, 18» — а справочник знает верный адрес.
        """
        from src.models import Venue

        venue = Venue(name="Дом музыки", city="Липецк", address="ул. П. Осипенко, 18")
        event = make_event(
            venue=venue,
            venue_address_raw="г. Липецк, ул. Октябрьская, 18",
        )
        text = render_event(event)
        assert "Осипенко" in text
        assert "Октябрьская" not in text

    def test_poster_address_used_when_venue_unknown(self):
        """Заведения нет в справочнике — показываем адрес из поста."""
        event = make_event(venue=None, venue_address_raw="Заводская площадь, 9")
        assert "Заводская площадь, 9" in render_event(event)

    def test_multi_day_no_start_time(self):
        """Три дня — без времени начала: «10–12 декабря», а не «10 декабря, 19:00».

        У многодневного события время одно на все дни не имеет смысла,
        а расписание по часам идёт в описании.
        """
        when = format_when(
            datetime(2026, 12, 10, 19, 0),
            datetime(2026, 12, 12, 23, 59),
        )
        assert when == "10–12 декабря"

    def test_same_day_end_ignored(self):
        """Концерт с концом в тот же день не пишет «3 декабря — 3 декабря»."""
        when = format_when(
            datetime(2026, 12, 3, 20, 0),
            datetime(2026, 12, 3, 22, 0),
        )
        assert when == "3 декабря, четверг, 20:00"

    def test_render_event_includes_end_date(self):
        """В самом посте диапазон дат тоже виден."""
        event = make_event(ends_at=datetime(2027, 1, 19))
        text = render_event(event)
        assert "19 января" in text


class TestFormatPrice:
    def test_note_wins(self):
        assert format_price(make_event(price_note="вход свободный")) == "вход свободный"

    def test_range(self):
        assert format_price(make_event(price_min=1200, price_max=2500)) == "1200–2500 ₽"

    def test_single(self):
        assert format_price(make_event(price_min=1500, price_max=1500)) == "1500 ₽"

    def test_from(self):
        assert format_price(make_event(price_min=1200)) == "от 1200 ₽"

    def test_none_when_unknown(self):
        assert format_price(make_event()) is None
