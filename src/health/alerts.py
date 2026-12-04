"""Алерты в личку админу и дневной отчёт.

Алерт — это сообщение тебе, а не в публичный канал: поломка источника не
интересна читателям, но критична для нас. Правило из PROJECT.md.

Все отправки идут через Telegram Bot API напрямую, без aiogram: планировщик
работает в процессе сбора, а не в процессе бота, и поднимать второго бота
нельзя — два polling на одном токене конфликтуют.
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
from sqlalchemy import func, select

from src.config import settings
from src.db.session import session_scope
from src.logger import get_logger
from src.models import Event, EventStatus, RawItem, Source, SourceActivity, SourceHealth

logger = get_logger(__name__)

TELEGRAM_API = "https://api.telegram.org"


class AlertError(Exception):
    pass


def send_to_admin(text: str, *, silent: bool = False) -> bool:
    """Отправить сообщение админу. False, если не настроено или не удалось.

    Никогда не бросает: планировщик должен продолжать работу, даже если
    Telegram недоступен. Алерт — вспомогательный канал, не критический путь.
    """
    if not settings.BOT_TOKEN or not settings.ADMIN_CHAT_ID:
        logger.warning("Алерт не отправлен: BOT_TOKEN или ADMIN_CHAT_ID не заданы")
        return False

    try:
        response = httpx.post(
            f"{TELEGRAM_API}/bot{settings.BOT_TOKEN}/sendMessage",
            json={
                "chat_id": settings.ADMIN_CHAT_ID,
                "text": text[:4000],
                "disable_notification": silent,
                "disable_web_page_preview": True,
            },
            timeout=20.0,
        )
    except httpx.HTTPError as exc:
        logger.error("Алерт не отправлен (сеть): %s", exc)
        return False

    body = response.json()
    if not body.get("ok"):
        logger.error("Алерт не отправлен: %s %s", body.get("error_code"), body.get("description"))
        return False
    return True


# ── Алерты о здоровье источников ───────────────────────────────
def broken_sources() -> list[Source]:
    """Источники, которые сломались: API не отвечает или блокирует."""
    with session_scope() as db:
        return list(
            db.scalars(
                select(Source).where(
                    Source.health.in_([SourceHealth.BROKEN, SourceHealth.BLOCKED])
                )
            ).all()
        )


def suspect_sources() -> list[Source]:
    """Источники, отвечающие успешно, но с подозрительно пустой выдачей."""
    with session_scope() as db:
        return list(
            db.scalars(
                select(Source).where(
                    Source.health.in_([SourceHealth.SUSPECT, SourceHealth.DEGRADED])
                )
            ).all()
        )


def alert_broken_sources() -> int:
    """Отправить алерт по сломанным источникам. Возвращает количество строк."""
    broken = broken_sources()
    suspect = suspect_sources()
    if not broken and not suspect:
        return 0

    lines = ["⚠️ Проблемы с источниками", ""]
    for src in broken[:15]:
        lines.append(f"🔴 {src.name}: {src.last_error or src.health.value}")
    for src in suspect[:10]:
        lines.append(
            f"🟡 {src.name}: {src.last_items_count or 0} записей "
            f"при норме {src.avg_items_per_run or 0:.0f}"
        )
    if len(broken) + len(suspect) > 25:
        lines.append(f"... и ещё {len(broken) + len(suspect) - 25}")

    send_to_admin("\n".join(lines))
    return len(broken) + len(suspect)


# ── Дневной отчёт ──────────────────────────────────────────────
def build_daily_report(now: datetime | None = None) -> str:
    """Сводка за сутки: собрано, событий, в очереди, расход."""
    now = now or datetime.now(UTC)
    since = now - timedelta(days=1)

    with session_scope() as db:
        raw_total = db.scalar(
            select(func.count()).select_from(RawItem).where(RawItem.fetched_at >= since)
        ) or 0
        cost = db.scalar(
            select(func.coalesce(func.sum(RawItem.cost_usd), 0)).where(
                RawItem.fetched_at >= since
            )
        ) or Decimal(0)

        events_new = db.scalar(
            select(func.count()).select_from(Event).where(Event.created_at >= since)
        ) or 0
        pending = db.scalar(
            select(func.count())
            .select_from(Event)
            .where(
                Event.status == EventStatus.DRAFT,
                Event.starts_at.is_not(None),
                Event.starts_at >= now,
            )
        ) or 0
        published = db.scalar(
            select(func.count())
            .select_from(Event)
            .where(Event.status == EventStatus.PUBLISHED, Event.published_at >= since)
        ) or 0

        active = db.scalar(
            select(func.count())
            .select_from(Source)
            .where(Source.activity == SourceActivity.ACTIVE, Source.is_active.is_(True))
        ) or 0
        dead = db.scalar(
            select(func.count())
            .select_from(Source)
            .where(Source.activity == SourceActivity.DEAD)
        ) or 0

    return (
        f"📊 Сводка за сутки\n\n"
        f"Источников в работе: {active} (мёртвых: {dead})\n"
        f"Собрано постов: {raw_total}\n"
        f"Новых событий: {events_new}\n"
        f"В очереди на публикацию: {pending}\n"
        f"Опубликовано: {published}\n"
        f"Расход на ИИ: ${float(cost):.4f}"
    )


def send_daily_report() -> bool:
    return send_to_admin(build_daily_report(), silent=True)
