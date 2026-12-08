"""Разведка: сколько реальных событий в живых VK-сообществах.

Тянет последние N постов через VKCollector и прогоняет каждый через
экстрактор (LLM). Каждый результат немедленно пишется в JSONL-чекпоинт:
оборванный прогон можно перезапустить без повторной оплаты.

Запуск:
    python -m scripts.probe_vk_events --limit 10
    python -m scripts.probe_vk_events --limit 10 --reset
"""

import argparse
import json
import sys
from pathlib import Path
from types import SimpleNamespace

from src.collectors.vk import VKCollector
from src.llm.client import LLMClient, LLMError
from src.logger import get_logger, setup_logging
from src.pipeline.extract import extract_with_fallback, known_venue_names
from src.pipeline.prefilter import prefilter

logger = get_logger(__name__)

# Только сообщества с постами за последнюю неделю (см. scripts/probe_vk.py)
LIVE_GROUPS = [
    "v_megapolis",
    "svbar48",
    "sinitsa_bar",
    "chikipark_lipetsk",
    "junglecity_lipetsk",
    "russkaya_trapeza_48",
    "starikhinkalych48",
    "buksir.cafe",
]

OUT_FILE = Path("logs") / "vk_probe_events.jsonl"


def _read_records() -> list[dict]:
    if not OUT_FILE.exists():
        return []
    records = []
    for line in OUT_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return records


def _append_record(record: dict) -> None:
    with OUT_FILE.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=10, help="постов с сообщества")
    parser.add_argument("--reset", action="store_true", help="начать разведку заново")
    args = parser.parse_args()

    setup_logging()
    OUT_FILE.parent.mkdir(exist_ok=True)
    if args.reset and OUT_FILE.exists():
        OUT_FILE.unlink()

    done = {r["key"] for r in _read_records() if "key" in r}
    collector = VKCollector(limit=args.limit)
    client = LLMClient()

    for group in LIVE_GROUPS:
        try:
            items = collector.fetch(SimpleNamespace(name=group, external_id=group))
        except Exception as exc:  # noqa: BLE001
            print(f"\n=== {group}: СБОР НЕ УДАЛСЯ: {exc}", flush=True)
            continue

        kept = [it for it in items if prefilter(it.text).keep]
        print(f"\n=== {group}: постов {len(items)}, прошли префильтр {len(kept)}", flush=True)

        for item in kept:
            key = f"{group}:{item.external_id}"
            if key in done:
                print(f"  (уже есть) {key}", flush=True)
                continue

            text = f"Дата публикации: {item.published_at}\nТекст:\n{item.text}"
            try:
                result, cost = extract_with_fallback(
                    client, text=text, venue_names=known_venue_names(db)
                )
            except LLMError as exc:
                _append_record(
                    {"key": key, "group": group, "post_id": item.external_id,
                     "error": str(exc)[:300]}
                )
                print(f"  ! LLM: {exc}", flush=True)
                continue
            except Exception as exc:  # noqa: BLE001 — один пост не должен ронять разведку
                _append_record(
                    {"key": key, "group": group, "post_id": item.external_id,
                     "error": f"{type(exc).__name__}: {exc}"[:300]}
                )
                print(f"  ! ОШИБКА: {type(exc).__name__}: {exc}", flush=True)
                continue

            ev = result.event
            _append_record(
                {
                    "key": key,
                    "group": group,
                    "post_id": item.external_id,
                    "url": item.url,
                    "is_event": result.is_event,
                    "image_only": bool(item.payload and item.payload.get("image_only")),
                    "head": " ".join(item.text.split())[:120],
                    "title": ev.title if ev else None,
                    "starts_at": ev.starts_at if ev else None,
                    "confidence": ev.confidence if ev else None,
                    "reason": ev.reason if ev else None,
                    "cost": float(cost),
                }
            )

            if result.is_event and ev:
                print(f"  СОБЫТИЕ conf={ev.confidence:.2f} | {ev.title[:45]} | "
                      f"{ev.starts_at}", flush=True)
            else:
                reason = ((ev.reason if ev else None) or "не событие")[:70]
                print(f"  -  {' '.join(item.text.split())[:55]!r} … [{reason}]", flush=True)

        group_records = [r for r in _read_records() if r.get("group") == group]
        events = sum(1 for r in group_records if r.get("is_event"))
        print(f"  → событий: {events} из {len(group_records)}", flush=True)

    records = _read_records()
    events = sum(1 for r in records if r.get("is_event"))
    cost = sum(float(r.get("cost") or 0) for r in records)
    print(f"\nИТОГ: постов {len(records)}, событий {events}, стоимость ${cost:.4f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
