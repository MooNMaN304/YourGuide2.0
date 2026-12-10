"""Настройки приложения. Всё читается из .env, секретов в коде нет.

Объект settings импортируется в других модулях:
    from src.config import settings
"""

from functools import lru_cache
from typing import Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ── База данных ────────────────────────────────────────────
    DATABASE_URL: str = "postgresql+psycopg://yourguide:yourguide@localhost:5433/yourguide"

    # ── LLM ────────────────────────────────────────────────────
    OPENROUTER_API_KEY: str = ""
    OPENROUTER_BASE_URL: str = "https://openrouter.ai/api/v1"

    # Три роли моделей вместо одной. Выбор сделан по цене на реальном объёме
    # (500 постов/день): все три укладываются в ~1 $/мес.
    #
    # 1) Экстрактор — ~90% вызовов: пост → событие/не событие + поля.
    #    Самая дешёвая адекватная модель: 0.035 / 0.141 за 1М токенов.
    LLM_MODEL_EXTRACTOR: str = "tencent/hy4-flash"
    # 2) Fallback — когда экстрактор сломал схему или нужен перепрогон
    #    сложного текста (нативная реклама, много событий в посте).
    #    Дороже на выходе, но вызывается редко.
    LLM_MODEL_FALLBACK: str = "deepseek/deepseek-v4.1-flash"
    # 3) Редактор — только тексты постов для канала, 20-50 вызовов в день.
    #    Здесь важнее язык, чем цена. Заполним, когда дойдём до публикации.
    LLM_MODEL_EDITOR: str = ""

    # Сколько раз пробовать экстрактор, прежде чем отдать fallback
    LLM_EXTRACTOR_ATTEMPTS: int = 2

    # ── Режим отладки ──────────────────────────────────────────
    # Для отладки на бесплатных моделях (не тратят баланс).
    # Включается одной строкой в .env: LLM_DEBUG_FREE=true
    # Важно: бесплатные модели имеют лимит ~20 запросов/мин и перегружены —
    # для боевого прогона на 150 источниках не годятся, только для тестов.
    LLM_DEBUG_FREE: bool = False
    # Бесплатная модель для отладки: поддерживает JSON-режим.
    # Nemotron 3 Ultra сюда не годится — у него нет response_format.
    LLM_MODEL_DEBUG: str = "baidu/ernie-5.5-flash-preview:free"

    @property
    def extractor_model(self) -> str:
        """Модель-экстрактор с учётом режима отладки."""
        return self.LLM_MODEL_DEBUG if self.LLM_DEBUG_FREE else self.LLM_MODEL_EXTRACTOR

    @property
    def fallback_model(self) -> str:
        """Fallback отключаем в отладке — чтобы не тратить баланс случайно."""
        return "" if self.LLM_DEBUG_FREE else self.LLM_MODEL_FALLBACK

    # ── Telegram ───────────────────────────────────────────────
    BOT_TOKEN: str = ""
    ADMIN_CHAT_ID: int | None = None
    PUBLISH_CHANNEL_ID: str = ""

    # ── Картинки событий ───────────────────────────────────────
    # Telegram не всегда забирает афишу по ссылке на ВК (403 на хотлинк),
    # поэтому картинку скачиваем к себе и отдаём по своему адресу.
    MEDIA_DIR: str = "var/media"
    #: Публичный адрес папки с картинками, например https://server/media
    MEDIA_BASE_URL: str = ""

    # ── VK ─────────────────────────────────────────────────────
    # Сервисный ключ Standalone-приложения (dev.vk.com → Управление → Ключи доступа).
    # Даёт чтение открытых сообществ без твоего аккаунта.
    VK_SERVICE_TOKEN: str = ""

    # ── Приём сырья с русского парсера ─────────────────────────
    # Общий секрет: парсер шлёт в X-Parser-Token, основной сервер сверяет.
    # Без него приёмник отключается — открытый порт значил бы мусор в афише.
    PARSER_TOKEN: str = ""
    # Адрес русского парсера, куда основной сервер идёт за сырьём
    PARSER_URL: str = ""
    # ── Vision (посты-картинки) ────────────────────────────────
    # Модель для распознавания текста на афишах. hy4-flash видео-способен
    # и на реальной афише тратит ~2.5k reasoning-токенов — на объёме это
    # дороже, чем текстовый экстрактор (см. PROJECT.md → «Посты-картинки»).
    LLM_MODEL_VISION: str = "tencent/hy4-flash"
    # Сколько картинок на один пост отдавать модели. Больше 2 — почти всегда
    # мусор (репосты, скриншоты комментариев).
    VISION_MAX_IMAGES: int = 2

    # ── Окружение ──────────────────────────────────────────────
    ENV: Literal["local", "prod"] = "local"
    LOG_LEVEL: str = "INFO"

    # ── Поведение ──────────────────────────────────────────────
    # Как часто планировщик запускает сбор. Не чаще 30 минут: VK-лимиты
    # и деньги на LLM; живым сообществам чаще и не нужно.
    COLLECT_INTERVAL_MIN: int = 60
    # Тираж записей, запрашиваемых у источника за один опрос
    COLLECTOR_FETCH_LIMIT: int = 20
    # Порог уверенности экстрактора, ниже которого событие идёт на ручную проверку
    CONFIDENCE_REVIEW_THRESHOLD: float = 0.7

    @field_validator("ADMIN_CHAT_ID", mode="before")
    @classmethod
    def _empty_str_to_none(cls, value: object) -> object:
        """Пустая строка в .env должна означать «не задано», а не ошибку валидации."""
        if isinstance(value, str) and not value.strip():
            return None
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
