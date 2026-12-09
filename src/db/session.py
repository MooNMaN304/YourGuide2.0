"""Подключение к БД: движок, фабрика сессий, контекстный менеджер."""

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from src.config import settings

IS_SQLITE = settings.DATABASE_URL.startswith("sqlite")

# SQLite держит блокировку на запись на всю транзакцию: бот и сборщик,
# работающие одновременно, падают с «database is locked». busy_timeout
# заставляет ждать освобождения вместо мгновенной ошибки, а WAL позволяет
# читать во время записи. На PostgreSQL этого не нужно.
connect_args: dict = {}
if IS_SQLITE:
    # 60 секунд: длинная пересборка держит запись дольше 30, и без запаса
    # сбор падал с «database is locked» посреди дня.
    connect_args = {"timeout": 60}

# pool_pre_ping: соединение проверяется перед выдачей — спасает от «сервер
# закрыл простаивающее соединение» после долгого сна планировщика.
engine = create_engine(
    settings.DATABASE_URL,
    pool_pre_ping=True,
    pool_size=5,
    max_overflow=10,
    echo=False,
    connect_args=connect_args,
)

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def _enable_sqlite_wal() -> None:
    """WAL: читатели не блокируют писателя и наоборот.

    Без этого бот и планировщик сбора на одной базе будут сталкиваться
    на каждой записи, а «database is locked» станет нормой.
    """
    if not IS_SQLITE:
        return
    from sqlalchemy import text

    with engine.connect() as conn:
        conn.execute(text("PRAGMA journal_mode=WAL"))
        conn.execute(text("PRAGMA synchronous=NORMAL"))
        conn.commit()


_enable_sqlite_wal()


@contextmanager
def session_scope() -> Iterator[Session]:
    """Сессия с авто-коммитом и откатом при ошибке.

    Использование:
        with session_scope() as db:
            db.add(obj)
    """
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
