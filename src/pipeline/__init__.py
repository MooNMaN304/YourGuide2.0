"""Пайплайн обработки: префильтр → экстрактор → запись в БД."""

from src.pipeline.prefilter import PrefilterResult, prefilter
from src.pipeline.store import store_collected

__all__ = ["PrefilterResult", "prefilter", "store_collected"]
