"""Пакеты публикаций и каналы — Этап 2, минимальная версия.

Post — черновик текста, Channel — куда публикуем. Связь many-to-many через
post_channels появится, когда каналов станет больше одного. Сейчас Post
хранит текст и статус, а место публикации берётся из настроек.
"""

import enum
import uuid
from datetime import datetime

from sqlalchemy import DateTime, Enum, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.db.base import Base, TimestampMixin
from src.db.types import UUIDType


class PostStatus(str, enum.Enum):
    DRAFT = "draft"
    APPROVED = "approved"
    PUBLISHED = "published"
    REJECTED = "rejected"


class Post(Base, TimestampMixin):
    """Черновик публикации. Текст можно править, пока не опубликован."""

    __tablename__ = "post"

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=uuid.uuid4)
    event_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType, ForeignKey("event.id", ondelete="CASCADE"), nullable=False, index=True
    )

    text: Mapped[str] = mapped_column(Text, nullable=False)
    image_url: Mapped[str | None] = mapped_column(String(1000))

    status: Mapped[PostStatus] = mapped_column(
        Enum(PostStatus, name="post_status"), nullable=False, default=PostStatus.DRAFT, index=True
    )
    created_by: Mapped[str] = mapped_column(String(20), nullable=False, default="agent")

    # id сообщения в Telegram — чтобы потом можно было найти/удалить пост
    external_post_id: Mapped[str | None] = mapped_column(String(100))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    event: Mapped["Event"] = relationship()  # noqa: F821

    def __repr__(self) -> str:
        return f"<Post {self.id} status={self.status.value}>"
