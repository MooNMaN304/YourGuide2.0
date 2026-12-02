"""Общие фикстуры тестов.

Тесты идут на SQLite в памяти — быстро и без Docker.
Типы колонок адаптируются (см. src/db/types.py), поэтому модели те же.
"""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import src.models  # noqa: F401 — регистрирует все таблицы в метадате
from src.db.base import Base


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    session = Session()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()
