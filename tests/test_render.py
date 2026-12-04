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
