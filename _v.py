import sys

sys.path.insert(0, ".")

import pytest  # noqa: F401

from datetime import date

from src.bot.catalog import (
    calendar_keyboard,
    calendar_text,
    day_keyboard,
    day_text,
    days_with_events,
    events_on_day,
    feed_events,
    feed_keyboard,
    feed_text,
    event_card,
)

d = date(2026, 12, 18)
print("### ГЛАВНЫЙ")
marked = days_with_events(d.year, d.month)
print(calendar_text(d.year, d.month, marked))
for row in calendar_keyboard(d.year, d.month, marked=marked).inline_keyboard:
    print("  " + " | ".join(f"{b.text:<12}" for b in row))
print()

print("### ДЕНЬ 18.12")
evs = events_on_day(d)
print(day_text(d, evs)[:900])
print()
print("--- кнопки ---")
for row in day_keyboard(d, evs).inline_keyboard:
    print("  " + " | ".join(b.text[:30] for b in row))
print()

print("### КАРТОЧКА")
if evs:
    print(event_card(evs[0]))
    import asyncio

    img = getattr(evs[0], "image_url", None)
    print("image_url:", bool(img))
print()

print("### ЛЕНТА")
fe = feed_events(limit=3)
print(feed_text("Ближайшие события", fe)[:700])
