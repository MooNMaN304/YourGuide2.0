"""Разведка RSS-источников Липецка. Одноразовый скрипт, не часть приложения."""

import httpx

CANDS = [
    "https://gorod48.ru/rss/",
    "https://gorod48.ru/news/rss/",
    "https://lipetskmedia.ru/rss/",
    "https://www.lipetskcity.ru/rss",
    "https://lipetsk.kassir.ru/rss/",
    "https://vlipetske.ru/rss",
    "https://moe-lipetsk.ru/rss",
    "https://vk.com/feed",
]

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}

for url in CANDS:
    try:
        resp = httpx.get(url, timeout=15, follow_redirects=True, headers=HEADERS)
        ctype = resp.headers.get("content-type", "")
        is_xml = "xml" in ctype or resp.text.lstrip().startswith("<?xml")
        head = resp.text[:120].replace("\n", " ")
        print(f"{resp.status_code} {len(resp.content):7d} {'XML' if is_xml else ctype[:25]:25s} {url}")
        if is_xml:
            print(f"      {head}")
    except Exception as exc:  # noqa: BLE001 — разведка
        print(f"ERR {type(exc).__name__}: {url}")
