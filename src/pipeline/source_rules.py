"""Правила фильтрации источников и постов — до того, как заплатить за LLM.

Главный принцип из PROJECT.md: «считать деньги до, а не после». Поэтому
все проверки здесь — бесплатные: API-ответ, дата, длина текста, regex.
Ни одного вызова модели.

Два уровня:
1. Источник — стоит ли вообще опрашивать сообщество.
2. Пост — стоит ли отдавать конкретный пост в экстрактор.

Правила выражены как данные (константы), а не разбросаны по коду: менять
порог — одна строка.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

# ── Пороги ──────────────────────────────────────────────────────
# Сколько дней посту, чтобы считаться свежим. Афиши обычно публикуют
# за 2-4 недели до события; 30 дней — с запасом.
FRESH_POST_DAYS = 30

# Сообщество без постов дольше этого — DEAD (заброшено).
DEAD_SOURCE_DAYS = 90

# Сообщество без постов дольше этого, но не DEAD — STALE (медленное).
STALE_SOURCE_DAYS = 30

# Длина текста, ниже которой пост-картинка считаeтся пустым.
MIN_TEXT_CHARS = 15


@dataclass(frozen=True)
class FilterVerdict:
    """Решение фильтра: брать или нет, и почему."""

    keep: bool
    reason: str

    def __bool__(self) -> bool:
        return self.keep


# ── Уровень 1: источник ────────────────────────────────────────
@dataclass(frozen=True)
class SourceActivityVerdict:
    """Итог проверки живости сообщества."""

    activity: str  # значение SourceActivity: active | stale | dead
    reason: str
    newest_post_at: datetime | None


def assess_source(newest_post_at: datetime | None, now: datetime | None = None) -> SourceActivityVerdict:
    """Определить живость сообщества по дате самого свежего поста.

    Проверено на данных Липецка: у заброшенных пабликов (Dublin, Black White,
    ICON, Belov) последний пост 2020-2025 года, и они молча жгут деньги,
    потому что API отвечает 200 и отдаёт «последние 10» постов, которым
    полтора года.

    Ключевое: health источника тут ни при чём. API может работать идеально
    у мёртвого сообщества.
    """
    now = now or datetime.now(UTC)

    if newest_post_at is None:
        return SourceActivityVerdict(
            activity="dead",
            reason="в сообществе нет ни одного поста",
            newest_post_at=None,
        )

    if newest_post_at.tzinfo is None:
        newest_post_at = newest_post_at.replace(tzinfo=UTC)

    age_days = (now - newest_post_at).days

    if age_days > DEAD_SOURCE_DAYS:
        return SourceActivityVerdict(
            activity="dead",
            reason=f"последний пост {age_days} дней назад — сообщество заброшено",
            newest_post_at=newest_post_at,
        )

    if age_days > STALE_SOURCE_DAYS:
        return SourceActivityVerdict(
            activity="stale",
            reason=f"последний пост {age_days} дней назад — пишут редко",
            newest_post_at=newest_post_at,
        )

    return SourceActivityVerdict(
        activity="active",
        reason=f"последний пост {age_days} дней назад",
        newest_post_at=newest_post_at,
    )


# ── Уровень 2: пост ────────────────────────────────────────────
def should_skip_post(
    *,
    published_at: datetime | None,
    text: str,
    now: datetime | None = None,
) -> FilterVerdict:
    """Бесплатная проверка одного поста до экстрактора.

    Порядок проверок — от самого дешёвого к чуть более дорогому, чтобы
    старые посты отсекались до анализа длины текста.
    """
    now = now or datetime.now(UTC)

    if published_at is not None:
        if published_at.tzinfo is None:
            published_at = published_at.replace(tzinfo=UTC)
        age_days = (now - published_at).days
        if age_days > FRESH_POST_DAYS:
            return FilterVerdict(
                keep=False,
                reason=f"пост {age_days} дней назад (старше {FRESH_POST_DAYS})",
            )

    stripped = (text or "").strip()
    if not stripped:
        return FilterVerdict(keep=False, reason="пустой текст")

    # Заглушка коллектора для постов-картинок: текст есть, смысла нет.
    if stripped.startswith("[пост без текста — только изображение]"):
        return FilterVerdict(keep=False, reason="пост-картинка: нужен vision, не текст")

    if len(stripped) < MIN_TEXT_CHARS:
        return FilterVerdict(keep=False, reason=f"слишком короткий текст ({len(stripped)} симв.)")

    return FilterVerdict(keep=True, reason="ok")


# ── Сводка для человека ────────────────────────────────────────
def describe_source(source) -> str:
    """Одна строка про источник для отчёта: живость, причина, дата."""
    parts = [source.name, source.activity.value]
    if source.last_post_at:
        parts.append(f"последний пост {source.last_post_at:%d.%m.%Y}")
    if source.blocked_reason:
        parts.append(source.blocked_reason)
    if not source.reviewed:
        parts.append("не проверено вручную")
    return " | ".join(parts)
