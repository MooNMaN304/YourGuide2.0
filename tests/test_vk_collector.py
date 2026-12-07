"""Тесты VK-коллектора: разбор ответа API и выделение картинок-афиш.

Сеть не нужна: fetch() разбит на _call() (сеть) + разбор. Здесь проверяем
разбор и то, что посты «только картинка» не теряются — префильтр их срежет,
но Collector обязан пометить их как image_only.
"""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from src.collectors.base import CollectorError
from src.collectors.vk import VKCollector

POSTS = {
    "items": [
        {
            "id": 101,
            "owner_id": -555,
            "date": 1796000000,
            "text": "Концерт 14 декабря в 19:00, КРК Мегаполис, билеты от 1200 ₽",
            "attachments": [
                {"type": "photo", "photo": {"sizes": [
                    {"width": 100, "height": 100, "url": "https://vk.com/small.jpg"},
                    {"width": 1080, "height": 1350, "url": "https://vk.com/big.jpg"},
                ]}},
            ],
        },
        {
            # Типичная афиша: только картинка, текста нет
            "id": 102,
            "owner_id": -555,
            "date": 1796000100,
            "text": "",
            "attachments": [
                {"type": "photo", "photo": {"sizes": [
                    {"width": 1280, "height": 1280, "url": "https://vk.com/poster.jpg"},
                ]}},
                {"type": "video", "video": {"title": "clip"}},
            ],
        },
        {
            # Ни текста, ни картинки — пост-заглушка, пропускаем
            "id": 103,
            "owner_id": -555,
            "date": 1796000200,
            "text": "   ",
            "attachments": [{"type": "link", "link": {"url": "https://x"}}],
        },
    ]
}


def _collector() -> VKCollector:
    collector = VKCollector(limit=10, token="test-token")
    collector._call = lambda method, params: POSTS  # noqa: SLF001 — подмена сети
    return collector


def _source(screen_name: str = "coffeeway"):
    return SimpleNamespace(name=screen_name, external_id=screen_name)


def test_fetch_skips_empty_and_marks_image_only():
    items = _collector().fetch(_source())

    assert len(items) == 2  # 103 отброшен
    text_post, poster_post = items

    assert text_post.external_id == "101"
    assert text_post.payload["image_only"] is False
    # Берём самый крупный размер, а не первый
    assert text_post.payload["images"] == ["https://vk.com/big.jpg"]
    assert text_post.url == "https://vk.com/wall-555_101"
    assert text_post.published_at == datetime.fromtimestamp(1796000000, tz=UTC)

    assert poster_post.payload["image_only"] is True
    assert poster_post.payload["has_images"] is True
    assert poster_post.payload["images"] == ["https://vk.com/poster.jpg"]
    # Видео в картинки не попадает
    assert "clip" not in str(poster_post.payload["images"])


def test_fetch_drops_posts_older_than_max_age():
    """Заброшенный паблик отдаёт посты годичной давности — их не оплачиваем."""
    import time

    old = int(time.time()) - 400 * 86400  # 400 дней назад
    fresh = int(time.time()) - 2 * 86400  # два дня назад
    posts = {
        "items": [
            {"id": 900, "owner_id": -1, "date": fresh, "text": "Свежий анонс концерта", "attachments": []},
            {"id": 899, "owner_id": -1, "date": old, "text": "Старый пост 2025 года", "attachments": []},
        ]
    }
    collector = VKCollector(limit=10, token="t", max_age_days=30)
    collector._call = lambda method, params: posts  # noqa: SLF001 — подмена сети

    items = collector.fetch(_source())

    assert len(items) == 1
    assert items[0].external_id == "900"


def test_fetch_without_token_raises(monkeypatch):
    """Токен не должен подтягиваться из .env: локальный .env у каждого свой."""
    import src.collectors.vk as vk_module

    monkeypatch.setattr(vk_module.settings, "VK_SERVICE_TOKEN", "")
    collector = VKCollector(limit=5, token="")
    with pytest.raises(CollectorError, match="VK_SERVICE_TOKEN"):
        collector.fetch(_source())


def test_fetch_without_external_id_raises():
    with pytest.raises(CollectorError, match="external_id"):
        _collector().fetch(SimpleNamespace(name="x", external_id=None))


def test_vk_api_error_is_raised_not_swallowed(monkeypatch):
    """Ошибка в 200-ответе VK должна стать CollectorError с кодом."""
    import src.collectors.vk as vk_module

    class FakeResponse:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {"error": {"error_code": 5, "error_msg": "User authorization failed"}}

    monkeypatch.setattr(vk_module.httpx, "get", lambda *a, **kw: FakeResponse())

    collector = VKCollector(limit=5, token="bad")
    with pytest.raises(CollectorError) as exc_info:
        collector.fetch(_source())

    assert "ошибка 5" in str(exc_info.value)
    # Битый ключ API — не вина источника: один ключ на все 32 паблика.
    # Пометка blocked выключила бы их все до ручной починки.
    assert exc_info.value.blocked is False
    assert exc_info.value.token_problem is True
