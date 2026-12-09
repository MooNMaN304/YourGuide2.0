"""Тест схемы «дешёвая модель → fallback».

Главная проверка: при неуверенности дешёвой модели текст уходит на вторую,
а при провале экстрактора — тоже. Без ключа OpenRouter не запускается,
поэтому клиент подменяется фейком.
"""

from datetime import datetime
from decimal import Decimal

import pytest

from src.config import get_settings
from src.llm.client import LLMError
from src.pipeline.extract import extract_with_fallback
from src.schemas.extraction import ExtractedEvent, ExtractionResult


class FakeClient:
    """Подменяет LLMClient: отдаёт заранее заданные ответы по моделям."""

    def __init__(self, responses: dict[str, object]) -> None:
        self.responses = responses
        self.calls: list[str] = []

    def complete_json(self, *, model: str, **kwargs):  # noqa: ANN003
        self.calls.append(model)
        value = self.responses[model]
        if isinstance(value, Exception):
            raise value
        return value, Decimal("0.0001")


def make_result(confidence: float, *, starts_at=None) -> ExtractionResult:
    """Событие с датой по умолчанию: без даты срабатывает другое правило."""
    return ExtractionResult(
        is_event=True,
        events=[
            ExtractedEvent(
                title="Концерт в филармонии",
                confidence=confidence,
                starts_at=starts_at,
            )
        ],
    )


@pytest.fixture
def models(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "LLM_MODEL_EXTRACTOR", "cheap/model")
    monkeypatch.setattr(settings, "LLM_MODEL_FALLBACK", "strong/model")
    monkeypatch.setattr(settings, "CONFIDENCE_REVIEW_THRESHOLD", 0.7)
    monkeypatch.setattr(settings, "LLM_DEBUG_FREE", False)
    return settings


class TestExtractWithFallback:
    def test_confident_result_not_escalated(self, models):
        client = FakeClient({"cheap/model": make_result(0.95)})
        result, _ = extract_with_fallback(client, text="текст")
        assert result.event.confidence == 0.95
        assert client.calls == ["cheap/model"]

    def test_low_confidence_escalated(self, models):
        client = FakeClient(
            {
                "cheap/model": make_result(0.4, starts_at=datetime(2026, 12, 20, 19)),
                "strong/model": make_result(0.9, starts_at=datetime(2026, 12, 20, 19)),
            }
        )
        result, cost = extract_with_fallback(client, text="текст")
        assert result.event.confidence == 0.9
        assert client.calls == ["cheap/model", "strong/model"]
        # Платим за обе попытки
        assert cost == Decimal("0.0002")

    def test_missing_date_not_escalated(self, models):
        """Нет даты в тексте — сильная модель её не найдёт, деньги впустую.

        Живой случай: RSS-ленты отдают описание без даты. Каждый такой пост
        звал вторую модель и получал тот же null — половина бюджета.
        """
        client = FakeClient(
            {
                "cheap/model": make_result(0.4, starts_at=None),
                "strong/model": make_result(0.9, starts_at=None),
            }
        )
        result, _ = extract_with_fallback(client, text="описание без даты")
        assert client.calls == ["cheap/model"]
        assert result.event.confidence == 0.4

    def test_not_event_not_escalated(self, models):
        client = FakeClient({"cheap/model": ExtractionResult(is_event=False)})
        result, _ = extract_with_fallback(client, text="новость")
        assert result.is_event is False
        assert client.calls == ["cheap/model"]

    def test_extractor_failure_uses_fallback(self, models):
        client = FakeClient(
            {
                "cheap/model": LLMError("схема сломана"),
                "strong/model": make_result(0.9),
            }
        )
        result, _ = extract_with_fallback(client, text="текст")
        assert result.event.confidence == 0.9
        assert client.calls == ["cheap/model", "strong/model"]

    def test_both_fail_raises(self, models):
        client = FakeClient(
            {
                "cheap/model": LLMError("схема сломана"),
                "strong/model": LLMError("тоже сломана"),
            }
        )
        with pytest.raises(LLMError):
            extract_with_fallback(client, text="текст")

    def test_no_fallback_configured_returns_original(self, models, monkeypatch):
        monkeypatch.setattr(models, "LLM_MODEL_FALLBACK", "")
        client = FakeClient({"cheap/model": make_result(0.4)})
        result, _ = extract_with_fallback(client, text="текст")
        assert result.event.confidence == 0.4
        assert client.calls == ["cheap/model"]

    def test_debug_free_mode_uses_free_model_and_no_fallback(self, models, monkeypatch):
        """В отладке работает бесплатная модель, fallback отключён — баланс не тратится."""
        monkeypatch.setattr(models, "LLM_DEBUG_FREE", True)
        client = FakeClient({"baidu/ernie-5.5-flash-preview:free": make_result(0.3)})
        result, _ = extract_with_fallback(client, text="текст")
        assert client.calls == ["baidu/ernie-5.5-flash-preview:free"]
        assert result.event.confidence == 0.3
