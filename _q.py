import sys

sys.path.insert(0, ".")

from sqlalchemy import select

from src.db.session import session_scope
from src.models import Event, EventSource, EventStatus, RawItem
from src.pipeline.no_date import classify, extract_period

with session_scope() as db:
    events = db.scalars(
        select(Event)
        .where(Event.status == EventStatus.DRAFT, Event.starts_at.is_(None))
        .order_by(Event.title)
    ).all()
    for e in events:
        link = db.scalar(select(EventSource).where(EventSource.event_id == e.id))
        raw = db.get(RawItem, link.raw_item_id) if link else None
        text = (raw.raw_text or "") if raw else ""
        kind = classify(text, has_venue=bool(e.venue_name_raw))
        period = extract_period(text)
        mark = {"advertising": "РЕКЛАМА", "ongoing": "ИДЁТ", "not_event": "МУСОР"}[kind]
        extra = f" период={period}" if period else ""
        print(f"{mark:9} {e.title[:45]}{extra}")
