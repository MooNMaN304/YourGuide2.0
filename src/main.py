"""Точка входа: планировщик сбора, обслуживания и алертов.

Задача этапа 3 из PROJECT.md: система работает сама, человек только
утверждает. Поэтому здесь нет ручных прогонов — есть расписание.

Что крутится:
- сбор VK каждые COLLECT_INTERVAL_MIN минут (все живые источники)
- алерты о сломанных источниках через 5 минут после каждого часа
- обслуживание афиши (прошедшие -> expired) каждые 6 часов
- аудит живости источников в 04:30
- дневной отчёт в личку в 21:00

Почему APScheduler в процессе, а не Celery: один сервер, одна задача,
минимум зависимостей — см. «Отложено осознанно» в PROJECT.md.

Запуск:
    python -m src.main              # планировщик в фоне
    python -m src.main --once       # один сбор сейчас и выход
    python -m src.main --report     # показать отчёт, не отправляя
"""

import argparse
import sys

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy import select, text

from src.config import settings
from src.db.session import session_scope
from src.logger import get_logger, setup_logging
from src.models import Source, SourceKind

logger = get_logger(__name__)


# ── Проверки на старте ─────────────────────────────────────────
def check_db() -> bool:
    try:
        with session_scope() as db:
            db.execute(text("SELECT 1"))
        logger.info("БД: соединение установлено")
        return True
    except Exception as exc:  # noqa: BLE001 — на старте нужен любой исход
        logger.error("БД недоступна: %s", exc)
        logger.error("Проверь DATABASE_URL в .env")
        return False


def list_sources() -> None:
    with session_scope() as db:
        sources = db.scalars(select(Source).where(Source.kind == SourceKind.VK)).all()
        usable = [s for s in sources if s.is_usable]
        logger.info(
            "VK-источников: %d, в работе: %d, не берём: %d",
            len(sources),
            len(usable),
            len(sources) - len(usable),
        )


# ── Задачи ────────────────────────────────────────────────────
def job_collect() -> None:
    """Сбор новых постов и событий. Главная задача."""
    from scripts.run_vk_cycle import main as run_cycle

    logger.info("=== Задача: сбор VK")
    from src.health.alerts import send_to_admin

    try:
        run_cycle()
    except SystemExit:
        pass
    except Exception as exc:  # noqa: BLE001 — одна задача не должна ронять планировщик
        logger.exception("Сбор упал: %s", exc)
        send_to_admin(f"🔴 Сбор упал с ошибкой:\n{type(exc).__name__}: {exc}")


def job_maintain() -> None:
    """Прошедшие события -> expired, «без даты» -> на проверку."""
    from scripts.maintain_events import main as maintain

    logger.info("=== Задача: обслуживание афиши")
    try:
        maintain()
    except Exception as exc:  # noqa: BLE001
        logger.exception("Обслуживание упало: %s", exc)


def job_audit() -> None:
    """Проверка живости источников: посты за 90 дней или мёртв."""
    from scripts.audit_sources import main as audit

    logger.info("=== Задача: аудит источников")
    try:
        audit()
    except Exception as exc:  # noqa: BLE001
        logger.exception("Аудит упал: %s", exc)


def job_alerts() -> None:
    """Алерт о сломанных источниках в личку."""
    from src.health.alerts import alert_broken_sources

    logger.info("=== Задача: алерты о здоровье источников")
    try:
        count = alert_broken_sources()
        if count:
            logger.warning("Источников с проблемами: %d", count)
    except Exception as exc:  # noqa: BLE001
        logger.exception("Алерт упал: %s", exc)


def job_daily_report() -> None:
    from src.health.alerts import send_daily_report

    logger.info("=== Задача: дневной отчёт")
    try:
        send_daily_report()
    except Exception as exc:  # noqa: BLE001
        logger.exception("Отчёт упал: %s", exc)


# ── Запуск ────────────────────────────────────────────────────
def build_scheduler() -> BlockingScheduler:
    scheduler = BlockingScheduler(timezone="Europe/Moscow")

    # Днём — раз в час: афиши выходят в рабочее время, и пост должен попасть
    # в бота быстро. Ночью (0-7) — раз в 4 часа: в Липецке в это время никто
    # не постит, а пустой запрос к VK всё равно занимает квоту API.
    # С 8:00 до 23:59 — каждый час; в 0:00, 4:00 — проверка ночных постов.
    scheduler.add_job(
        job_collect,
        CronTrigger(minute=0, hour="8-23"),
        id="collect_day",
        max_instances=1,  # второй сбор не стартует, пока идёт первый
        coalesce=True,  # пропущенные запуски не копятся в очередь
        misfire_grace_time=600,
    )
    scheduler.add_job(
        job_collect,
        CronTrigger(minute=0, hour="0,4"),
        id="collect_night",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=1800,
    )

    scheduler.add_job(
        job_alerts,
        # Через 5 минут после дневного сбора: ночью будить человека алертом
        # о мёртвом паблике незачем, он подождёт утра.
        CronTrigger(minute=5, hour="8-23"),
        id="alerts",
        max_instances=1,
        coalesce=True,
    )

    scheduler.add_job(
        job_maintain,
        IntervalTrigger(hours=6),
        id="maintain",
        max_instances=1,
        coalesce=True,
    )

    scheduler.add_job(
        job_audit,
        CronTrigger(hour=4, minute=30),  # ночью, когда никто не смотрит
        id="audit",
        max_instances=1,
        coalesce=True,
    )

    scheduler.add_job(
        job_daily_report,
        CronTrigger(hour=21, minute=0),  # вечером — есть что подвести
        id="daily_report",
        max_instances=1,
        coalesce=True,
    )

    return scheduler


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true", help="один сбор сейчас и выход")
    parser.add_argument("--report", action="store_true", help="показать отчёт, не отправляя")
    parser.add_argument(
        "--no-initial-collect",
        action="store_true",
        help="не запускать сбор сразу при старте (ждать первого интервала)",
    )
    args = parser.parse_args()

    setup_logging()
    logger.info("YourGuide 2.0 стартует, окружение: %s", settings.ENV)

    if not check_db():
        return 1
    list_sources()

    if args.report:
        from src.health.alerts import build_daily_report

        print(build_daily_report())
        return 0

    if args.once:
        job_collect()
        job_maintain()
        job_alerts()
        return 0

    if not settings.BOT_TOKEN:
        logger.warning("BOT_TOKEN не задан — алерты и отчёт не будут отправляться")

    scheduler = build_scheduler()

    # Немедленный первый сбор: после рестарта система не должна простаивать час.
    # IntervalTrigger в APScheduler ждёт полный интервал перед первым срабатыванием.
    if not args.no_initial_collect:
        from datetime import datetime

        # naive datetime: APScheduler подставит таймзону планировщика.
        # Осознанно передаём UTC-время из datetime.now() без tzinfo — иначе
        # получим сдвиг на 3 часа и «запуск в прошлом».
        scheduler.add_job(
            job_collect,
            "date",
            run_date=datetime.now(),
            id="initial_collect",
        )

    logger.info(
        "Планировщик запущен: сбор каждые %d мин, отчёт в 21:00, аудит в 04:30 "
        "(Europe/Moscow). Ctrl+C — остановка.",
        settings.COLLECT_INTERVAL_MIN,
    )
    # next_run_time появляется только после start(), поэтому здесь
    # выводим состав расписания, а конкретное время — после запуска.
    for job in scheduler.get_jobs():
        logger.info("  задача: %-12s триггер: %s", job.id, job.trigger)

    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        logger.info("Планировщик остановлен")
    return 0


if __name__ == "__main__":
    sys.exit(main())
