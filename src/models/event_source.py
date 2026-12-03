"""event_sources — связь «событие ↔ сырьё, из которого оно получено».

Нужна для двух вещей:
1. Доказательство дедупликации: одно событие из трёх постов = 1 Event + 3 связи.
2. Трассировка: по событию видно, откуда оно пришло и сколько источников его
   подтвердили.

Таблица ассоциативная, своей логики не имеет.
"""

from sqlalchemy import ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base
from src.db.types import UUIDType


class EventSource(Base):
    __tablename__ = "event_sources"

    event_id: Mapped[object] = mapped_column(
        UUIDType,
        ForeignKey("event.id", ondelete="CASCADE"),
        primary_key=True,
    )
    raw_item_id: Mapped[object] = mapped_column(
        UUIDType,
        ForeignKey("raw_item.id", ondelete="CASCADE"),
        primary_key=True,
    )
