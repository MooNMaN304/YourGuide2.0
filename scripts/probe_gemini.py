"""Разведка моделей Gemini и соседних «neon» в OpenRouter.

Ключ не нужен. Нужны: цена без :batch, контекст, JSON, tools.
"""

import httpx

resp = httpx.get("https://openrouter.ai/api/v1/models", timeout=30)
models = resp.json()["data"]

print("=== Все Gemini и *neon* ===")
print(f"{'ID':50s} {'IN $/1M':>9} {'OUT $/1M':>9} {'ctx':>9}  JSON  tools")
print("-" * 95)

for m in sorted(models, key=lambda x: x["id"]):
    mid = m["id"].lower()
    if "gemini" not in mid and "neon" not in mid:
        continue
    p = m.get("pricing", {})
    try:
        inp = float(p.get("prompt", 0)) * 1_000_000
        out = float(p.get("completion", 0)) * 1_000_000
    except (TypeError, ValueError):
        inp = out = -1
    ctx = m.get("context_length") or 0
    params = m.get("supported_parameters") or []
    print(
        f"{m['id']:50s} {inp:9.4f} {out:9.4f} {ctx:9d}  "
        f"{'yes' if 'response_format' in params else 'no':4s}  {'tools' if 'tools' in params else ''}"
    )

print("\n=== Описание Gemini 4 Neon ===")
for m in models:
    if "neon" in m["id"].lower() and "gemini" in m["id"].lower():
        desc = (m.get("description") or "").replace("\n", " ")
        print(f"\n### {m['id']}  ({m.get('name')})")
        print(desc[:800])
