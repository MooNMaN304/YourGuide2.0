"""Разведка бесплатных моделей: Nemotron, ERNIE и все прочие :free.

Ключ не нужен. Задача — понять, что реально есть и с какими лимитами,
чтобы решить: годится ли для одноразового теста качества.
"""

import httpx

resp = httpx.get("https://openrouter.ai/api/v1/models", timeout=30)
models = resp.json()["data"]

print("=== Все бесплатные (:free) ===")
print(f"{'ID':55s} {'ctx':>9}  JSON  tools")
print("-" * 90)

free_models = []
for m in sorted(models, key=lambda x: x["id"]):
    mid = m["id"]
    p = m.get("pricing", {})
    try:
        inp = float(p.get("prompt", 0))
        out = float(p.get("completion", 0))
    except (TypeError, ValueError):
        continue
    if inp != 0 or out != 0:
        continue
    ctx = m.get("context_length") or 0
    params = m.get("supported_parameters") or []
    free_models.append(mid)
    print(
        f"{mid:55s} {ctx:9d}  "
        f"{'yes' if 'response_format' in params else 'no':4s}  {'tools' if 'tools' in params else ''}"
    )

print(f"\nВсего бесплатных: {len(free_models)}")

print("\n=== Nemotron и ERNIE (любые) ===")
for m in models:
    mid = m["id"].lower()
    if "nemotron" in mid or "ernie" in mid:
        p = m.get("pricing", {})
        inp = float(p.get("prompt", 0)) * 1_000_000
        out = float(p.get("completion", 0)) * 1_000_000
        ctx = m.get("context_length") or 0
        params = m.get("supported_parameters") or []
        print(
            f"{m['id']:50s} {inp:8.4f} {out:8.4f} {ctx:9d}  "
            f"{'JSON' if 'response_format' in params else '-':4s} "
            f"{'tools' if 'tools' in params else ''}"
        )
