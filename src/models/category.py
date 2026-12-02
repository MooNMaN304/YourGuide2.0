"""Category — категория события с поддержкой иерархии."""

import uuid

from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.db.base import Base, TimestampMixin
from src.db.types import UUIDType


class Category(Base, TimestampMixin):
    __tablename__ = "category"

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=uuid.uuid4)
    slug: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    # Дерево категорий: Концерты > Рок. Nullable, создаётся до наполнения.
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType, ForeignKey("category.id", ondelete="SET NULL")
    )

    parent: Mapped["Category | None"] = relationship(remote_side=[id], back_populates="children")
    children: Mapped[list["Category"]] = relationship(back_populates="parent")

    def __repr__(self) -> str:
        return f"<Category {self.slug}>"
