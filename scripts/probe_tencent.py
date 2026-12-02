"""Проверка Tencent Hy4 Flash и его соседей по линейке.

Ключ не нужен: эндпоинт моделей публичный.
Задача: реальная цена без :batch, контекст, поддержка JSON, провайдеры.
"""

import httpx

resp = httpx.get("https://openrouter.ai/api/v1/models", timeout=30)
models = resp.json()["data"]

print("=== Все варианты tencent/hy ===")
print(f"{'ID':45s} {'IN $/1M':>9} {'OUT $/1M':>9} {'ctx':>9}  JSON  tools")
print("-" * 90)

targets = []
for m in sorted(models, key=lambda x: x["id"]):
    mid = m["id"]
    if "tencent" not in mid.lower() or "hy" not in mid.lower():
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
    print(f"{mid:45s} {inp:9.4f} {out:9.4f} {ctx:9d}  {'yes' if json_ok else 'no':4s}  {tools}")
    targets.append(mid)

print("\n=== Описание основных вариантов ===")
for m in models:
    if m["id"].startswith("tencent/hy4"):
        desc = (m.get("description") or "").replace("\n", " ")
        print(f"\n### {m['id']}  ({m.get('name')})")
        print(desc[:700])
