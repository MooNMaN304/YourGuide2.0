"""RSS-коллектор — самый простой и надёжный тип источника.

Для афиш и новостей это лучший вариант: сайты отдают RSS, схема не меняется
годами, HTML не нужен, браузер не нужен.
"""

import feedparser
import httpx
from dateutil import parser as date_parser

from src.collectors.base import CollectedItem, Collector, CollectorError
from src.logger import get_logger

logger = get_logger(__name__)


class RssCollector(Collector):
    kinds = ("rss",)

    def fetch(self, source) -> list[CollectedItem]:
        url = source.url or source.external_id
        if not url:
            raise CollectorError("У RSS-источника не задан url")

        try:
            response = httpx.get(
                url,
                timeout=self.timeout,
                follow_redirects=True,
                headers={"User-Agent": "YourGuide/2.0 (+https://yourguide.local)"},
            )
        except httpx.HTTPError as exc:
            raise CollectorError(f"Сеть недоступна: {exc}") from exc

        if response.status_code in (403, 429):
            raise CollectorError(f"HTTP {response.status_code} — вероятно блокировка", blocked=True)
        response.raise_for_status()

        feed = feedparser.parse(response.content)
        if feed.bozo and not feed.entries:
            # Пустой ответ при битом фиде — главный признак смены схемы
            raise CollectorError(f"Не удалось разобрать фид: {feed.get('bozo_exception')}")

        items: list[CollectedItem] = []
        for entry in feed.entries[: self.limit]:
            text = self._extract_text(entry)
            if not text:
                continue

            published_at = None
            raw_date = entry.get("published") or entry.get("updated")
            if raw_date:
                try:
                    published_at = date_parser.parse(raw_date)
                except (ValueError, OverflowError):
                    logger.debug("Не разобрана дата %r у %s", raw_date, url)

            items.append(
                CollectedItem(
                    text=text,
                    external_id=entry.get("id") or entry.get("link"),
                    published_at=published_at,
                    url=entry.get("link"),
                    html=entry.get("summary"),
                    payload={
                        "title": entry.get("title"),
                        "tags": [t.get("term") for t in entry.get("tags", [])],
                    },
                )
            )

        logger.info("RSS %s: получено %d записей", source.name, len(items))
        return items

    @staticmethod
    def _extract_text(entry) -> str:
        """Заголовок + описание. Без HTML-тегов, но с сохранением текста."""
        title = (entry.get("title") or "").strip()
        summary = (entry.get("summary") or "").strip()
        if summary and len(summary) < 2000:
            return f"{title}\n\n{summary}".strip()
        return title
