"""Тест «LLM вернул is_event=true без полей» — главный источник потери афиш.

Модель нередко отвечает {"is_event": true, "event": null}: по типам это валидно,
но событие фактически потеряно. Клиент обязан такой ответ не принимать,
а переспросить. Сеть подменяется фейковым httpx.post.
"""

from decimal import Decimal

import pytest

import src.llm.client as client_module
from src.llm.client import LLMClient, LLMError
from src.schemas.extraction import ExtractionResult


class FakeResponse:
    status_code = 200

    def __init__(self, content: str) -> None:
        self._content = content

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        return {
            "choices": [{"message": {"content": self._content}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 50},
        }


def _client() -> LLMClient:
    return LLMClient(api_key="test-key", base_url="https://openrouter.ai/api/v1")


def test_event_without_payload_is_retried(monkeypatch):
    """is_event=true + event=null → ответ отвергнут, а не превращён в «не событие»."""
    answers = iter(
        [
            '{"is_event": true, "event": null}',
            '{"is_event": true, "event": {"title": "84", "confidence": 0.95}}',
        ]
    )
    sent: list[dict] = []

    def fake_post(url, *, headers, json, timeout):  # noqa: A002
        sent.append(json)
        return FakeResponse(next(answers))

    monkeypatch.setattr(client_module.httpx, "post", fake_post)

    result, cost = _client().complete_json(
        system="s", user="u", schema=ExtractionResult, model="cheap/model", max_retries=2
    )

    assert result.is_event is True
    assert result.event is not None
    assert result.event.title == "84"
    assert len(sent) == 2
    assert isinstance(cost, Decimal)


def test_event_without_payload_exhausting_retries_raises(monkeypatch):
    monkeypatch.setattr(
        client_module.httpx,
        "post",
        lambda *a, **kw: FakeResponse('{"is_event": true, "event": null}'),
    )

    with pytest.raises(LLMError, match="пустом event"):
        _client().complete_json(
            system="s", user="u", schema=ExtractionResult, model="cheap/model", max_retries=2
        )


def test_not_event_passes_without_retry(monkeypatch):
    """Честное «не событие» — валидный ответ, переспрашивать не нужно."""
    calls = []

    def fake_post(url, *, headers, json, timeout):  # noqa: A002
        calls.append(json)
        return FakeResponse('{"is_event": false, "event": null}')

    monkeypatch.setattr(client_module.httpx, "post", fake_post)

    result, _ = _client().complete_json(
        system="s", user="u", schema=ExtractionResult, model="cheap/model", max_retries=3
    )

    assert result.is_event is False
    assert len(calls) == 1


def test_empty_content_is_retried_not_crashed(monkeypatch):
    """content=None (обрыв по лимиту) — ретрай, а не TypeError, роняющий цикл."""
    answers = iter([None, '{"is_event": false, "event": null}'])
    calls = []

    def fake_post(url, *, headers, json, timeout):  # noqa: A002
        calls.append(json)
        return FakeResponse(next(answers))

    monkeypatch.setattr(client_module.httpx, "post", fake_post)

    result, _ = _client().complete_json(
        system="s", user="u", schema=ExtractionResult, model="cheap/model", max_retries=2
    )

    assert result.is_event is False
    assert len(calls) == 2


def test_request_carries_json_schema(monkeypatch):
    """Схема должна уходить в response_format, иначе модель отвечает плоско."""
    sent = []

    def fake_post(url, *, headers, json, timeout):  # noqa: A002
        sent.append(json)
        return FakeResponse('{"is_event": false, "event": null}')

    monkeypatch.setattr(client_module.httpx, "post", fake_post)

    _client().complete_json(
        system="s", user="u", schema=ExtractionResult, model="cheap/model", max_retries=1
    )

    fmt = sent[0]["response_format"]
    assert fmt["type"] == "json_schema"
    assert fmt["json_schema"]["strict"] is True
    assert "events" in fmt["json_schema"]["schema"]["properties"]
