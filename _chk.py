import sys

sys.path.insert(0, ".")

from sqlalchemy import select

from src.db.session import session_scope
from src.models import Event, EventSource, RawItem, Source
from src.publishing.render import render_event

with session_scope() as db:
    events = db.scalars(
        select(Event).where(Event.status == "DRAFT").order_by(Event.starts_at)
    ).all()
    print(f"всего черновиков: {len(events)}")
    # Каждое пятое
    sample = events[::5]
    print(f"в выборке: {len(sample)}\n")

    for i, event in enumerate(sample, 1):
        link = db.scalar(select(EventSource).where(EventSource.event_id == event.id))
        raw = db.get(RawItem, link.raw_item_id) if link else None
        source = db.get(Source, raw.source_id) if raw else None

        print("=" * 70)
        print(f"[{i}] ГЕНЕРИРУЕМЫЙ ПОСТ")
        print(render_event(event)[:750])
        print()
        print(f"--- ИСХОДНИК: паблик {source.name if source else '?'} "
              f"({source.kind.value if source else '?'}) ---")
        print((raw.raw_text or "")[:600] if raw else "СЫРЬЁ НЕ НАЙДЕНО")
        print()
