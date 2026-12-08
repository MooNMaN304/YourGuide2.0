"""Алиасы заведений: другие написания того же места.

Модель видит одну и ту же площадку в разных пабликах и пишет по-разному:
«КРК Мегаполис», «Концерт Холл Мегаполис», «Мегаполис». Без алиасов это
пять «новых мест» вместо одного, а человек в боте проверяет мусор.

Запуск идемпотентен: алиасы дописываются, существующие не дублируются.

    python -m scripts.add_aliases
"""

import sys

from sqlalchemy import select

from src.db.base import Base
from src.db.session import engine, session_scope
from src.logger import get_logger, setup_logging
from src.models import Venue

logger = get_logger(__name__)

# {имя в справочнике: [как ещё пишут]}
ALIASES: dict[str, list[str]] = {
    "КРК Мегаполис": ["Концерт Холл Мегаполис", "Мегаполис", "Концерт Холл",
                      "КРК «Мегаполис»", "МЕГАПОЛИС"],
    "ДС Звёздный": ["Д/С Звёздный", "Дворец спорта Звёздный", "Звёздный"],
    "Дом музыки": ["Липецкий Дом музыки", "ОЦКНТ", "ОЦКНТ, кинозал",
                   "Областной центр культуры, народного творчества и кино",
                   "Липецкий государственный театр кукол, Зал Сказок"],
    "Ресторан Merzen": ["Ресторан «Мерцен»", "Мерцен", "Merzen Restaurant", "Merzen"],
    "Липстендап (Облака, Прачечная)": ["Липстендап", "Облака", "Облака, Прачечная"],
    "ЧикиПарк": ["Чики-парк Липецк", "Чики-парк", "ЧикиПарк Липецк"],
    "Кудыкина гора": ["Куды-бистро, малый зал", "Куды-бистро"],
    "Филармония Унион": ["КЗ «Унион»", "Унион", "Концертный зал «Унион»",
                          "Концертный зал Унион", "Филармония"],
    "Дом культуры «Рудничный»": ["Рудничный", "ДК Рудничный"],
    "Ресторан «Под куполом»": ["Под куполом", "Концерт Холл, ресторан «Под куполом»"],
    "Библиотека (культурное пространство)": ["Библиотека", "vbiblioteku"],
    "Прачечная": ["Прачечная, Заводская площадь", "в Прачечной"],
    "Аргамач": ["Аргамач-Пальна", "Природный парк Аргамач"],
    "Олений (природный парк)": ["Олений", "Парк Олений"],
    "Нижний парк": ["Нижний парк Липецка"],
    "Rob Roy Bar": ["Роб Рой", "Роб Рой бар", "Rob Roy"],
    "Синица": ["Синица бар", "Sinitsa"],
}


def main() -> int:
    setup_logging()
    Base.metadata.create_all(engine)

    added = skipped = missing = 0
    with session_scope() as db:
        for venue_name, aliases in ALIASES.items():
            venue = db.scalar(select(Venue).where(Venue.name == venue_name))
            if venue is None:
                logger.warning("Заведения %r нет в справочнике — пропущено", venue_name)
                missing += 1
                continue

            current = [a.strip() for a in (venue.aliases or "").split("|") if a.strip()]
            new = [a for a in aliases if a not in current]
            if not new:
                skipped += 1
                continue

            venue.aliases = "|".join(current + new)
            logger.info("%s: +%d алиасов", venue_name, len(new))
            added += 1

        print(
            f"\nОбновлено заведений: {added}, без изменений: {skipped}, "
            f"нет в справочнике: {missing}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
