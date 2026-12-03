"""Публикация в Telegram-канал.

Отдельно от бота: бот — про утверждение, публикация — про доставку.
Позже сюда же добавятся VK-сообщество и сайт.
"""

import httpx

from src.config import settings
from src.logger import get_logger

logger = get_logger(__name__)


class PublishError(Exception):
    """Публикация не удалась. Причина видна человеку в боте."""


def publish_text(
    text: str,
    *,
    channel_id: str | None = None,
    image_url: str | None = None,
) -> int | None:
    """Отправить текст в канал. Возвращает message_id Telegram."""
    channel = channel_id or settings.PUBLISH_CHANNEL_ID
    if not channel:
        raise PublishError("PUBLISH_CHANNEL_ID не задан в .env")
    if not settings.BOT_TOKEN:
        raise PublishError("BOT_TOKEN не задан в .env")

    base = f"https://api.telegram.org/bot{settings.BOT_TOKEN}"

    try:
        if image_url:
            response = httpx.post(
                f"{base}/sendPhoto",
                json={"chat_id": channel, "photo": image_url, "caption": text[:1024]},
                timeout=60.0,
            )
        else:
            response = httpx.post(
                f"{base}/sendMessage",
                json={
                    "chat_id": channel,
                    "text": text,
                    "disable_web_page_preview": False,
                },
                timeout=30.0,
            )
    except httpx.HTTPError as exc:
        raise PublishError(f"сеть недоступна: {exc}") from exc

    try:
        body = response.json()
    except ValueError as exc:
        raise PublishError(f"нечитаемый ответ Telegram: {response.status_code}") from exc

    if not body.get("ok"):
        # 403 — бот не админ канала; 400 — канал не найден
        raise PublishError(
            f"Telegram отказал: {body.get('error_code')} {body.get('description')}"
        )

    message_id = body.get("result", {}).get("message_id")
    logger.info("Опубликовано в %s, message_id=%s", channel, message_id)
    return message_id
