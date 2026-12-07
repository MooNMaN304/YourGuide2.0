"""Базовый интерфейс коллектора.

Раньше в проекте каждый парсер был отдельным классом с своей логикой работы
с БД. Здесь наоборот: коллектор ничего не знает о БД, он возвращает данные,
а сохранением занимается отдельный слой. Благодаря этому коллектор можно
тестировать без базы.
"""

import hashlib
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime

# Что считаем «шумом» уже на этапе сбора — до всякой оплаты токенов
_WHITESPACE = re.compile(r"\s+")


@dataclass(slots=True)
class CollectedItem:
    """Одна сырьевая запись, приведённая к общему виду."""

    text: str
    external_id: str | None = None
    published_at: datetime | None = None
    url: str | None = None
    html: str | None = None
    payload: dict | None = field(default=None)

    def content_hash(self) -> str:
        """Ключ дедупликации. Считается по нормализованному тексту + url.

        Нормализация важна: источник может отдавать пост с разным количеством
        пробелов/переводов строк, а это одно и то же событие.
        """
        normalized = _WHITESPACE.sub(" ", self.text).strip().lower()
        basis = f"{normalized}|{self.url or ''}"
        return hashlib.sha256(basis.encode("utf-8")).hexdigest()


class CollectorError(Exception):
    """Ошибка сбора. Тип ошибки важен для классификации здоровья источника."""

    def __init__(
        self, message: str, *, blocked: bool = False, token_problem: bool = False
    ) -> None:
        super().__init__(message)
        # blocked=True означает капчу/403 — источник надо показать человеку,
        # автоповтор бессмысленен.
        self.blocked = blocked
        # token_problem=True — виноват общий ключ API, а не сам источник.
        # Такой источник нельзя помечать мёртвым: он оживёт вместе с ключом.
        self.token_problem = token_problem


class Collector(ABC):
    """Абстрактный коллектор. Наследники реализуют только fetch()."""

    #: Какие SourceKind обслуживает этот коллектор
    kinds: tuple[str, ...] = ()

    def __init__(self, *, limit: int = 20, timeout: float = 30.0) -> None:
        self.limit = limit
        self.timeout = timeout

    @abstractmethod
    def fetch(self, source) -> list[CollectedItem]:
        """Собрать записи с источника. source — ORM-объект Source."""
        raise NotImplementedError

    def _detect_block(self, body: str) -> bool:
        """Признаки блокировки в ответе — общий код для всех коллекторов."""
        markers = ("captcha", "cloudflare", "access denied", "доступ ограничен")
        lowered = body.lower()
        return any(marker in lowered for marker in markers)
