"""Правила фильтрации до LLM: источник и пост.

Смысл этих тестов — деньги. Каждое правило здесь отсекает оплаченный вызов
модели, поэтому регрессия в них = счёт за заброшенные паблики.
"""

from datetime import UTC, datetime, timedelta

import pytest

from src.models import Source, SourceActivity, SourceHealth, SourceKind
from src.pipeline.source_rules import (
    DEAD_SOURCE_DAYS,
    FRESH_POST_DAYS,
    STALE_SOURCE_DAYS,
    assess_source,
    should_skip_post,
)

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)


def days_ago(n: int) -> datetime:
    return NOW - timedelta(days=n)


class TestAssessSource:
    def test_fresh_post_is_active(self):
        v = assess_source(days_ago(2), now=NOW)
        assert v.activity == "active"

    def test_no_posts_is_dead(self):
        v = assess_source(None, now=NOW)
        assert v.activity == "dead"
        assert "нет ни одного поста" in v.reason

    def test_old_posts_make_source_dead(self):
        """ICON, Dublin, Belov — реальные примеры: посты 2020-2025 года."""
        v = assess_source(days_ago(DEAD_SOURCE_DAYS + 1), now=NOW)
        assert v.activity == "dead"
        assert "заброшено" in v.reason

    def test_boundary_dead_is_not_yet_dead(self):
        v = assess_source(days_ago(DEAD_SOURCE_DAYS), now=NOW)
        assert v.activity == "stale"

    def test_slow_source_is_stale(self):
        v = assess_source(days_ago(STALE_SOURCE_DAYS + 5), now=NOW)
        assert v.activity == "stale"

    def test_naive_datetime_treated_as_utc(self):
        v = assess_source(datetime(2026, 12, 2, 10, 0), now=NOW)
        assert v.activity == "active"


class TestShouldSkipPost:
    def test_fresh_post_kept(self):
        v = should_skip_post(
            published_at=days_ago(3), text="Концерт 10 декабря в 19:00", now=NOW
        )
        assert v.keep is True

    def test_old_post_skipped(self):
        v = should_skip_post(
            published_at=days_ago(FRESH_POST_DAYS + 1), text="Концерт 10 декабря", now=NOW
        )
        assert v.keep is False
        assert "старше" in v.reason

    def test_image_placeholder_skipped(self):
        """Заглушка коллектора для поста-картинки не должна идти в текст-экстрактор."""
        v = should_skip_post(
            published_at=days_ago(1),
            text="[пост без текста — только изображение]",
            now=NOW,
        )
        assert v.keep is False
        assert "картинка" in v.reason

    def test_empty_text_skipped(self):
        v = should_skip_post(published_at=days_ago(1), text="   ", now=NOW)
        assert v.keep is False

    def test_too_short_text_skipped(self):
        v = should_skip_post(published_at=days_ago(1), text="афиша", now=NOW)
        assert v.keep is False
        assert "короткий" in v.reason

    def test_missing_date_not_skipped_by_rules(self):
        """Без даты поста правило возраста не применяется — решает LLM."""
        v = should_skip_post(published_at=None, text="Концерт 10 декабря в 19:00", now=NOW)
        assert v.keep is True


class TestSourceUsable:
    def _source(self, **kwargs) -> Source:
        defaults = {
            "kind": SourceKind.VK,
            "name": "test",
            "external_id": "test",
            "is_active": True,
            "activity": SourceActivity.ACTIVE,
            "health": SourceHealth.OK,
        }
        defaults.update(kwargs)
        return Source(**defaults)

    def test_active_source_usable(self):
        assert self._source().is_usable is True

    def test_dead_activity_not_usable(self):
        assert self._source(activity=SourceActivity.DEAD).is_usable is False

    def test_stale_not_usable(self):
        assert self._source(activity=SourceActivity.STALE).is_usable is False

    def test_unknown_is_usable(self):
        """Неисследованный источник пробуем: иначе он никогда не станет ACTIVE.

        Живой случай: после переноса базы все источники стали UNKNOWN,
        и сбор остановился полностью — «в работе: 0» из 57.
        """
        assert self._source(activity=SourceActivity.UNKNOWN).is_usable is True

    def test_dead_not_usable(self):
        """Мёртвый источник не трогаем — денег он не стоит."""
        assert self._source(activity=SourceActivity.DEAD).is_usable is False

    def test_stale_not_usable(self):
        """Давно не постивший — на проверку, а не в постоянную работу."""
        assert self._source(activity=SourceActivity.STALE).is_usable is False

    def test_inactive_not_usable(self):
        assert self._source(is_active=False).is_usable is False

    def test_blocked_not_usable(self):
        assert self._source(health=SourceHealth.BLOCKED).is_usable is False
