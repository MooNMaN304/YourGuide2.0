"""Модели данных YourGuide 2.0.

Импорт всех моделей в одном месте нужен для Alembic: он должен видеть
полный метадата-граф, иначе автогенерация миграций пропустит таблицы.
"""

from src.models.category import Category
from src.models.event import Event, EventStatus
from src.models.event_source import EventSource
from src.models.post import Post, PostStatus
from src.models.raw_item import RawItem, RawItemStatus
from src.models.source import Source, SourceActivity, SourceHealth, SourceKind
from src.models.venue import Venue

__all__ = [
    "Category",
    "Event",
    "EventSource",
    "EventStatus",
    "Post",
    "PostStatus",
    "RawItem",
    "RawItemStatus",
    "Source",
    "SourceActivity",
    "SourceHealth",
    "SourceKind",
    "Venue",
]
