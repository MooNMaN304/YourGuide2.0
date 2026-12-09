"""Заведение + его соцсети: хардкод-справочник из ручного сбора.

Источник — список, собранный вручную (Яндекс/соцсети), не парсер.
Используется как начальное наполнение venue и генератор источников.

Поле vk — screen_name из ссылки (vk.ru/<screen_name>).
"""

VENUES: list[dict] = [
    # ── Рестораны и рестобары ─────────────────────────────────
    {"name": "Марбелья", "category": "ресторан",
     "address": "ул. К. Маркса, 31", "vk": "marbellya48", "tg": None,
     "url": "restoranmarbelya.ru", "note": "у центрального пляжа"},
    {"name": "Хочу другого", "category": "рестобар",
     "address": "пл. Революции, 9", "vk": "xochu_drugogo", "tg": "robroyfamily",
     "url": "hochudrugogo.ru", "note": "европейская и паназиатская кухня"},
    {"name": "Л.Е.С. (Lets Eat Something)", "category": "ресторан",
     "address": "ул. Л. Толстого, 1", "vk": "lesrestaurant", "tg": None,
     "url": None, "note": "стейки на аргентинском гриле"},
    {"name": "Рестобар Толстой", "category": "рестобар",
     "address": "ул. Л. Толстого, 1А", "vk": "tolstoy48", "tg": None,
     "url": None, "note": "вечера и вечеринки до утра"},
    {"name": "Старик Хинкалыч", "category": "ресторан",
     "address": "ул. Зегеля, 23А", "vk": "starikhinkalych48", "tg": "starikhinkalych",
     "url": "starikkhinkalich.ru", "note": "грузинская кухня; ещё Советская,36 и Свердлова,9"},
    {"name": "People", "category": "кафе",
     "address": "ул. Первомайская, 35", "vk": "cafepeople", "tg": None,
     "url": "people-rest.ru", "note": "завтраки с 7:30; вторая точка П. Смородина, 9а"},
    {"name": "Кафе Театро", "category": "кафе",
     "address": "Театральная пл., 2", "vk": "teatroartplace", "tg": None,
     "url": "teatro-cafe.ru", "note": "у драмтеатра, живая музыка"},

    # ── Кофейни ───────────────────────────────────────────────
    {"name": "Lipetsk Coffee Company", "category": "кофейня",
     "address": "ул. Ленина, 31А", "vk": "lipetsk.coffee.company", "tg": "LCCcoffee",
     "url": "lcc.group", "note": "спешелти; вторая точка пр. Победы, 20"},
    {"name": "Буксир", "category": "кофейня",
     "address": "ул. Зегеля, 1", "vk": "buksir.cafe", "tg": None,
     "url": "buksirgallery.ru", "note": "в арт-галерее, вечера винила"},
    {"name": "Coffee Way", "category": "кофейня",
     "address": "ул. Зегеля, 11", "vk": "coffeeway", "tg": None,
     "url": "coffeeway.ru", "note": "~10 точек по городу"},
    {"name": "Kafema", "category": "кофейня",
     "address": "ул. Желябова, 17", "vk": "kafemalip", "tg": None,
     "url": "kafema.ru", "note": "свежеобжаренный кофе, мастер-классы; ТРЦ Европа"},
    {"name": "Русская трапеза", "category": "кафе",
     "address": "пл. Плеханова, 1", "vk": "russkaya_trapeza_48", "tg": None,
     "url": None, "note": "кулинарная ярмарка"},

    # ── Бары и пабы ───────────────────────────────────────────
    {"name": "Bucho Wine Bar", "category": "бар",
     "address": "ул. Зегеля, 2", "vk": None, "tg": "buchobar",
     "url": "buchobar.ru", "note": "винный бар, завтраки до 15:00"},
    {"name": "Салют", "category": "бар",
     "address": "ул. Интернациональная, 8", "vk": "salute_friends", "tg": "salute_place",
     "url": "salutebar.ru", "note": "бар, кофейня, бильярд, веранда"},
    {"name": "Синица", "category": "бар",
     "address": "ул. Фрунзе, 8", "vk": "sinitsa_bar", "tg": None,
     "url": None, "note": "крафтовый бар, 100+ пива"},
    {"name": "Braubauer", "category": "бар",
     "address": "ул. Советская, 30", "vk": "braubauer", "tg": None,
     "url": "braubauer.ru", "note": "сеть с своей пивоварней; Бехтеева, 1"},
    {"name": "Dublin", "category": "паб",
     "address": "Коммунальная пл., 9Б", "vk": "irpablip", "tg": None,
     "url": "dublin48.ru", "note": "ирландский паб"},
    {"name": "Тайга", "category": "бар",
     "address": "ул. Минская, 49А", "vk": None, "tg": None,
     "url": "тайга-липецк.рф", "note": "пивной ресторан с частной пивоварней"},
    {"name": "Беллиссимо", "category": "кафе-бар",
     "address": "пр. 60-летия СССР, 23Б", "vk": "bellissimo_lipetsk", "tg": None,
     "url": None, "note": "шашлыки и шоу-программа"},
    {"name": "BOCCA", "category": "бар",
     "address": "ул. Гагарина, 35а", "vk": "radio_bnb", "tg": None,
     "url": None, "note": "сеть BOCCA / NAMI / BECKY"},
    {"name": "NAMI", "category": "бар",
     "address": "ул. Ворошилова, 3", "vk": "radio_bnb", "tg": None,
     "url": None, "note": "сеть BOCCA / NAMI / BECKY"},
    {"name": "BECKY", "category": "бар",
     "address": "ул. Стаханова, 56/2", "vk": "radio_bnb", "tg": None,
     "url": None, "note": "сеть BOCCA / NAMI / BECKY"},

    # ── Ночные клубы и караоке ────────────────────────────────
    {"name": "Icon", "category": "клуб",
     "address": "ул. Советская, 64", "vk": "iconlipetsk", "tg": None,
     "url": None, "note": "самый большой клуб, концерты артистов"},
    {"name": "SV Больше чем бар", "category": "клуб",
     "address": "ул. Советская, 4", "vk": "svbar48", "tg": "svbar_48",
     "url": None, "note": "караоке, танцпол, до 5 утра"},
    {"name": "Belov", "category": "караоке",
     "address": "ул. Октябрьская, 28", "vk": "karaokebelov", "tg": None,
     "url": None, "note": "караоке-студия"},
    {"name": "Black White", "category": "караоке",
     "address": "ул. Космонавтов, 110", "vk": "bandw48", "tg": None,
     "url": None, "note": "караоке-клуб"},
    {"name": "КРК Мегаполис", "category": "клуб",
     "address": "ул. Московская, 75А", "vk": "v_megapolis", "tg": None,
     "url": "mega48.ru", "note": "боулинг, бильярд, караоке, концерты"},

    # ── Развлечения ───────────────────────────────────────────
    {"name": "ЧикиПарк", "category": "развлечения",
     "address": "ТРЦ Европа, Советская, 66", "vk": "chikipark_lipetsk", "tg": None,
     "url": "chikipark.ru", "note": "семейный парк, 2 этаж"},
    {"name": "Джунгли Сити", "category": "развлечения",
     "address": "ТРЦ L-Сити, ул. 50 лет НЛМК, 4А", "vk": "junglecity_lipetsk",
     "tg": "junglecitylipetsk", "url": None, "note": "активный отдых + ресторан"},
    {"name": "Боулинг Москва (Билли Бо)", "category": "развлечения",
     "address": "ТРЦ Москва, ул. Титова, 10", "vk": "billiboru", "tg": None,
     "url": "billibo.ru", "note": "7 дорожек, 3 этаж"},

    # ── Парки ─────────────────────────────────────────────────
    {"name": "Нижний парк", "category": "парк",
     "address": "Петровский пр., 2", "vk": "parki48lip", "tg": None,
     "url": "parki48lip.ru", "note": "крупнейший парк, бювет"},
    {"name": "Быханов сад", "category": "парк",
     "address": "ул. Гагарина, 70Б", "vk": "parki48lip", "tg": None,
     "url": "parki48lip.ru", "note": "исторический парк"},
    {"name": "Парк Победы", "category": "парк",
     "address": "пр. 60-летия СССР, 36", "vk": "parki48lip", "tg": None,
     "url": "parki48lip.ru", "note": "пробежки 5 вёрст по субботам"},
    {"name": "Парк Металлургов", "category": "парк",
     "address": "Левобережный округ", "vk": "parki48lip", "tg": None,
     "url": "parki48lip.ru", "note": "амфитеатр, велодорожки"},
    {"name": "Верхний парк", "category": "парк",
     "address": "бульвар Виктора Сорокина", "vk": None, "tg": None,
     "url": None, "note": "исторический парк-курорт, Петровский пруд"},

    # ── Культурные пространства ───────────────────────────────
    # «Прачечная» — отдельная площадка библиотеки, не то же самое, что
    # сама библиотека на Октябрьской. Здесь идут диафильмы, стендап, музыка.
    {"name": "Прачечная", "category": "культурное пространство",
     "address": "Заводская площадь, 9, 3 этаж", "vk": "vprachechnuyu", "tg": None,
     "url": None, "note": "культурное пространство библиотеки; диафильмы, музыка"},
    {"name": "Библиотека (культурное пространство)", "category": "библиотека",
     "address": "ул. Октябрьская, 28", "vk": "vbiblioteku", "tg": None,
     "url": None, "note": "основное здание, отдельно от «Прачечной»"},
    {"name": "Дом культуры «Рудничный»", "category": "дом культуры",
     "address": None, "vk": None, "tg": None,
     "url": None, "note": "концерты и кружки, адрес уточнить"},
    # Отдельный театр в Соколе — не путать с театром драмы им. Толстого
    {"name": "Драматический театр на Соколе", "category": "театр",
     "address": "пл. Константиновой, 3", "vk": None, "tg": None,
     "url": None, "note": "ДК Сокол, детские спектакли"},
    {"name": "Ресторан «Республика»", "category": "ресторан",
     "address": "ул. Ворошилова, 5", "vk": None, "tg": None,
     "url": None, "note": "место квизов БрейнСёрф"},
    # Кафе «Вобла» — место квизов Шейкер и БрейнСёрф, приходит из их постов.
    {"name": "Национальный центр «Россия»", "category": "выставочный центр",
     "address": None, "vk": None, "tg": None,
     "url": None, "note": "большие выставки; адрес уточнить"},
    {"name": "Кафе «Вобла»", "category": "кафе",
     "address": "ул. 8 марта, 36", "vk": None, "tg": None,
     "url": "lipeck.shakerquiz.ru", "note": "квизы и музыкальные баттлы"},
    {"name": "Ресторан «Под куполом»", "category": "ресторан",
     "address": None, "vk": None, "tg": None,
     "url": None, "note": "при Концерт Холле Мегаполис, адрес уточнить"},
]

#: Уникальные VK-сообщества → один источник на сообщество, не на заведение
VK_SOURCES: dict[str, list[str]] = {}
for _v in VENUES:
    if _v["vk"]:
        VK_SOURCES.setdefault(_v["vk"], []).append(_v["name"])

TG_SOURCES: dict[str, list[str]] = {}
for _v in VENUES:
    if _v.get("tg"):
        TG_SOURCES.setdefault(_v["tg"], []).append(_v["name"])
