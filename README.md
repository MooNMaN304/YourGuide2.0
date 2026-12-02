# YourGuide 2.0

Агрегатор событий Липецка: собирает афишу и новости из TG/ВК/сайтов, разбирает
их через LLM, публикует после подтверждения человеком.

Документация: **[PROJECT.md](PROJECT.md)** — архитектура, план, решения.
Схема данных: **[SCHEMA.md](SCHEMA.md)** — модели, связи, порядок создания таблиц.

## Текущий статус

**Этап 1 — сквозной ручеёк собран и проверен на живом источнике.**

- [x] Модели: Source, RawItem, Event, Venue, Category
- [x] Коллектор RSS (проверен на moe-lipetsk.ru — 10 записей)
- [x] Дедупликация по content_hash (повторный прогон: 0 новых из 10)
- [x] Префильтр (бесплатное отсечение мусора до LLM)
- [x] Трекер здоровья источников
- [x] LLM-клиент и схемы извлечения
- [ ] Заполнить OPENROUTER_API_KEY и прогнать LLM-часть
- [ ] Бот-редактор в Telegram

## Быстрый старт (локально, без Docker)

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows
pip install -r requirements.txt
cp .env.example .env            # заполнить OPENROUTER_API_KEY
python -m scripts.run_cycle     # один цикл: сбор → префильтр → LLM → БД
pytest -q
```

Локально по умолчанию SQLite (`yourguide.db`) — чтобы не зависеть от Docker.
Для боевого режима поставь в `.env` строку из `.env.example` (PostgreSQL).

## Быстрый старт (Docker)

```bash
docker compose up -d
docker compose exec app alembic upgrade head
docker compose exec app python -m src.main
```

> ⚠️ Docker Desktop на текущей машине не запускается (WSL2 в Stopped).
> Пока работаем на локальном Python + SQLite. Это не влияет на код:
> типы колонок адаптируются по диалекту (см. `src/db/types.py`).

## Структура

```
src/
├── models/      SQLAlchemy-модели (5 таблиц)
├── schemas/     pydantic-схемы для ответов LLM
├── collectors/  сбор сырья: rss (tg, vk, html — в планах)
├── pipeline/    префильтр, сохранение с дедупликацией
├── llm/         клиент OpenRouter, промпты
├── health/      статусы источников, правила алертов
└── db/          база, сессия, переносимые типы
scripts/
├── probe_rss.py   разведка: какие RSS Липецка живые
└── run_cycle.py   один полный цикл обработки
```

## Грабли, уже пойманные

- **Пустая строка в `.env` для int-поля** валит pydantic. Есть валидатор в `src/config.py`.
- **Новостной RSS не равно афиша.** moe-lipetsk.ru отдаёт 10 из 10 новостей,
  префильтр их пропускает — отсекать должен LLM-экстрактор, а не regex.
  Для афиш нужны отдельные источники (афиша-сайты, TG-каналы событий).
- **gorod48.ru отдаёт 403** на запросы без полноценного браузера — не тратить время,
  либо искать альтернативный доступ.
- **Ubuntu WSL2 в Stopped** → Docker Desktop не поднимается. Лечится `wsl --update`
  и перезагрузкой, но для разработки не блокирует (SQLite).
