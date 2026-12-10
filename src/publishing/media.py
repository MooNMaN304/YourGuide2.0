"""Хранилище картинок событий на своём сервере.

Telegram не всегда забирает картинку по ссылке на ВК: хотлинк привязан к
сессии, CDN отдаёт 403, и пост уходит без картинки. Надёжнее скачать
афишу при сборе и раздавать со своего сервера.

Место хранения: var/media/<event_id>.jpg, отдаётся nginx по /media/.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import httpx

from src.config import settings
from src.logger import get_logger

logger = get_logger(__name__)

#: Куда складывать. По умолчанию var/media рядом с приложением.
MEDIA_DIR = Path(getattr(settings, "MEDIA_DIR", "var/media"))
#: Публичный адрес, по которому картинки видны Telegram и человеку.
MEDIA_BASE_URL = getattr(settings, "MEDIA_BASE_URL", "") or ""


def _ensure_dir() -> Path:
    MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    return MEDIA_DIR


def download_image(url: str, *, key: str | None = None) -> str | None:
    """Скачать картинку и вернуть публичный URL.

    None — не получилось. Исключений не бросаем: без картинки событие
    публикуется текстом, терять его нельзя.
    """
    if not url:
        return None

    # Имя файла — хеш URL: одна картинка не скачивается дважды.
    digest = hashlib.sha256(url.encode()).hexdigest()[:16]
    directory = _ensure_dir()
    path = directory / f"{key or digest}.jpg"

    if not path.exists():
        try:
            response = httpx.get(url, timeout=60, follow_redirects=True)
            response.raise_for_status()
            content = response.content
        except Exception as exc:  # noqa: BLE001
            logger.warning("Картинка не скачалась (%s): %s", url[:60], exc)
            return None
        if len(content) < 1024:
            logger.warning("Картинка подозрительно мала (%s байт)", len(content))
            return None
        path.write_bytes(content)

    if MEDIA_BASE_URL:
        return f"{MEDIA_BASE_URL.rstrip('/')}/{path.name}"
    # Локальная разработка: file:// Telegram не поймёт, но сервер увидит
    return str(path)


def local_path(public_url: str) -> Path | None:
    """Найти файл по публичному URL — чтобы отправить его в Telegram."""
    if not public_url:
        return None
    candidate = Path(public_url)
    if candidate.exists():
        return candidate
    directory = _ensure_dir()
    guess = directory / Path(public_url).name
    return guess if guess.exists() else None
