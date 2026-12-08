"""Экстракция события с двумя моделями: дешёвая + fallback.

Схема ровно та, что обсуждали: дешёвая модель делает 90% работы,
а если она сломала схему или сама призналась в неуверенности —
тот же текст уходит на более сильную модель.

Стоимость обеих попыток суммируется в cost_usd: платим за то, что реально ушло.
"""

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from src.config import get_settings
from src.llm.client import LLMClient, LLMError
from src.llm.prompts import extraction_system
from src.logger import get_logger
from src.schemas.extraction import ExtractionResult

logger = get_logger(__name__)


def known_venue_names(db: Session) -> list[str]:
    """Названия заведений из справочника — подсказка модели.

    Отдаём только существующие записи: так модель видит реальные места города
    и не придумывает вариаций. Пустой справочник — пустой список, промпт
    останется прежним.
    """
    from src.models import Venue

    return [name for name in db.scalars(select(Venue.name)).all() if name]


def extract_with_fallback(
    client: LLMClient,
    *,
    text: str,
    venue_names: list[str] | None = None,
) -> tuple[ExtractionResult, Decimal]:
    """Извлечь событие из текста, при провале эскейпив на fallback-модель.

    venue_names — названия заведений из справочника: подсказка модели, чтобы
    она выбирала существующее место, а не сочиняла («в Прачечной»).
    """
    settings = get_settings()  # читаем каждый раз: тесты подменяют настройки
    system = extraction_system(venue_names)
    total_cost = Decimal(0)
    last_error: Exception | None = None

    # ── Попытка дешёвой моделью ────────────────────────────────
    try:
        result, cost = client.complete_json(
            system=system,
            user=text,
            schema=ExtractionResult,
            model=settings.extractor_model,
            max_retries=settings.LLM_EXTRACTOR_ATTEMPTS,
        )
        total_cost += cost

        # Дешёвая модель уверена — отдаём как есть.
        # Порог намеренно мягкий: событие всё равно идёт на проверку человеком.
        # Но «низкая уверенность из-за отсутствия даты» — не повод звать
        # сильную модель: в тексте даты нет, и она её не найдёт. На RSS-лентах
        # таких постов половина; каждый перепрогон — двойные деньги и время.
        no_date_in_text = result.is_event and result.event is not None and (
            result.event.starts_at is None
        )
        needs_fallback = (
            result.is_event
            and result.event is not None
            and result.event.confidence < settings.CONFIDENCE_REVIEW_THRESHOLD
            and not no_date_in_text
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
            system=system,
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
