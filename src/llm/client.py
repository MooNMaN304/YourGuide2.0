"""Клиент LLM через OpenRouter (OpenAI-совместимый API).

Один ключ — все модели. Смена модели = смена строки в .env, код не трогаем.
Пока реализован только не-стриминговый JSON-режим: для экстракции этого хватает.
"""

import json
import time
from decimal import Decimal
from typing import TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from src.config import settings
from src.logger import get_logger

logger = get_logger(__name__)

T = TypeVar("T", bound=BaseModel)

# Ориентировочные цены, $ за 1М токенов. Нужны для поля cost_usd — считаем сами,
# не полагаясь на ответ провайдера. Актуальность проверена через
# GET https://openrouter.ai/api/v1/models (scripts/probe_models.py).
PRICES_PER_MILLION: dict[str, tuple[float, float]] = {
    # Финалисты (цена без :batch)
    "tencent/hy4-flash": (0.035, 0.141),
    "deepseek/deepseek-v4.1-flash": (0.051, 0.567),
    "~deepseek/deepseek-v4-flash-latest": (0.045, 0.136),
    "~z-ai/glm-flash-latest": (0.036, 0.082),
    "qwen/qwen3.7-flash": (0.030, 0.130),
    "openai/gpt-4.1-nano": (0.100, 0.400),
    "google/gemini-3.1-flash-lite": (0.250, 1.500),
}


class LLMError(Exception):
    pass


def estimate_cost(model: str, prompt_tokens: int, completion_tokens: int) -> Decimal:
    """Оценка стоимости вызова в долларах. Неизвестная модель — по средней цене."""
    inp, out = PRICES_PER_MILLION.get(model, (0.5, 2.0))
    cost = (prompt_tokens * inp + completion_tokens * out) / 1_000_000
    return Decimal(f"{cost:.6f}")


