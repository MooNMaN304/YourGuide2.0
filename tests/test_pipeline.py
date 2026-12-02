"""Тесты префильтра и сохранения — логика, где ошибка стоит денег."""

from src.collectors.base import CollectedItem
from src.models import RawItem, Source, SourceKind
from src.pipeline.prefilter import prefilter
from src.pipeline.store import store_collected


class TestPrefilter:
    def test_empty_rejected(self):
        assert prefilter("").keep is False
        assert prefilter("   ").keep is False

    def test_short_rejected(self):
        result = prefilter("Привет!")
        assert result.keep is False
        assert "короткий" in result.reason

    def test_ad_rejected(self):
        text = "Друзья, подписывайтесь на канал и получайте ещё больше новостей о городе!"
        assert prefilter(text).keep is False

    def test_real_event_kept_with_marker(self):
        text = (
            "15 марта в 19:00 в Драматическом театре состоится премьера спектакля "
            "«Гроза». Билеты от 500 рублей, есть льготные места."
        )
        result = prefilter(text)
        assert result.keep is True
        assert result.has_event_marker is True

    def test_long_text_rejected(self):
        assert prefilter("а" * 9000).keep is False


class TestStore:
    def _source(self, db, name="Тест RSS"):
        src = Source(kind=SourceKind.RSS, name=name, url="http://example.com/rss")
        db.add(src)
        db.flush()
        return src

    def test_stores_new_items(self, db):
        source = self._source(db)
        items = [
            CollectedItem(text="Первое событие города, концерт в филармонии"),
            CollectedItem(text="Второе событие города, выставка в музее"),
        ]
        assert store_collected(db, source, items) == 2
        assert db.query(RawItem).count() == 2

    def test_skips_duplicates_in_db(self, db):
        source = self._source(db)
        items = [CollectedItem(text="Концерт в филармонии 15 марта")]
        assert store_collected(db, source, items) == 1
        # Повторный опрос того же источника не должен плодить записи
        assert store_collected(db, source, items) == 0
        assert db.query(RawItem).count() == 1

    def test_skips_duplicates_inside_batch(self, db):
        source = self._source(db)
        items = [
            CollectedItem(text="Одно и то же событие"),
            CollectedItem(text="Одно и то же событие"),
        ]
        assert store_collected(db, source, items) == 1

    def test_whitespace_variation_is_same_item(self, db):
        source = self._source(db)
        store_collected(db, source, [CollectedItem(text="Концерт   15 марта")])
        store_collected(db, source, [CollectedItem(text="Концерт\n15  марта")])
        assert db.query(RawItem).count() == 1
