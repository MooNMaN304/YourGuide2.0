"""Добавление заведений в справочник с проверкой перед заливкой.

Проблема, которую решает: находить живые сообщества вручную дорого, а
заливать в базу наугад — ещё дороже (мёртвое сообщество потом жжёт деньги
на LLM). Поэтому кандидат проходит проверку, и только живой попадает в работу.

Проверка НЕ доверяет внешним описаниям: «Клуб Icon» по Яндексу жив, а его VK
не писал полтора года — афиши могли уйти в Telegram. Поэтому статус
выставляется по факту постов VK, а причина видна человеку.

Порядок работы:
    python -m scripts.add_venues --check candidates.txt   # проверить файл
    python -m scripts.add_venues --check candidates.txt --apply  # залить живые

Формат файла — по строке на заведение, поля через "|":
    Название | vk_screen_name | адрес | tg | url | заметка

Пустые поля допустимы:
    Клуб Underground | underclub48 |  |  |  |
"""

import argparse
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import httpx
from sqlalchemy import select

from src.config import settings
from src.db.base import Base
from src.db.session import engine, session_scope
from src.logger import get_logger, setup_logging
from src.models import Source, SourceActivity, SourceKind, Venue
from src.pipeline.source_rules import STALE_SOURCE_DAYS, assess_source

logger = get_logger(__name__)


@dataclass
class Candidate:
    name: str
    vk: str | None = None
    address: str | None = None
    tg: str | None = None
    url: str | None = None
    note: str | None = None
    # Результат проверки
    status: str = "?"  # active / stale / dead / error / not_vk
    detail: str = ""
    posts: int | None = None
    last_post: str | None = None


def parse_file(path: Path) -> list[Candidate]:
    out: list[Candidate] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() or None for p in line.split("|")]
        while len(parts) < 6:
            parts.append(None)
        out.append(
            Candidate(
                name=parts[0] or "?",
                vk=parts[1],
                address=parts[2],
                tg=parts[3],
                url=parts[4],
                note=parts[5],
            )
        )
    return out


def check_vk(candidate: Candidate, token: str) -> Candidate:
    """Один запрос: есть ли сообщество и когда последний пост."""
    if not candidate.vk:
        candidate.status = "not_vk"
        candidate.detail = "нет VK, только сайт/TG — проверять вручную"
        return candidate

    try:
        body = httpx.get(
            "https://api.vk.com/method/wall.get",
            params={"domain": candidate.vk, "count": 1, "access_token": token, "v": "5.199"},
            timeout=20.0,
        ).json()
    except Exception as exc:  # noqa: BLE001
        candidate.status = "error"
        candidate.detail = f"сеть: {str(exc)[:60]}"
        return candidate

    if "error" in body:
        err = body["error"]
        code = err.get("error_code")
        msg = (err.get("error_msg") or "")[:60]
        candidate.status = "error"
        candidate.detail = f"VK {code}: {msg}"
        return candidate

    resp = body.get("response", {})
    items = resp.get("items", [])
    candidate.posts = resp.get("count")

    if not items:
        candidate.status = "dead"
        candidate.detail = "постов нет"
        return candidate

    newest = datetime.fromtimestamp(items[0]["date"], tz=UTC)
    candidate.last_post = newest.date().isoformat()
    verdict = assess_source(newest)
    candidate.status = verdict.activity
    candidate.detail = verdict.reason
    return candidate


def apply_venues(db, candidates: list[Candidate]) -> tuple[int, int, int]:
    """Записать в БД: venue + source. Возвращает (venue, source, пропущено)."""
    added_venues = added_sources = skipped = 0

    for c in candidates:
        # В работу берём живые и медленные: мёртвое не должно ждать в очереди
        if c.status not in ("active", "stale"):
            skipped += 1
            continue

        venue = db.scalar(select(Venue).where(Venue.name == c.name, Venue.city == "Липецк"))
        if venue is None:
            venue = Venue(
                name=c.name,
                address=c.address,
                city="Липецк",
                url=c.url,
                vk_screen_name=c.vk,
                tg_username=c.tg,
            )
            db.add(venue)
            added_venues += 1
        else:
            # Обновляем только пустые поля — не затираем ручной труд
            if c.vk and not venue.vk_screen_name:
                venue.vk_screen_name = c.vk
            if c.tg and not venue.tg_username:
                venue.tg_username = c.tg
            if c.address and not venue.address:
                venue.address = c.address
        db.flush()

        if not c.vk:
            continue

        source = db.scalar(
            select(Source).where(Source.kind == SourceKind.VK, Source.external_id == c.vk)
        )
        if source is None:
            source = Source(
                kind=SourceKind.VK,
                name=c.vk,
                external_id=c.vk,
                url=f"https://vk.com/{c.vk}",
                poll_interval_min=60,
                # status уже равен значению enum ('active'/'stale') — не имя
                activity=SourceActivity(c.status)
                if c.status in ("active", "stale")
                else SourceActivity.UNKNOWN,
                last_post_at=datetime.fromisoformat(c.last_post) if c.last_post else None,
                reviewed=False,
            )
            db.add(source)
            added_sources += 1

    db.flush()
    return added_venues, added_sources, skipped


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("file", type=Path, help="файл кандидатов (Название|vk|адрес|tg|url|заметка)")
    parser.add_argument("--apply", action="store_true", help="записать живые в БД")
    args = parser.parse_args()

    setup_logging()
    Base.metadata.create_all(engine)

    if not args.file.exists():
        logger.error("файл не найден: %s", args.file)
        return 1

    token = settings.VK_SERVICE_TOKEN
    if not token:
        logger.error("VK_SERVICE_TOKEN не задан")
        return 1

    candidates = parse_file(args.file)
    print(f"\nПроверяю кандидатов: {len(candidates)}\n")
    print(f"{'название':<32}{'vk':<22}{'статус':<8}{'пост':<12}подробности")
    print("-" * 110)

    for c in candidates:
        check_vk(c, token)
        print(
            f"{c.name[:30]:<32}{(c.vk or '—'):<22}{c.status:<8}"
            f"{(c.last_post or '—'):<12}{c.detail[:50]}"
        )

    counts: dict[str, int] = {}
    for c in candidates:
        counts[c.status] = counts.get(c.status, 0) + 1

    print("-" * 110)
    print("  ".join(f"{k}: {v}" for k, v in sorted(counts.items())))

    if not args.apply:
        usable = counts.get("active", 0) + counts.get("stale", 0)
        print(f"\nСухо: в работу пойдут active/stale ({usable}).")
        print("Залить: добавь --apply")
        return 0

    with session_scope() as db:
        venues, sources, skipped = apply_venues(db, candidates)
    print(f"\nЗаписано: заведений {venues}, источников {sources}, пропущено {skipped}")
    print("Дальше: python -m scripts.audit_sources --report")
    return 0


if __name__ == "__main__":
    sys.exit(main())
