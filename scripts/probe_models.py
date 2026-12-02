"""Разведка моделей OpenRouter: дешёвые варианты, отсортированные по цене.

Одноразовый скрипт. Меряет только цену и наличие JSON-режима,
качество — отдельный вопрос (нужен прогон на реальных текстах).
"""

import httpx

# Нас интересуют только дешёвые и быстрые. Дорогие отсекаем сразу.
MAX_PRICE_PER_M = 1.0  # $ за 1М входных токенов
EXCLUDE_KEYWORDS = ("free", "thinking", "reasoner", "r1", "o1", "o3", "vision")

resp = httpx.get("https://openrouter.ai/api/v1/models", timeout=30)
models = resp.json()["data"]

rows = []
for m in models:
    pricing = m.get("pricing", {})
    try:
        inp = float(pricing.get("prompt", 0)) * 1_000_000
        out = float(pricing.get("completion", 0)) * 1_000_000
    except (TypeError, ValueError):
        continue
    mid = m["id"]
    if inp > MAX_PRICE_PER_M or inp <= 0:
        continue
    if any(k in mid.lower() for k in EXCLUDE_KEYWORDS):
        continue
    ctx = m.get("context_length") or 0
    if ctx < 32_000:
        continue
    supported = m.get("supported_parameters") or []
    rows.append((inp, out, ctx, mid, "response_format" in supported))

rows.sort()
print(f"{'IN $/1M':>9} {'OUT $/1M':>9} {'ctx':>8}  {'JSON':^5}  model")
print("-" * 90)
for inp, out, ctx, mid, json_ok in rows[:40]:
    print(f"{inp:9.3f} {out:9.3f} {ctx:8d}  {'yes' if json_ok else 'no':^5}  {mid}")
print(f"\nВсего дешёвых моделей: {len(rows)}")
