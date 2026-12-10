"""Публикация в Telegram-канал.

Отдельно от бота: бот — про утверждение, публикация — про доставку.
Позже сюда же добавятся VK-сообщество и сайт.
"""

import httpx

from src.config import settings
from src.logger import get_logger

logger = get_logger(__name__)

#: Лимит подписи к картинке в Telegram.
CAPTION_LIMIT = 1024
#: Лимит текстового сообщения.
TEXT_LIMIT = 4096


class PublishError(Exception):
    """Публикация не удалась. Причина видна человеку в боте."""


def _shorten_caption(text: str) -> str:
    """Обрезать подпись до лимита по границе абзаца.

    Резать по символу нельзя: обрывок посреди слова в канале выглядит как
    ошибка вёрстки. Ищем последний перенос строки в пределах лимита.
    """
    if len(text) <= CAPTION_LIMIT:
        return text
    chunk = text[:CAPTION_LIMIT]
    cut = chunk.rfind("\n\n")
    if cut < CAPTION_LIMIT // 2:
        cut = chunk.rfind("\n")
    if cut < CAPTION_LIMIT // 2:
        cut = chunk.rfind(" ")
    return chunk[:cut].rstrip()


def _post(base: str, method: str, payload: dict, timeout: float = 30.0) -> dict:
    """Запрос к Bot API с разбором ответа."""
    try:
        response = httpx.post(f"{base}/{method}", json=payload, timeout=timeout)
    except httpx.HTTPError as exc:
        raise PublishError(f"сеть недоступна: {exc}") from exc
    try:
        return response.json()
    except ValueError as exc:
        raise PublishError(
            f"нечитаемый ответ Telegram: {response.status_code}"
        ) from exc


def _post_file(base: str, method: str, path, fields: dict) -> dict:
    """Отправить файл multipart-запросом (sendPhoto с фото с диска)."""
    import mimetypes

    mime = mimetypes.guess_type(path.name)[0] or "image/jpeg"
    try:
        with path.open("rb") as handle:
            response = httpx.post(
                f"{base}/{method}",
                data={k: str(v) for k, v in fields.items()},
                files={"photo": (path.name, handle, mime)},
                timeout=90.0,
            )
    except httpx.HTTPError as exc:
        raise PublishError(f"сеть недоступна: {exc}") from exc
    try:
        return response.json()
    except ValueError as exc:
        raise PublishError(
            f"нечитаемый ответ Telegram: {response.status_code}"
        ) from exc


def publish_text(
    text: str,
    *,
    channel_id: str | None = None,
    image_url: str | None = None,
) -> int | None:
    """Отправить текст (с картинкой, если есть) в канал.

    Возвращает message_id Telegram. Если картинка не загрузилась,
    публикуем текстом: потерять событие из-за битой афиши нельзя.
    """
    channel = channel_id or settings.PUBLISH_CHANNEL_ID
    if not channel:
        raise PublishError("PUBLISH_CHANNEL_ID не задан в .env")
    if not settings.BOT_TOKEN:
        raise PublishError("BOT_TOKEN не задан в .env")

    base = f"https://api.telegram.org/bot{settings.BOT_TOKEN}"

    if image_url:
        # Локальный файл надёжнее ссылки: Telegram не всегда забирает
        # картинку с чужого CDN (ВК отдаёт 403 на хотлинк), и пост уходил
        # без афиши. Отправляем файлом, если он у нас есть.
        from src.publishing.media import local_path

        local = local_path(image_url)
        if local is not None:
            body = _post_file(base, "sendPhoto", local, {
                "chat_id": channel,
                "caption": _shorten_caption(text),
                "parse_mode": "HTML",
            })
        else:
            body = _post(
                base,
                "sendPhoto",
                {
                    "chat_id": channel,
                    "photo": image_url,
                    "caption": _shorten_caption(text),
                    "parse_mode": "HTML",
                },
                timeout=60.0,
            )
        if not body.get("ok"):
            # Хотлинк с ВК умирает: Telegram может не забрать картинку.
            # Это не повод не опубликовать событие.
            logger.warning(
                "Картинка не принята (%s) — публикуем текстом",
                body.get("description"),
            )
            image_url = None

    if not image_url:
        body = _post(
            base,
            "sendMessage",
            {
                "chat_id": channel,
                "text": text[:TEXT_LIMIT],
                "parse_mode": "HTML",
                "disable_web_page_preview": False,
            },
        )

    if not body.get("ok"):
        # 403 — бот не админ канала; 400 — канал не найден
        raise PublishError(
            f"Telegram отказал: {body.get('error_code')} {body.get('description')}"
        )

    message_id = body.get("result", {}).get("message_id")
    logger.info("Опубликовано в %s, message_id=%s", channel, message_id)
    return message_id
