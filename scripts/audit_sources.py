"""Аудит живости VK-сообществ: один дешёвый запрос на источник, без LLM.

Для каждого сообщества: взять 1 последний пост (count=1) и посмотреть дату.
Это стоит один вызов API и ноль рублей на токенах. Результат пишется в БД:
activity (active/stale/dead), last_post_at, blocked_reason, reviewed=False.

Запуск:
    python -m scripts.audit_sources              # проверить и обновить БД
    python -m scripts.audit_sources --dry-run    # только показать
"""

import argparse
import sys

import httpx
from sqlalchemy import select

from src.config import settings
from src.db.base import Base
from src.db.session import engine, session_scope
from src.logger import get_logger, setup_logging
from src.models import Source, SourceActivity, SourceKind
from src.pipeline.source_rules import (
    DEAD_SOURCE_DAYS,
    STALE_SOURCE_DAYS,
    assess_source,
    describe_source,
)

logger = get_logger(__name__)

VK_API_URL = "https://api.vk.com/method"
VK_API_VERSION = "5.199"


def newest_post_date(group: str, token: str) -> tuple[str | None, str | None]:
    """Дата самого свежего поста сообщества.

    Возвращает (дата_или_None, ошибка_или_None). Ошибки VK различаем:
    закрытое/удалённое сообщество — это не сбой сети, а факт про источник.
    """
    from datetime import UTC, datetime

    try:
        response = httpx.get(
            f"{VK_API_URL}/wall.get",
            params={"domain": group, "count": 1, "access_token": token, "v": VK_API_VERSION},
            timeout=20.0,
        )
    except httpx.HTTPError as exc:
        return None, f"сеть: {exc}"

    try:
        body = response.json()
    except ValueError:
        return None, f"нечитаемый ответ (HTTP {response.status_code})"

    if "error" in body:
        err = body["error"]
        code = err.get("error_code")
        msg = err.get("error_msg")
        # 15/18 — доступ запрещён/удалено: источник не существует
        if code in (15, 18, 100):
            return None, f"сообщества нет или доступ закрыт (VK {code}: {msg})"
        return None, f"VK {code}: {msg}"

    items = body.get("response", {}).get("items", [])
    if not items or not items[0].get("date"):
        return None, "нет постов"

    stamp = datetime.fromtimestamp(items[0]["date"], tz=UTC).isoformat()
    return stamp, None


def revive(db, screen_name: str) -> bool:
    """Вернуть источник в работу: заведение живо, просто соцсеть сменилась."""
    source = db.scalar(
        select(Source).where(Source.kind == SourceKind.VK, Source.external_id == screen_name)
    )
    if source is None:
        return False
    source.is_active = True
    source.activity = SourceActivity.UNKNOWN
    source.blocked_reason = None
    source.reviewed = True
    return True


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="только показать, не менять БД")
    parser.add_argument("--revive", metavar="SCREEN_NAME", help="вернуть источник в работу")
    parser.add_argument("--report", action="store_true", help="показать источники на проверку")
    args = parser.parse_args()

    setup_logging()
    Base.metadata.create_all(engine)

    token = settings.VK_SERVICE_TOKEN

    if args.revive:
        with session_scope() as db:
            ok = revive(db, args.revive)
        print(f"{args.revive}: {'возвращён в работу' if ok else 'не найден'}")
        return 0 if ok else 1

    if args.report:
        with session_scope() as db:
            rows = db.scalars(
                select(Source)
                .where(Source.activity.in_([SourceActivity.DEAD, SourceActivity.STALE]))
                .order_by(Source.activity, Source.name)
            ).all()
        if not rows:
            print("Источников на проверку нет")
            return 0
        print(f"Источников на проверку: {len(rows)}\n")
        for src in rows:
            flag = "  " if src.reviewed else "? "
            print(f"{flag}{describe_source(src)}")
        print("\n'? ' — автомат решил, человек не смотрел.")
        return 0

    if not token:
        logger.error("VK_SERVICE_TOKEN не задан")
        return 1

    from datetime import datetime

    stats = {"active": 0, "stale": 0, "dead": 0, "error": 0}

    with session_scope() as db:
        sources = db.scalars(
            select(Source).where(Source.kind == SourceKind.VK).order_by(Source.name)
        ).all()

        print(f"\nАудит {len(sources)} VK-сообществ (без LLM, только даты)\n")
        print(f"{'сообщество':<26}{'activity':<10}{'последний пост':<18}причина")
        print("-" * 90)

        for source in sources:
            date_iso, error = newest_post_date(source.external_id, token)

            if error:
                stats["error"] += 1
                if not args.dry_run:
                    source.activity = SourceActivity.DEAD
                    source.blocked_reason = error
                    source.reviewed = False
                    source.is_active = False
                print(f"{source.name:<26}{'ERROR':<10}{'—':<18}{error}")
                continue

            newest = datetime.fromisoformat(date_iso) if date_iso else None
            verdict = assess_source(newest)

            if not args.dry_run:
                source.activity = SourceActivity(verdict.activity)
                source.last_post_at = newest
                source.blocked_reason = (
                    verdict.reason if verdict.activity != "active" else None
                )
                source.reviewed = False
                # Мёртвое сообщество выключаем из опроса — это и есть экономия
                if verdict.activity == "dead":
                    source.is_active = False

            stats[verdict.activity] += 1
            shown = f"{newest:%d.%m.%Y}" if newest else "нет постов"
            print(f"{source.name:<26}{verdict.activity:<10}{shown:<18}{verdict.reason}")

    print("-" * 90)
    print(
        f"Активных: {stats['active']} | медленных: {stats['stale']} | "
        f"мёртвых: {stats['dead']} | ошибок: {stats['error']}"
    )
    if args.dry_run:
        print("(dry-run: БД не изменена)")
    else:
        print(
            f"\nПравила: активен при посте моложе {STALE_SOURCE_DAYS} дней, "
            f"мёртв после {DEAD_SOURCE_DAYS} дней без постов."
        )
        print("Мёртвые выключены (is_active=false) и помечены reviewed=false —")
        print("это значит «автомат решил, нужен взгляд человека».")
        print("Если заведение живо, но пишет в другом месте — верни его:")
        print("    python -m scripts.audit_sources --revive <screen_name>")
    return 0


if __name__ == "__main__":
    sys.exit(main())
