"""Категории: приведение свободного текста модели к фиксированному списку."""

from datetime import datetime

import pytest

from src.models import RawItem, Source, SourceKind, Venue
from src.pipeline.categories import CATEGORIES, normalize_category
from src.pipeline.store_event import store_event
from src.schemas.extraction import ExtractedEvent


def make_item(db) -> RawItem:
    source = Source(kind=SourceKind.VK, name="v_megapolis", external_id="v_megapolis")
    db.add(source)
    db.flush()
    item = RawItem(
        source_id=source.id,
        content_hash=f"h-{db.query(RawItem).count()}",
        raw_text="текст",
        raw_payload={"url": "https://vk.com/wall-1_1"},
        fetched_at=datetime(2026, 12, 1, 12, 0),
    )
    db.add(item)
    db.flush()
    return item


def make_venue(db) -> Venue:
    v = Venue(name="КРК Мегаполис", city="Липецк", vk_screen_name="v_megapolis")
    db.add(v)
    db.flush()
    return v


class TestNormalizeCategory:
    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("концерт", "concert"),
            ("Концерт", "concert"),
            ("живая музыка", "concert"),
            ("тематический вечер", "party"),
            ("тематический вечер с диджеем", "party"),
            ("образовательное мероприятие", "edu"),
            ("мастер-класс по лепке", "edu"),
            ("квиз", "quiz"),
            ("викторина по Гарри Поттеру", "quiz"),
            ("детский спектакль", "kids"),
            ("Детский мастер-класс", "kids"),
            ("утренник", "kids"),
            ("кинопоказ", "cinema"),
            ("выставка художников", "exhibition"),
            ("фестиваль новогодних сказок", "festival"),
            ("стендап", "standup"),
            ("экскурсия", "excursion"),
            ("соревнование", "sport"),
            ("спектакль", "theatre"),
        ],
    )
    def test_known_categories(self, raw, expected):
        assert normalize_category(raw) == expected

    def test_unknown_falls_to_other(self):
        assert normalize_category("нечто невообразимое") == "other"

    def test_none_and_empty(self):
        assert normalize_category(None) == "other"
        assert normalize_category("") == "other"

    def test_child_wins_over_concert(self):
        """«детский концерт» — для детей, а не общий концерт."""
        assert normalize_category("детский концерт") == "kids"

    def test_yo_normalized(self):
        """ё и е должны считаться одной буквой: «лёкция» — не опечатка для нас."""
        assert normalize_category("лёкция") == "edu"
        assert normalize_category("ЛЕКЦИЯ") == "edu"


class TestEverySlugInCatalog:
    def test_all_known_slugs_exist(self):
        assert "other" in CATEGORIES
        assert len(CATEGORIES) >= 12

    def test_slugs_unique_names(self):
        names = [name for name, _ in CATEGORIES.values()]
        assert len(names) == len(set(names))


class TestStoreEventCategory:
    def test_category_written_to_event(self, db):
        make_venue(db)
        item = make_item(db)
        extracted = ExtractedEvent(
            title="Клубная ностальгия", starts_at=None, confidence=0.9, category="тематический вечер"
        )
        event, _ = store_event(db, raw_item=item, event=extracted,
                               source_screen_name="v_megapolis")

        assert event.category_id is not None
        from src.models import Category

        category = db.get(Category, event.category_id)
        assert category.slug == "party"

    def test_catalog_created_once(self, db):
        make_venue(db)
        from src.models import Category

        for i in range(3):
            item = make_item(db)
            store_event(
                db, raw_item=item,
                event=ExtractedEvent(title=f"Событие {i}", starts_at=None,
                                     confidence=0.9, category="концерт"),
                source_screen_name="v_megapolis",
            )

        slugs = [c.slug for c in db.query(Category).all()]
        assert len(slugs) == len(set(slugs)), "категории не должны дублироваться"
        assert "concert" in slugs
