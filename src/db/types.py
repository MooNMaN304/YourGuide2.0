"""Переносимые типы колонок.

Почему так: на сервере — PostgreSQL (UUID, JSONB), но локально удобно гонять
тесты на SQLite без Docker. Эти два типа выбирают себя по диалекту, поэтому
модели одни и те же в обоих случаях.
"""

from sqlalchemy import JSON, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID

# Uuid(as_uuid=True) на PostgreSQL отдаёт native UUID, на SQLite — CHAR(32)
UUIDType = Uuid(as_uuid=True)

# JSONB на PostgreSQL, обычный JSON на SQLite
JSONType = JSONB().with_variant(JSON(), "sqlite")

__all__ = ["JSONType", "PgUUID", "UUIDType"]
