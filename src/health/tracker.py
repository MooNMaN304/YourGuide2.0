"""Трекер здоровья источников.

Главная защита от тихих поломок. Самая опасная ситуация — источник отвечает
200 OK, но присылает 0 записей: выглядит как успех, а на деле сменилась вёрстка.
Поэтому мы сравниваем количество записей с исторической нормой.
"""

from datetime import UTC, datetime, timedelta

from src.logger import get_logger
from src.models import Source, SourceHealth

logger = get_logger(__name__)

DEGRADED_AFTER = timedelta(hours=3)
BROKEN_AFTER = timedelta(hours=24)
BROKEN_FAILURES = 3
# Норма, ниже которой «0 записей» считается нормальным (источник реально тихий)
TRUSTED_AVG_FLOOR = 10


def record_success(source: Source, items_count: int, now: datetime | None = None) -> None:
    """Отметить удачный опрос и пересчитать статус."""
    now = now or datetime.now(UTC)
    source.last_success_at = now
    source.last_polled_at = now
    source.consecutive_failures = 0
    source.last_items_count = items_count

    # Скользящее среднее с весом 0.3 — быстро реагирует, но не скачет от выброса
    if source.avg_items_per_run is None:
        source.avg_items_per_run = float(items_count)
    else:
        source.avg_items_per_run = source.avg_items_per_run * 0.7 + items_count * 0.3

    if items_count == 0 and (source.avg_items_per_run or 0) > TRUSTED_AVG_FLOOR:
        source.health = SourceHealth.SUSPECT
        logger.warning("%s: 0 записей при норме %.1f — подозрение на смену схемы",
                       source.name, source.avg_items_per_run)
    else:
        source.health = SourceHealth.OK


def record_failure(
    source: Source,
    error: str,
    *,
    blocked: bool = False,
    token_problem: bool = False,
    now: datetime | None = None,
) -> bool:
    """Отметить провал. Возвращает True, если надо слать алерт человеку."""
    now = now or datetime.now(UTC)
    source.last_polled_at = now
    source.last_error_at = now
    source.last_error = error[:2000]
    source.consecutive_failures = (source.consecutive_failures or 0) + 1

    previous_health = source.health

    if token_problem:
        # Ключ один на все источники. Если он сломан, «заблокированными»
        # стали бы все сразу, и после починки ключа возвращать их вручную.
        # Ставим DEGRADED: видно в отчёте, но источник остаётся рабочим.
        source.health = SourceHealth.DEGRADED
    elif blocked:
        source.health = SourceHealth.BLOCKED
    elif source.consecutive_failures >= BROKEN_FAILURES:
        source.health = SourceHealth.BROKEN
    elif source.last_success_at and now - source.last_success_at > DEGRADED_AFTER:
        source.health = SourceHealth.DEGRADED
    elif source.last_success_at is None:
        # Ни одного успеха ещё не было — это новый источник, не паникуем
        source.health = SourceHealth.DEGRADED
    else:
        source.health = SourceHealth.DEGRADED

    logger.warning(
        "%s: сбой %d подряд, статус %s → %s",
        source.name,
        source.consecutive_failures,
        previous_health.value,
        source.health.value,
    )

    # Алерт шлём только при ухудшении — иначе будем получать его каждый цикл
    return source.health in (SourceHealth.BROKEN, SourceHealth.BLOCKED) and (
        previous_health not in (SourceHealth.BROKEN, SourceHealth.BLOCKED)
    )


def needs_alert(source: Source, now: datetime | None = None) -> bool:
    """Проверка по времени: источник молчал слишком долго."""
    now = now or datetime.now(UTC)
    if not source.last_success_at:
        return True
    return now - source.last_success_at > BROKEN_AFTER
