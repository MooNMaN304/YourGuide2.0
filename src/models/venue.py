"""Venue — заведение: кинотеатр, клуб, театр, площадка."""

import uuid

from sqlalchemy import Float, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.db.base import Base, TimestampMixin
from src.db.types import UUIDType


class Venue(Base, TimestampMixin):
    __tablename__ = "venue"

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    address: Mapped[str | None] = mapped_column(String(500))
    city: Mapped[str] = mapped_column(String(120), nullable=False, default="Липецк")
    # Координаты — понадобятся для сайта и карты. Nullable до геокодинга.
    lat: Mapped[float | None] = mapped_column(Float)
    lon: Mapped[float | None] = mapped_column(Float)
    url: Mapped[str | None] = mapped_column(String(1000))
    phone: Mapped[str | None] = mapped_column(String(50))

    # ── Ссылки на соцсети ──────────────────────────────────────
    # Нужны, чтобы из карточки заведения автоматически создавать источники
    # (Source.external_id = screen_name / channel username). Храним «чистый»
    # идентификатор без домена, чтобы одинаково работало для vk.ru и m.vk.ru.
    vk_screen_name: Mapped[str | None] = mapped_column(String(100), index=True)
    tg_username: Mapped[str | None] = mapped_column(String(100), index=True)

    # Другие написания того же места через «|»: «Концерт Холл Мегаполис|
    # Мегаполис|Концерт Холл». Модель видит афиши в разных пабликах и пишет
    # место по-разному; без алиасов одно заведение превращается в пять
    # «новых». Храним строкой, а не JSON: SQLite не умеет массивов, а
    # разбирать «|» дешевле, чем возиться с сериализацией.
    aliases: Mapped[str | None] = mapped_column(String(1000))

    events: Mapped[list["Event"]] = relationship(back_populates="venue")  # noqa: F821

    __table_args__ = (
        # Защита от размножения «Кинотеатр Октябрь» / «кинотеатр октябрь»
        # Регистрозависимо на уровне БД, нормализацию делаем в приложении.
        UniqueConstraint("name", "city", name="uq_venue_name_city"),
    )

    def __repr__(self) -> str:
        return f"<Venue {self.name}>"
