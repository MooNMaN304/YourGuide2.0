"""Экстракция события с двумя моделями: дешёвая + fallback.

Схема ровно та, что обсуждали: дешёвая модель делает 90% работы,
а если она сломала схему или сама призналась в неуверенности —
тот же текст уходит на более сильную модель.

Стоимость обеих попыток суммируется в cost_usd: платим за то, что реально ушло.
"""

from decimal import Decimal

from src.config import get_settings
from src.llm.client import LLMClient, LLMError
from src.llm.prompts import EXTRACTION_SYSTEM
from src.logger import get_logger
from src.schemas.extraction import ExtractionResult

logger = get_logger(__name__)


def extract_with_fallback(client: LLMClient, *, text: str) -> tuple[ExtractionResult, Decimal]:
    """Извлечь событие из текста, при провале эскейпив на fallback-модель."""
    settings = get_settings()  # читаем каждый раз: тесты подменяют настройки
    total_cost = Decimal(0)
    last_error: Exception | None = None

    # ── Попытка дешёвой моделью ────────────────────────────────
    try:
        result, cost = client.complete_json(
            system=EXTRACTION_SYSTEM,
            user=text,
            schema=ExtractionResult,
            model=settings.extractor_model,
            max_retries=settings.LLM_EXTRACTOR_ATTEMPTS,
        )
        total_cost += cost

        # Дешёвая модель уверена — отдаём как есть.
        # Порог намеренно мягкий: событие всё равно идёт на проверку человеком.
        needs_fallback = (
            result.is_event
            and result.event is not None
            and result.event.confidence < settings.CONFIDENCE_REVIEW_THRESHOLD
        )
        if not needs_fallback or not settings.fallback_model:
            return result, total_cost

        logger.info(
            "Экстрактор дал confidence=%.2f — перепрогон через %s",
            result.event.confidence,
            settings.fallback_model,
        )

    except LLMError as exc:
        last_error = exc
        logger.warning("Экстрактор %s провалился: %s", settings.extractor_model, exc)
        if not settings.fallback_model:
            raise

    # ── Попытка более сильной моделью ──────────────────────────
    try:
        result, cost = client.complete_json(
            system=EXTRACTION_SYSTEM,
            user=text,
            schema=ExtractionResult,
            model=settings.fallback_model,
            max_retries=2,
        )
        total_cost += cost
        return result, total_cost
    except LLMError as exc:
        logger.error("Fallback %s тоже провалился: %s", settings.fallback_model, exc)
        raise (last_error or exc) from exc
