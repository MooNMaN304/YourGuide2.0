"""Агент сбора для русского сервера: собирает сайты РФ и отправляет сырьё.

Этот скрипт запускается НА РУССКОМ СЕРВЕРЕ. Он не вызывает модель, не
пишет в базу и ничего не решает — только собирает и отправляет. Вся
умная часть (LLM, дедуп, бот) живёт на основном сервере.

Почему так: сайты вида mega48.ru открываются только изнутри РФ, а
OpenRouter доступен только снаружи. Два сервера нужны не по мощности,
а по доступу к сети.

Запуск на русском сервере:
    python -m scripts.parser_agent --push

Проверка без отправки:
    python -m scripts.parser_agent --dry-run
"""

import argparse
import sys
from datetime import UTC, datetime

import httpx

from src.collectors.rss import RssCollector
from src.config import settings
from src.logger import get_logger, setup_logging
from src.schemas.remote import RemoteBatch, RemoteItem, RemotePush

logger = get_logger(__name__)

# Сайты, доступные только из России. Добавлять сюда — остальное
# (VK, Telegram) одинаково работает с обеих сторон.
RU_SITES: list[dict] = [
    # {"name": "...", "url": "https://.../rss", "kind": "rss"},
]


def collect_rss(site: dict) -> RemoteBatch:
    """Собрать один RSS-источник и завернуть в пакет для отправки."""
    collector = RssCollector(limit=settings.COLLECTOR_FETCH_LIMIT)

    class _Source:
        name = site["name"]
        url = site["url"]
        external_id = site.get("external_id") or site["url"]

    try:
        items = collector.fetch(_Source())
    except Exception as exc:  # noqa: BLE001 — один сайт не должен ронять цикл
        logger.error("%s: сбор не удался: %s", site["name"], exc)
        return RemoteBatch(source_name=site["name"], source_kind=site.get("kind", "rss"),
                           source_url=site["url"], items=[])

    remote_items = [
        RemoteItem(
            text=item.text,
            external_id=item.external_id,
            published_at=item.published_at,
            url=item.url,
            html=item.html,
            payload=item.payload,
        )
        for item in items
        if item.text and item.text.strip()
    ]

    logger.info("%s: собрано %d", site["name"], len(remote_items))
    return RemoteBatch(
        source_name=site["name"],
        source_kind=site.get("kind", "rss"),
        source_url=site["url"],
        items=remote_items,
    )


def push(payload: RemotePush) -> bool:
    """Отправить пакет на основной сервер."""
    if not settings.PARSER_URL:
        logger.error("PARSER_URL не задан — некуда отправлять")
        return False
    if not settings.PARSER_TOKEN:
        logger.error("PARSER_TOKEN не задан — сервер откажет")
        return False

    url = settings.PARSER_URL.rstrip("/") + "/ingest"
    try:
        response = httpx.post(
            url,
            json=payload.model_dump(mode="json"),
            headers={"X-Parser-Token": settings.PARSER_TOKEN},
            timeout=120.0,
        )
    except httpx.HTTPError as exc:
        logger.error("Отправка не удалась: %s", exc)
        return False

    if response.status_code != 200:
        logger.error("Сервер ответил %d: %s", response.status_code, response.text[:300])
        return False

    body = response.json()
    logger.info(
        "Принято %d, дублей %d", body.get("accepted", 0), body.get("duplicates", 0)
    )
    return True


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="собрать, но не отправлять")
    parser.add_argument("--push", action="store_true", help="собрать и отправить")
    args = parser.parse_args()

    setup_logging()

    if not RU_SITES:
        logger.warning(
            "Список RU_SITES пуст: заполни его сайтами, доступными только из РФ "
            "(mega48.ru, liptur.ru, сайты театров)."
        )
        return 0

    batches = [collect_rss(site) for site in RU_SITES]
    payload = RemotePush(batches=batches, sent_at=datetime.now(UTC))
    total = payload.total_items()
    logger.info("Собрано источников: %d, постов: %d", len(batches), total)

    if args.dry_run or not args.push:
        for batch in batches:
            print(f"  {batch.source_name}: {len(batch.items)} постов")
        if not args.push:
            print("\nСухо. Отправить: --push")
        return 0

    return 0 if push(payload) else 1


if __name__ == "__main__":
    sys.exit(main())
