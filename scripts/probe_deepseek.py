"""Проверка живых алиасов DeepSeek Flash в OpenRouter.

Эндпоинт публичный, ключ не нужен. Задача: понять, какой ID прописывать
в конфиг (без даты сборки), какая реальная цена без :batch и какие
параметры поддерживаются.
"""

import httpx

resp = httpx.get("https://openrouter.ai/api/v1/models", timeout=30)
models = resp.json()["data"]

print(f"{'ID':50s} {'IN $/1M':>9} {'OUT $/1M':>9} {'ctx':>9}  JSON")
print("-" * 95)

for m in sorted(models, key=lambda x: x["id"]):
    mid = m["id"]
    if "deepseek" not in mid.lower():
        continue
    if "flash" not in mid.lower():
        continue

    p = m.get("pricing", {})
    try:
        inp = float(p.get("prompt", 0)) * 1_000_000
        out = float(p.get("completion", 0)) * 1_000_000
    except (TypeError, ValueError):
        inp = out = -1

    ctx = m.get("context_length") or 0
    params = m.get("supported_parameters") or []
    json_ok = "response_format" in params
    tools = "tools" in params

    print(f"{mid:50s} {inp:9.4f} {out:9.4f} {ctx:9d}  {'yes' if json_ok else 'no'}"
          f"{'  +tools' if tools else ''}")

print("\n--- Полное описание топ-кандидатов ---")
for m in models:
    if m["id"] in {
        "deepseek/deepseek-v4-flash",
        "~deepseek/deepseek-v4-flash-latest",
        "deepseek/deepseek-v4.1-flash",
    }:
        desc = (m.get("description") or "").replace("\n", " ")
        print(f"\n### {m['id']}")
        print(f"name: {m.get('name')}")
        print(f"desc: {desc[:600]}")
