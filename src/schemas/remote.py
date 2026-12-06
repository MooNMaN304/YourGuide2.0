"""Контракт передачи сырья между серверами.

Русский сервер собирает посты с сайтов, которые недоступны снаружи РФ
(mega48.ru, liptur.ru, сайты театров). Основной сервер обрабатывает всё:
LLM, дедуп, бот, публикация. Здесь — только формат, которым они
договариваются.

Почему ровно такой формат: дальше по потоку стоит pipeline, который ждёт
CollectedItem. Если сетевая передача отдаёт то же самое, то префильтр,
экстрактор и дедуп менять не нужно — коллектор просто стал удалённым.

Правило: русский сервер НИЧЕГО не обрабатывает. Ни вызовов модели, ни
дедупа. Он собирает и отдаёт. Всё, что требует денег или базы, живёт
на основном сервере.
"""

from datetime import datetime

from pydantic import BaseModel, Field, field_validator


class RemoteItem(BaseModel):
    """Один пост, пришедший с удалённого парсера.

    Поля совпадают с CollectedItem один в один — это осознанно.
    """

    text: str
    external_id: str | None = None
    published_at: datetime | None = None
    url: str | None = None
    html: str | None = None
    payload: dict | None = None

    @field_validator("text")
    @classmethod
    def _not_empty(cls, value: str) -> str:
        """Пустой текст не передаём: он всё равно отсеется, а весит в запросе."""
        if not value or not value.strip():
            raise ValueError("пустой текст")
        return value


class RemoteBatch(BaseModel):
    """Пачка постов одного источника.

    Источник идентифицируется по name + kind: основной сервер сам найдёт
    или создаст Source. Передавать внутренний id нельзя — базы разные.
    """

    source_name: str = Field(description="Название источника, как в справочнике")
    source_kind: str = Field(description="rss | html | api | vk")
    source_url: str | None = None
    items: list[RemoteItem] = Field(default_factory=list)

    @field_validator("source_kind")
    @classmethod
    def _known_kind(cls, value: str) -> str:
        allowed = {"telegram", "vk", "rss", "html", "api", "email"}
        if value not in allowed:
            raise ValueError(f"неизвестный тип источника: {value}")
        return value


class RemotePush(BaseModel):
    """Тело запроса от парсера: несколько источников разом.

    Один запрос на цикл: меньше соединений, и основной сервер может
    принять всё атомарно.
    """

    batches: list[RemoteBatch] = Field(default_factory=list)
    sent_at: datetime | None = None

    def total_items(self) -> int:
        return sum(len(b.items) for b in self.batches)


class RemoteAck(BaseModel):
    """Ответ основного сервера: сколько принято.

    Парсер по этому ответу понимает, дошло ли всё. Если accepted меньше
    переданного — можно повторить, дедуп по content_hash не даст дублей.
    """

    accepted: int
    duplicates: int = 0
    skipped: int = 0
