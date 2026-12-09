"""Экраны афиши: календарь и выборка событий по дню.

Главная гарантия, которую здесь закрепляем: однодневное событие видно
только в свой день. Иначе концерт 9 декабря висит в ленте 10-го и 11-го,
и каждый день выглядит одинаково.
"""

from datetime import date, datetime, timedelta

import pytest

from src import bot
from src.bot.catalog import events_on_day
from src.models import Event, EventStatus, Venue


@pytest.fixture(autouse=True)
def use_test_db(monkeypatch, db):
    """Экраны афиши открывают сессию сами — подменяем её на тестовую."""

    class _Ctx:
        def __enter__(self):
            return db

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(bot.catalog, "session_scope", lambda: _Ctx())


def make_event(db, *, day: date, hours: int = 19, ends: date | None = None) -> Event:
    start = datetime(day.year, day.month, day.day, hours if hours else 0, 0)
    event = Event(
        title=f"Событие {day} {hours}",
        starts_at=start,
        ends_at=datetime(ends.year, ends.month, ends.day, 23, 59) if ends else None,
        city="Липецк",
        status=EventStatus.DRAFT,
        confidence=0.9,
    )
    db.add(event)
    db.flush()
    return event


class TestEventsOnDay:
    def test_single_day_event_only_on_its_day(self, db):
        day = date.now() if False else date(2026, 12, 9)
        make_event(db, day=day, hours=19)

        assert len(events_on_day(day)) == 1
        assert events_on_day(day + timedelta(days=1)) == []
        assert events_on_day(day - timedelta(days=1)) == []

    def test_long_event_visible_every_day(self, db):
        start = date(2026, 12, 10)
        make_event(db, day=start, hours=0, ends=date(2026, 12, 20))

        assert len(events_on_day(start)) == 1
        assert len(events_on_day(date(2026, 12, 15))) == 1
        assert len(events_on_day(date(2026, 12, 20))) == 1
        # До начала и после конца — не показываем
        assert events_on_day(date(2026, 12, 9)) == []
        assert events_on_day(date(2026, 12, 21)) == []

    def test_event_without_date_not_shown(self, db):
        event = Event(
            title="Без даты",
            starts_at=None,
            city="Липецк",
            status=EventStatus.DRAFT,
            confidence=0.5,
        )
        db.add(event)
        db.flush()

        assert events_on_day(date(2026, 12, 9)) == []

    def test_rejected_not_shown(self, db):
        event = make_event(db, day=date(2026, 12, 9))
        event.status = EventStatus.REJECTED
        db.flush()

        assert events_on_day(date(2026, 12, 9)) == []

    def test_venue_loaded_for_card(self, db):
        venue = Venue(name="Синица", city="Липецк", address="ул. Фрунзе, 8")
        db.add(venue)
        db.flush()
        event = make_event(db, day=date(2026, 12, 9))
        event.venue_id = venue.id
        db.flush()

        found = events_on_day(date(2026, 12, 9))
        assert found[0].venue is not None
        assert found[0].venue.name == "Синица"
