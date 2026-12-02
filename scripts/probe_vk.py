"""Разведка VK: какие сообщества из справочника реально доступны сервисным ключом.

Для каждого уникального vk_screen_name шлём wall.get с count=1 и печатаем:
доступно ли, сколько записей, дата последнего поста.

Запуск:
    python -m scripts.probe_vk
"""

import sys
from datetime import UTC, datetime

import httpx
from sqlalchemy import select

from src.config import settings
from src.db.session import session_scope
from src.logger import setup_logging
from src.models import Venue

VK_API_URL = "https://api.vk.com/method"
VK_API_VERSION = "5.199"


def probe(group: str, token: str) -> dict:
    """Одна попытка wall.get по сообществу. Возвращает сводку."""
    try:
        r = httpx.get(
            f"{VK_API_URL}/wall.get",
            params={"domain": group, "count": 1, "access_token": token, "v": VK_API_VERSION},
            timeout=20,
        )
    except httpx.HTTPError as exc:
        return {"group": group, "ok": False, "reason": f"сеть: {exc}"}

    body = r.json()
    if "error" in body:
        err = body["error"]
        return {
            "group": group,
            "ok": False,
            "code": err.get("error_code"),
            "reason": err.get("error_msg"),
        }

    resp = body.get("response", {})
    items = resp.get("items", [])
    last_date = None
    if items and items[0].get("date"):
        last_date = datetime.fromtimestamp(items[0]["date"], tz=UTC)

    return {"group": group, "ok": True, "count": resp.get("count"), "last_post": last_date}


def main() -> int:
    setup_logging()
    token = settings.VK_SERVICE_TOKEN
    if not token:
        print("VK_SERVICE_TOKEN не задан в .env")
        return 1

    with session_scope() as db:
        groups = sorted(
            {
                v.vk_screen_name
                for v in db.scalars(select(Venue).where(Venue.vk_screen_name.is_not(None))).all()
                if v.vk_screen_name
            }
        )

    print(f"Проверяю сообществ: {len(groups)}\n")
    ok = 0
    for group in groups:
        res = probe(group, token)
        if res["ok"]:
            ok += 1
            print(f"  OK   {group:<28} записей={res['count']:<6} последний={res['last_post']}")
        else:
            code = res.get("code")
            print(f"  FAIL {group:<28} код={code} {res['reason']}")

    print(f"\nИтог: доступно {ok} из {len(groups)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
