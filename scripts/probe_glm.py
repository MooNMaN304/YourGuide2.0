"""Разведка линейки GLM и сравнение всех дешёвых финалистов в одном месте.

Ключ не нужен. Цель: свести в одну таблицу всё, что накопилось за
перебор моделей, чтобы выбор был по числам, а не по описаниям.
"""

import httpx

resp = httpx.get("https://openrouter.ai/api/v1/models", timeout=30)
models = resp.json()["data"]

print("=== Все GLM ===")
print(f"{'ID':50s} {'IN $/1M':>9} {'OUT $/1M':>9} {'ctx':>9}  JSON  tools")
print("-" * 95)
for m in sorted(models, key=lambda x: x["id"]):
    if "glm" not in m["id"].lower():
        continue
    p = m.get("pricing", {})
    try:
        inp = float(p.get("prompt", 0)) * 1_000_000
        out = float(p.get("completion", 0)) * 1_000_000
    except (TypeError, ValueError):
        continue
    ctx = m.get("context_length") or 0
    params = m.get("supported_parameters") or []
    print(
        f"{m['id']:50s} {inp:9.4f} {out:9.4f} {ctx:9d}  "
        f"{'yes' if 'response_format' in params else 'no':4s}  {'tools' if 'tools' in params else ''}"
    )

print("\n=== ФИНАЛИСТЫ: сведённая таблица ===")
# Что мы уже отобрали по ходу перебора
FINALS = [
    "tencent/hy4-flash",
    "z-ai/glm-5.3-flash",
    "z-ai/glm-5.3-flash:batch",
    "~deepseek/deepseek-v4-flash-latest",
    "deepseek/deepseek-v4.1-flash",
    "qwen/qwen3.7-flash",
    "google/gemini-3.1-flash-lite",
    "openai/gpt-4.1-nano",
]

index = {m["id"]: m for m in models}
print(f"{'ID':45s} {'IN $/1M':>9} {'OUT $/1M':>9} {'ctx':>9}")
print("-" * 80)
rows = []
for fid in FINALS:
    m = index.get(fid)
    if not m:
        print(f"{fid:45s}   (нет в списке)")
        continue
    p = m.get("pricing", {})
    inp = float(p.get("prompt", 0)) * 1_000_000
    out = float(p.get("completion", 0)) * 1_000_000
    ctx = m.get("context_length") or 0
    rows.append((inp, out, ctx, fid))

for inp, out, ctx, fid in sorted(rows):
    print(f"{fid:45s} {inp:9.4f} {out:9.4f} {ctx:9d}")

print("\n=== Стоимость на реальном объёме ===")
print("500 постов/день, ~800 токенов вход + ~200 выход\n")
for inp, out, _ctx, fid in sorted(rows):
    daily = (500 * 800 * inp + 500 * 200 * out) / 1_000_000
    print(f"{fid:45s} ${daily:7.4f}/день   ${daily * 30:8.3f}/мес")

print("\n=== Описание GLM 5.3 Flash ===")
for m in models:
    if m["id"] in ("z-ai/glm-5.3-flash", "z-ai/glm-5.2"):
        desc = (m.get("description") or "").replace("\n", " ")
        print(f"\n### {m['id']} ({m.get('name')})")
        print(desc[:700])
