"""Чтение афиши с картинки, когда дата есть только на ней.

Живые данные: у пабликов-афиш дата часто только на картинке — в тексте
поста её нет, и событие уходило в «без даты». Человек такую афишу читает
глазами, модель тоже может.

Цена (проверено): картинка 1080×1350 стоит $0.0018 у claude-haiku,
сжатая до 768 px — $0.00125. Ниже 768 px модель начинает выдумывать
мелкий текст: 512 px дал «Октябрьская, 18» вместо «П. Осипенко, 18»,
256 px — несуществующий «Сакко и Ванцетти, 48». Экономия копеек
не стоит выдуманного адреса.
"""

from __future__ import annotations

import base64
import io
from dataclasses import dataclass
from datetime import datetime

import httpx
from pydantic import BaseModel, Field

from src.config import settings
from src.logger import get_logger

logger = get_logger(__name__)

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"

#: Модель, которая реально читает текст с афиш (qwen3-flash возвращает пусто).
VISION_MODEL = "anthropic/claude-haiku-4.5"
#: Длинная сторона картинки после сжатия.
#: Проверено на афише с мелким адресом (905×1280):
#:   256px -> «Сакко и Ванцетти, 48» (выдумала), 512px -> «Октябрьская, 18»
#:   (спутала с реальной улицей), 768px и выше -> «П. Осипенко, 18» верно.
#: Экономия в $0.0005 не стоит выдуманного адреса: человек уедет не туда.
VISION_IMAGE_SIZE = 768

PROMPT = (
    "На картинке афиша мероприятия. Верни JSON: "
    "is_poster (true, если это афиша события с датой), "
    "title (название события), "
    "starts_at (дата и время начала в ISO 8601. Сегодня 10 декабря 2026 — "
    "год определяй по этому: если на афише месяц ещё впереди, это 2026, "
    "если уже прошёл (январь-май) — 2027. НЕ ставь прошедшую дату: "
    "афиша с прошедшей датой не вывешивается. Если время не указано — 00:00), "
    "ends_at (дата конца, если указан период), "
    "venue_name (место), address (адрес), "
    "price_min (число, если указана цена). "
    "Если на картинке не афиша или даты нет — is_poster=false и остальное null. "
    "Не выдумывай: чего нет на картинке, того нет в ответе."
)


class PosterReading(BaseModel):
    """Что прочитали с афиши."""

    is_poster: bool = Field(default=False)
    title: str | None = None
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    venue_name: str | None = None
    address: str | None = None
    price_min: float | None = None


@dataclass
class VisionResult:
    reading: PosterReading
    cost_usd: float


def _plausible(moment: datetime | None) -> bool:
    """Дата не в прошлом — иначе модель прочитала чужую/старую афишу.

    Проверено: «ВЕРЕСК» с летнего фестиваля модель прочитала как 11 июня
    2026 — событие, которое давно прошло. Прошедшая афиша в ленте хуже,
    чем событие без даты.
    """
    if moment is None:
        return False
    now = datetime.now(moment.tzinfo) if moment.tzinfo else datetime.now()
    return moment >= now.replace(hour=0, minute=0, second=0, microsecond=0)


def _compress(image_bytes: bytes, size: int = VISION_IMAGE_SIZE) -> bytes:
    """Сжать картинку до разумного размера: платим за пиксели."""
    try:
        from PIL import Image
    except ImportError:  # без PIL отдаём как есть — дороже, но работает
        return image_bytes

    image = Image.open(io.BytesIO(image_bytes))
    image.thumbnail((size, size * 2))
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, format="JPEG", quality=80)
    return buffer.getvalue()


def read_poster(image_url: str, *, timeout: float = 60) -> VisionResult | None:
    """Прочитать афишу по ссылке на картинку.

    None — не получилось (сеть, модель, ошибка схемы). Исключений наружу
    не бросаем: vision — вспомогательный шаг, сбор из-за него падать не должен.
    """
    try:
        image = httpx.get(image_url, timeout=timeout, follow_redirects=True)
        image.raise_for_status()
        data = base64.b64encode(_compress(image.content)).decode()
    except Exception as exc:  # noqa: BLE001
        logger.warning("Афиша не скачалась (%s): %s", image_url[:60], exc)
        return None

    try:
        response = httpx.post(
            OPENROUTER_URL,
            headers={"Authorization": f"Bearer {settings.OPENROUTER_API_KEY}"},
            json={
                "model": VISION_MODEL,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": PROMPT},
                            {
                                "type": "image_url",
                                "image_url": {"url": f"data:image/jpeg;base64,{data}"},
                            },
                        ],
                    }
                ],
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {
                        "name": "poster",
                        "strict": True,
                        "schema": PosterReading.model_json_schema(),
                    },
                },
                "max_tokens": 500,
            },
            timeout=timeout,
        )
        body = response.json()
    except Exception as exc:  # noqa: BLE001
        logger.warning("Vision-запрос не удался: %s", exc)
        return None

    if "error" in body:
        logger.warning("Vision-модель вернула ошибку: %s", body["error"].get("message"))
        return None

    try:
        content = body["choices"][0]["message"]["content"]
        reading = PosterReading.model_validate_json(content)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Ответ vision не по схеме: %s", exc)
        return None

    cost = float(body.get("usage", {}).get("cost") or 0.0)
    if reading.is_poster and reading.starts_at is not None:
        if not _plausible(reading.starts_at):
            logger.info(
                "Афиша с прошедшей датой (%s) — не берём", reading.starts_at
            )
            reading = reading.model_copy(update={"is_poster": False})
    return VisionResult(reading=reading, cost_usd=cost)


def fill_missing_date(items) -> tuple[int, float]:
    """Дополнить датой события, где её нет, читая картинки постов.

    items — список RawItem. Возвращает (сколько дополнили, стоимость).
    """
    filled = 0
    total_cost = 0.0
    for item in items:
        images = (item.raw_payload or {}).get("images") or []
        if not images:
            continue
        for url in images[:3]:
            result = read_poster(url)
            if result is None:
                continue
            total_cost += result.cost_usd
            if result.reading.is_poster and result.reading.starts_at is not None:
                logger.info(
                    "%s: с афиши прочитано «%s», %s",
                    item.external_id,
                    (result.reading.title or "")[:40],
                    result.reading.starts_at,
                )
                filled += 1
                break
    return filled, total_cost
