"""Pydantic-схемы: то, что возвращает LLM. Не ORM-модели.

Схемы отдельно от моделей БД намеренно: LLM возвращает «идеальный» объект,
а маппинг в Event делает отдельный код. Так можно менять схему промпта,
не задевая базу.
"""

from datetime import datetime

from pydantic import BaseModel, Field


class ExtractedEvent(BaseModel):
    """Событие, извлечённое из одного поста/новости."""

    title: str = Field(description="Название события, до 120 символов, без эмодзи")
    description: str | None = Field(
        default=None, description="1-2 предложения сути, без рекламы и призывов подписаться"
    )
    starts_at: datetime | None = Field(
        default=None, description="Дата и время начала в ISO 8601. None, если не указано"
    )
    ends_at: datetime | None = None
    venue_name: str | None = Field(
        default=None,
        description="Название места: клуб, театр, кафе, парк. Ищи в строке «МЕСТО» "
        "или «ГДЕ». Это НЕ организатор и НЕ название самого события",
    )
    address: str | None = Field(
        default=None, description="Адрес места: улица, дом. Только если указан явно"
    )
    category: str | None = Field(
        default=None,
        description="Одна категория: концерт, выставка, театр, кино, спорт, "
        "образование, дети, ярмарка, экскурсия, другое",
    )
    price_min: float | None = None
    price_max: float | None = None
    price_note: str | None = Field(
        default=None, description="Если цену не выразить числом: 'вход свободный'"
    )
    source_url: str | None = None
    confidence: float = Field(
        ge=0.0, le=1.0, description="Уверенность, что это реальное событие с датой и местом"
    )
    reason: str | None = Field(
        default=None, description="Если confidence < 0.7 — что именно смущает"
    )


class ExtractionResult(BaseModel):
    """Ответ модели на один текст: событие может отсутствовать."""

    is_event: bool = Field(description="True, если текст описывает конкретное событие с датой")
    event: ExtractedEvent | None = None
    # Короткое объяснение, почему текст не признан событием. Раньше объяснение
    # было только внутри event, а при is_event=false объекта event нет —
    # и отказы оставались без причины, что делало отладку источника слепой.
    reason: str | None = Field(
        default=None,
        description="Если is_event=false — одной фразой, почему это не событие",
    )