class LLMClient:
    """Минимальный клиент: один метод для «получи JSON по схеме»."""

    def __init__(self, api_key: str | None = None, base_url: str | None = None) -> None:
        self.api_key = api_key or settings.OPENROUTER_API_KEY
        self.base_url = base_url or settings.OPENROUTER_BASE_URL

    def complete_text(
        self,
        *,
        system: str,
        user: str,
        model: str | None = None,
        temperature: float = 0.3,
        max_retries: int = 2,
    ) -> tuple[str, Decimal]:
        """Получить свободный текст (не JSON). Для правки постов.

        Схема здесь не нужна: человек уже написал инструкцию, и модель должна
        вернуть именно готовый пост, а не объект. JSON-режим заставил бы её
        заворачивать текст в поле, а это лишние кавычки и экранирование.
        """
        if not self.api_key:
            raise LLMError("OPENROUTER_API_KEY не задан — заполни .env")

        model = model or settings.fallback_model or settings.extractor_model
        last_error: Exception | None = None

        for attempt in range(1, max_retries + 1):
            try:
                response = httpx.post(
                    f"{self.base_url}/chat/completions",
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": model,
                        "temperature": temperature,
                        "messages": [
                            {"role": "system", "content": system},
                            {"role": "user", "content": user},
                        ],
                    },
                    timeout=90.0,
                )
                response.raise_for_status()
                data = response.json()
                choice = data["choices"][0]
                content = (choice["message"]["content"] or "").strip()

                usage = data.get("usage", {})
                cost = estimate_cost(
                    model,
                    usage.get("prompt_tokens", 0),
                    usage.get("completion_tokens", 0),
                )
                logger.info(
                    "Правка поста %s: %d токенов, $%s | finish=%s",
                    model,
                    usage.get("completion_tokens", 0),
                    cost,
                    choice.get("finish_reason"),
                )

                if not content:
                    raise ValueError(f"пустой ответ (finish={choice.get('finish_reason')})")
                return content, cost

            except (KeyError, ValueError, TypeError) as exc:
                last_error = exc
                logger.warning("Попытка %d/%d: %s", attempt, max_retries, exc)
            except httpx.HTTPStatusError as exc:
                last_error = exc
                status = exc.response.status_code
                logger.warning("Попытка %d/%d: HTTP %d", attempt, max_retries, status)
                if status not in (429, 500, 502, 503, 504):
                    break
            except httpx.HTTPError as exc:
                last_error = exc
                logger.warning("Попытка %d/%d: сеть: %s", attempt, max_retries, exc)

            time.sleep(2**attempt)

        raise LLMError(f"Не удалось получить ответ за {max_retries} попыток: {last_error}")

    def complete_json(
        self,
        *,
        system: str,
        user: str,
        schema: type[T],
        model: str | None = None,
        temperature: float = 0.1,
        max_retries: int = 3,
    ) -> tuple[T, Decimal]:
        """Вернуть валидированный по pydantic-схеме ответ и стоимость вызова."""
        if not self.api_key:
            raise LLMError("OPENROUTER_API_KEY не задан — заполни .env")

        model = model or settings.extractor_model
        last_error: Exception | None = None

        # JSON Schema из pydantic — чтобы модель физически не могла вернуть
        # плоскую структуру без вложенного event. С голым json_object она
        # возвращает {"is_event": true, "title": ...}, схема валит такое,
        # и настоящие события теряются.
        json_schema = schema.model_json_schema()
        response_format = {
            "type": "json_schema",
            "json_schema": {
                "name": schema.__name__,
                "schema": json_schema,
                "strict": True,
            },
        }

        for attempt in range(1, max_retries + 1):
            try:
                response = httpx.post(
                    f"{self.base_url}/chat/completions",
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": model,
                        "temperature": temperature,
                        "messages": [
                            {"role": "system", "content": system},
                            {"role": "user", "content": user},
                        ],
                        "response_format": response_format,
                    },
                    timeout=90.0,
                )
                response.raise_for_status()
                data = response.json()

                choice = data["choices"][0]
                content = choice["message"]["content"]
                usage = data.get("usage", {})
                cost = estimate_cost(
                    model,
                    usage.get("prompt_tokens", 0),
                    usage.get("completion_tokens", 0),
                )
                logger.info(
                    "LLM %s: %d+%d токенов, $%s | finish=%s | ответ: %s",
                    model,
                    usage.get("prompt_tokens", 0),
                    usage.get("completion_tokens", 0),
                    cost,
                    choice.get("finish_reason"),
                    (content or "")[:500],
                )

                # Пустой content — модель съела лимит на reasoning или оборвалась.
                # Это не ответ: json.loads(None) уронил бы весь цикл, а не один пост.
                if not content:
                    raise ValueError(f"пустой ответ модели (finish={choice.get('finish_reason')})")

                raw = json.loads(content)

                # Проверка смысловой целостности: is_event=true обязан прийти
                # с непустым event. Валидный по типам ответ с event=null — это
                # либо потерянное событие, либо «событие вроде есть, но
                # извлечь нечего» (нет даты в тексте). Различаем по reason:
                # если модель объяснила, почему не извлекла, — повторяться
                # бессмысленно, она ответит так же и потратит вторые токены.
                # Старая форма ответа: поле event вместо списка events.
                if isinstance(raw, dict) and "event" in raw and "events" not in raw:
                    single = raw.pop("event")
                    raw["events"] = [single] if single else []

                if (
                    isinstance(raw, dict)
                    and raw.get("is_event") is True
                    and not raw.get("events")
                ):
                    if raw.get("reason"):
                        logger.warning(
                            "Модель не извлекла событие и объяснила причину: %s",
                            str(raw.get("reason"))[:160],
                        )
                        raw = {
                            "is_event": False,
                            "events": [],
                            "reason": raw.get("reason"),
                        }
                    else:
                        raise ValueError("is_event=true при пустом event")

                parsed = schema.model_validate(raw)
                return parsed, cost

            except (ValidationError, json.JSONDecodeError, KeyError, ValueError, TypeError) as exc:
                # Модель ответила не по схеме — ретраим, иногда с первого раза не выходит
                last_error = exc
                logger.warning("Попытка %d/%d: ответ не по схеме: %s", attempt, max_retries, exc)
            except httpx.HTTPStatusError as exc:
                last_error = exc
                status = exc.response.status_code
                logger.warning("Попытка %d/%d: HTTP %d", attempt, max_retries, status)
                # 4xx кроме 429 не лечится повтором
                if status not in (429, 500, 502, 503, 504):
                    break
            except httpx.HTTPError as exc:
                last_error = exc
                logger.warning("Попытка %d/%d: сеть: %s", attempt, max_retries, exc)

            time.sleep(2**attempt)

        raise LLMError(f"Не удалось получить ответ за {max_retries} попыток: {last_error}")
