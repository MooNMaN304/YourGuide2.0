"""RawItem — сырьё, «как пришло от источника».

Главное правило: raw_text и raw_html не меняются после создания.
Меняются только status, error, cost_usd. Благодаря этому событие можно
переизвлечь другой моделью, не дёргая источник повторно.
"""

import enum
import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import DateTime, Enum, ForeignKey, Index, Numeric, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.db.base import Base, TimestampMixin
from src.db.types import JSONType, UUIDType


class RawItemStatus(str, enum.Enum):
    NEW = "new"  # только что собрано, LLM ещё не смотрел
    PROCESSED = "processed"  # извлечено, событие создано
    SKIPPED = "skipped"  # префильтр или LLM решили: не событие
    FAILED = "failed"  # ошибка обработки, можно повторить


class RawItem(Base, TimestampMixin):
    __tablename__ = "raw_item"

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=uuid.uuid4)
    source_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("source.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    # id поста/записи на стороне источника — для трассировки
    external_id: Mapped[str | None] = mapped_column(String(255))
    # sha256(нормализованный текст + url) — UNIQUE, бесплатная защита от дублей
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)

    raw_text: Mapped[str] = mapped_column(Text, nullable=False)
    raw_html: Mapped[str | None] = mapped_column(Text)
    # Весь объект из API как есть — на случай, если что-то не разобрали
    raw_payload: Mapped[dict | None] = mapped_column(JSONType)

    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    status: Mapped[RawItemStatus] = mapped_column(
        Enum(RawItemStatus, name="raw_item_status"),
        nullable=False,
        default=RawItemStatus.NEW,
        index=True,
    )
    error: Mapped[str | None] = mapped_column(Text)
    # Сколько стоила обработка этого элемента — не для красоты, для контроля бюджета
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(10, 6), nullable=False, default=0)

    source: Mapped["Source"] = relationship(back_populates="raw_items")  # noqa: F821

    __table_args__ = (
        # Главный рабочий запрос пайплайна: «что новое и не обработано»
        Index("ix_raw_item_status_fetched", "status", "fetched_at"),
    )

    def __repr__(self) -> str:
        return f"<RawItem {self.id} status={self.status.value}>"
