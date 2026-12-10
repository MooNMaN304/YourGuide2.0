"""Event — событие афиши. Главная сущность проекта."""

import enum
import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import Boolean, DateTime, Enum, Float, ForeignKey, Index, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.db.base import Base, TimestampMixin
from src.db.types import UUIDType


class EventStatus(str, enum.Enum):
    DRAFT = "draft"  # создано агентом, ждёт решения человека
    APPROVED = "approved"  # человек одобрил, готово к публикации
    PUBLISHED = "published"  # опубликовано
    REJECTED = "rejected"  # человек отклонил
    EXPIRED = "expired"  # прошло, чистится планировщиком


class Event(Base, TimestampMixin):
    __tablename__ = "event"

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=uuid.uuid4)

    title: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)

    starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_all_day: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    city: Mapped[str] = mapped_column(String(120), nullable=False, default="Липецк")
    # ── Заведение ──────────────────────────────────────────────
    venue_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType, ForeignKey("venue.id", ondelete="SET NULL"), index=True
    )
    # Как заведение назвал экстрактор. Хранится, даже если в справочнике его
    # нет: по этим строкам находится, каких заведений не хватает, и потом они
    # связываются с venue_id без повторного прогона модели.
    venue_name_raw: Mapped[str | None] = mapped_column(String(300), index=True)

    # Адрес, названный в тексте афиши. Точнее справочника: «Прачечная»
    # в посте идёт с «Заводская площадь, 9, 3 этаж», а в справочнике
    # адрес заведения может быть старый или вообще другой.
    venue_address_raw: Mapped[str | None] = mapped_column(String(300))

    # Текст поста, отредактированный человеком в боте. Если задан — публикуется
    # он, а не сгенерированный из полей. Хранится на событии, а не в Post:
    # правка делается ДО публикации, черновика поста ещё нет.
    post_text_override: Mapped[str | None] = mapped_column(Text)
    category_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType, ForeignKey("category.id", ondelete="SET NULL"), index=True
    )
    # Длительное событие: выставка идёт неделями, фестиваль — несколько дней.
    # Для афиши это другой жанр: длинное нельзя «пропустить в этот вечер»,
    # его показывают отдельной лентой «что идёт сейчас».
    # Считаем по ends_at при записи, чтобы не пересчитывать в каждом запросе.
    is_long: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, index=True
    )

    price_min: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    price_max: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    # «вход свободный», «по предзаказу» — когда цену числом не выразить
    price_note: Mapped[str | None] = mapped_column(String(255))

    source_url: Mapped[str | None] = mapped_column(String(1000))
    #: Где купить билет или записаться. В посте про концерт это полезнее
    #: ссылки на группу: человек хочет билет, а не перечитать пост.
    ticket_url: Mapped[str | None] = mapped_column(String(1000))
    image_url: Mapped[str | None] = mapped_column(String(1000))

    # ── Управление доверием ───────────────────────────────────
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    needs_review: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    # Место названо, но в справочнике его нет: человек решает, добавить ли
    # заведение, а потом нажать «добавить» прямо из бота.
    venue_unlisted: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, index=True
    )

    status: Mapped[EventStatus] = mapped_column(
        Enum(EventStatus, name="event_status"),
        nullable=False,
        default=EventStatus.DRAFT,
        index=True,
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    venue: Mapped["Venue | None"] = relationship(back_populates="events")  # noqa: F821
    category: Mapped["Category | None"] = relationship()  # noqa: F821

    __table_args__ = (
        # Очередь на утверждение в боте: черновики с датой начала
        Index("ix_event_status_starts", "status", "starts_at"),
    )

    def __repr__(self) -> str:
        return f"<Event {self.title[:40]!r} status={self.status.value}>"
