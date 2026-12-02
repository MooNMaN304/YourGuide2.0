"""Source — источник данных + его здоровье.

Здоровье источника хранится в отдельной таблице (SourceHealth), чтобы
не раздувать основную и не гонять UPDATE по ней на каждый опрос.
"""

import enum
import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Enum, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.db.base import Base, TimestampMixin
from src.db.types import UUIDType


class SourceKind(str, enum.Enum):
    """Тип источника определяет, какой коллектор его обслуживает."""

    TELEGRAM = "telegram"
    VK = "vk"
    RSS = "rss"
    HTML = "html"
    API = "api"
    EMAIL = "email"


class SourceHealth(str, enum.Enum):
    """Текущий статус источника. Вычисляется по правилам из PROJECT.md."""

    OK = "ok"
    DEGRADED = "degraded"  # нет успеха > 3 часов
    BROKEN = "broken"  # нет успеха > 24 часов или 3+ провала подряд
    SUSPECT = "suspect"  # отвечает успешно, но 0 записей при норме > 10
    BLOCKED = "blocked"  # капча / 403 / cloudflare


class Source(Base, TimestampMixin):
    __tablename__ = "source"

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=uuid.uuid4)

    kind: Mapped[SourceKind] = mapped_column(
        Enum(SourceKind, name="source_kind"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    # @channel_username для TG, club123 для VK, URL для сайтов
    external_id: Mapped[str | None] = mapped_column(String(255), index=True)
    url: Mapped[str | None] = mapped_column(String(1000))

    # Как часто опрашивать. Не чаще 5 минут — иначе лимиты и деньги.
    poll_interval_min: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)

    # ── Поля здоровья ─────────────────────────────────────────
    health: Mapped[SourceHealth] = mapped_column(
        Enum(SourceHealth, name="source_health"),
        nullable=False,
        default=SourceHealth.OK,
        index=True,
    )
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    consecutive_failures: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Сколько записей пришло в последний раз и какова историческая норма
    last_items_count: Mapped[int | None] = mapped_column(Integer)
    avg_items_per_run: Mapped[float | None] = mapped_column()
    # Когда планировщик опрашивал источник в последний раз (любой исход)
    last_polled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    raw_items: Mapped[list["RawItem"]] = relationship(  # noqa: F821
        back_populates="source", cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:
        return f"<Source {self.kind.value}:{self.name} health={self.health.value}>"
