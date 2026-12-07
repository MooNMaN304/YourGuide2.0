"""Коллектор сообществ VK.

Работает через сервисный ключ приложения (`VK_SERVICE_TOKEN`) — аккаунт
пользователя не нужен, читаем только открытые сообщества через wall.get.

Почему не парсим HTML vk.ru: страница отдаёт разметку только после JS,
в ней нет гарантированных полей (дата, вложения, текст). API стабильнее
и уже отдаёт готовый список вложений — по нему определяем посты-афиши.
"""

from datetime import UTC, datetime, timedelta

import httpx
from dateutil import parser as date_parser

from src.collectors.base import CollectedItem, Collector, CollectorError
from src.config import settings
from src.logger import get_logger

logger = get_logger(__name__)

VK_API_VERSION = "5.199"
VK_API_URL = "https://api.vk.com/method"

# Типы вложений, которые считаем «картинкой поста»
IMAGE_ATTACHMENTS = {"photo", "doc", "sticker", "graffiti"}


class VKCollector(Collector):
    kinds = ("vk",)

    #: Лимит сообществ/сообщений одного запроса (максимум VK — 100)
    def __init__(self, *, limit: int = 20, timeout: float = 30.0,
                 token: str | None = None, max_age_days: int = 30) -> None:
        super().__init__(limit=limit, timeout=timeout)
        self.token = token or settings.VK_SERVICE_TOKEN
        # Посты старше этого срока не отдаём дальше: живое сообщество пишет
        # чаще, поэтому старьё в выборке означает заброшенный паблик.
        # Экономит оплату LLM — в PROJECT.md это «фильтр до токенов».
        self.max_age_days = max_age_days

    def fetch(self, source) -> list[CollectedItem]:
        """source.external_id — screen_name сообщества ('coffeeway') или club123."""
        group = source.external_id
        if not group:
            raise CollectorError("У VK-источника не задан external_id (screen_name группы)")

        if not self.token:
            raise CollectorError(
                "VK_SERVICE_TOKEN не задан — создай Standalone-приложение в VK и положи "
                "сервисный ключ в .env",
                blocked=False,
            )

        data = self._call(
            "wall.get",
            {
                "domain": group,
                "count": self.limit,
                "filter": "owner",  # только посты самого сообщества
                "extended": "0",
            },
        )
        posts = data.get("items", [])

        cutoff = datetime.now(UTC) - timedelta(days=self.max_age_days)
        stale = 0

        items: list[CollectedItem] = []
        for post in posts:
            published = (
                datetime.fromtimestamp(post["date"], tz=UTC) if post.get("date") else None
            )
            # Старый пост не оплачиваем: афиша из него уже неактуальна,
            # а в заброшенном паблике это единственное, что есть.
            if published is not None and published < cutoff:
                stale += 1
                continue

            text = (post.get("text") or "").strip()
            images = self._image_urls(post)

            # Пост без текста, но с картинкой — типичная афиша. Такой элемент
            # обязательно пропускаем дальше: это повод посмотреть изображение.
            if not text and not images:
                continue

            items.append(
                CollectedItem(
                    text=text or "[пост без текста — только изображение]",
                    external_id=str(post.get("id")),
                    published_at=published,
                    url=f"https://vk.com/wall{post.get('owner_id')}_{post.get('id')}",
                    payload={
                        "owner_id": post.get("owner_id"),
                        "views": post.get("views", {}).get("count") if isinstance(
                            post.get("views"), dict
                        ) else None,
                        "likes": post.get("likes", {}).get("count") if isinstance(
                            post.get("likes"), dict
                        ) else None,
                        "has_images": bool(images),
                        "image_only": bool(images) and not text,
                        "images": images,
                        "is_pinned": post.get("is_pinned") == 1,
                    },
                )
            )

        if stale:
            logger.info(
                "%s: %d постов старше %d дней пропущено (сообщество заброшено?)",
                source.name, stale, self.max_age_days,
            )
        logger.info(
            "VK %s: получено %d записей (картинок-only: %d)",
            source.name,
            len(items),
            sum(1 for i in items if i.payload and i.payload.get("has_images") and not i.text.startswith("[пост без")),
        )
        return items

    def _call(self, method: str, params: dict) -> dict:
        try:
            response = httpx.get(
                f"{VK_API_URL}/{method}",
                params={**params, "access_token": self.token, "v": VK_API_VERSION},
                timeout=self.timeout,
            )
        except httpx.HTTPError as exc:
            raise CollectorError(f"VK: сеть недоступна: {exc}") from exc

        if response.status_code in (403, 429):
            raise CollectorError(
                f"VK: HTTP {response.status_code} — вероятно блокировка или лимит",
                blocked=True,
            )
        response.raise_for_status()

        body = response.json()
        # VK возвращает ошибки в 200-ответе
        if "error" in body:
            err = body["error"]
            code = err.get("error_code")
            # Блокировать источник по вине токена нельзя: токен один на все
            # 32 источника, и если он битый, «заблокированными» станут все —
            # включая живые паблики. Проблема токена видна по алерту, а
            # источник должен остаться рабочим, как только токен починят.
            # 6 (лимит) и 9 (flood) — тоже временные, не про источник.
            blocked = code in (15, 18)  # 15 — доступ закрыт, 18 — удалено
            raise CollectorError(
                f"VK API ошибка {code}: {err.get('error_msg')}",
                blocked=blocked,
                token_problem=code in (5, 6, 9),
            )
        return body.get("response", {})

    @staticmethod
    def _image_urls(post: dict) -> list[str]:
        """Достать ссылки на картинки из вложений поста (максимальный размер)."""
        urls: list[str] = []
        for att in post.get("attachments", []):
            kind = att.get("type")
            if kind not in IMAGE_ATTACHMENTS:
                continue
            if kind == "photo":
                sizes = att.get("photo", {}).get("sizes", [])
                if sizes:
                    best = max(sizes, key=lambda s: s.get("width", 0) * s.get("height", 0))
                    if best.get("url"):
                        urls.append(best["url"])
            elif kind == "doc":
                doc = att.get("doc", {})
                preview = doc.get("preview", {}).get("photo", {}).get("sizes", [])
                if preview:
                    best = max(preview, key=lambda s: s.get("width", 0) * s.get("height", 0))
                    if best.get("url"):
                        urls.append(best["url"])
        return urls
