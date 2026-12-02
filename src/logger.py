"""Логи: человекочитаемо локально, одна строка на событие.

Без Grafana/Loki — на старте пишем в stdout и в файл logs/app.log.
Когда появятся пользователи, можно будет прикрутить что-то серьёзнее,
но это не тот вопрос, который стоит решать заранее.
"""

import logging
import sys
from pathlib import Path

from src.config import settings


def setup_logging() -> None:
    fmt = "%(asctime)s %(levelname)-7s %(name)-28s %(message)s"
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stdout)]

    log_dir = Path("logs")
    try:
        log_dir.mkdir(exist_ok=True)
        handlers.append(logging.FileHandler(log_dir / "app.log", encoding="utf-8"))
    except OSError:
        # В контейнере без монтирования — работаем только в stdout
        pass

    logging.basicConfig(
        level=getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO),
        format=fmt,
        handlers=handlers,
        force=True,
    )
    # Шумные библиотеки
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("apscheduler").setLevel(logging.WARNING)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
