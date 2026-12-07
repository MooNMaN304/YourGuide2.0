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
    DEAD = "dead"  # сообщество заброшено: нет постов за N дней
    UNKNOWN = "unknown"  # ещё не проверяли


class SourceActivity(str, enum.Enum):
    """Живо ли сообщество по факту постов, а не по ответу API.

    Отдельно от health: health — «API отвечает», activity — «есть ли что
    публиковать». Мёртвый паблик отвечает 200 и отдаёт посты 2020 года,
    то есть по health он ok, а по смыслу — мусор.
    """

    ACTIVE = "active"  # есть посты внутри окна свежести
    STALE = "stale"  # посты есть, но только старые — не берём
    DEAD = "dead"  # вообще нет постов или всё сильно древнее
    UNKNOWN = "unknown"  # ещё не проверяли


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

    # ── Живость и блокировка ──────────────────────────────────
    # activity — про смысл (есть ли свежие посты), health — про доступность.
    activity: Mapped[SourceActivity] = mapped_column(
        Enum(SourceActivity, name="source_activity"),
        nullable=False,
        default=SourceActivity.UNKNOWN,
        index=True,
    )
    # Дата самого свежего поста, которую видел коллектор. Главный признак
    # заброшенности: у мёртвого паблика она не двигается месяцами.
    last_post_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Почему источник не берём. Видно человеку при повторном добавлении.
    blocked_reason: Mapped[str | None] = mapped_column(String(500))
    # Проверено ли вручную: DEAD ставится автоматикой, но человек может
    # подтвердить или опровергнуть. reviewed=False — «автомат, нужен взгляд».
    reviewed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    raw_items: Mapped[list["RawItem"]] = relationship(  # noqa: F821
        back_populates="source", cascade="all, delete-orphan"
    )

    @property
    def is_usable(self) -> bool:
        """Стоит ли вообще тратить на источник деньги и время.

        UNKNOWN пробуем: живость ещё не проверена, и узнать её можно только
        одним способом — сходить в VK. Если требовать ACTIVE, неисследованный
        источник никогда не станет ACTIVE, потому что в работу не пойдёт.
        Потратить один запрос на проверку дешевле, чем потерять живой паблик.
        """
        return (
            self.is_active
            and self.activity in (SourceActivity.ACTIVE, SourceActivity.UNKNOWN)
            and self.health != SourceHealth.BLOCKED
        )

    def __repr__(self) -> str:
        return (
            f"<Source {self.kind.value}:{self.name} "
            f"health={self.health.value} activity={self.activity.value}>"
        )
