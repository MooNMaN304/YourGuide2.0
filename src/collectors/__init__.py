"""Коллекторы — сбор сырья по источникам.

Коллектор НЕ использует ИИ. Его единственная задача:
«дай последние N записей с источника в стандартном виде».

Контракт: каждый коллектор возвращает list[CollectedItem].
"""

from src.collectors.base import CollectedItem, Collector, CollectorError
from src.collectors.rss import RssCollector

__all__ = ["CollectedItem", "Collector", "CollectorError", "RssCollector"]
