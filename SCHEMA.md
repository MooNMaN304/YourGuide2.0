# Схема данных YourGuide 2.0

Прочитать вместе с PROJECT.md. Здесь — только модели и связи, чтобы держать в голове.

## Картинка целиком

```
   ┌──────────┐                              ┌──────────┐
   │ Category │                              │  Venue   │
   └────┬─────┘                              └────┬─────┘
        │ 1                                       │ 1
        │                                         │
        │ N                                       │ N
   ┌────▼─────────────────────────────────────────▼────┐
   │                       Event                        │
   │  title, starts_at, ends_at, price, confidence...   │
   └───┬───────────────────────────────────────────┬────┘
       │ N                                         │ 1
       │                                           │
       │ (event_sources)                           │ (Post.event_id)
       │                                           │ N
       │ N                                         ▼
   ┌───▼──────┐                              ┌──────────┐
   │ RawItem  │                              │   Post   │
   └───┬──────┘                              └────┬─────┘
       │ N                                        │ N
       │                                          │ (post_channels)
       │ 1                                        │ N
   ┌───▼──────┐                              ┌────▼─────┐
   │  Source  │                              │ Channel  │
   └──────────┘                              └──────────┘

   Event      N ─── N   RawItem      через event_sources
   Post       N ─── N   Channel      через post_channels
   Source     1 ─── N   RawItem
   Venue      1 ─── N   Event
   Category   1 ─── N   Event        (+ самоссылка parent_id: дерево категорий)
   Category   1 ─── N   Category     parent_id → Category.id
   Event      1 ─── N   Post
```

## Порядок создания таблиц

Важен для внешних ключей и миграций:

1. `category`   (самоссылка parent_id, FK на самого себя — создаётся nullable)
2. `venue`
3. `source`
4. `channel`
5. `raw_item`   (FK → source)
6. `event`      (FK → venue, category)
7. `event_sources`  (FK → event, raw_item)          ассоциативная
8. `post`       (FK → event)
9. `post_channels`  (FK → post, channel)            ассоциативная

## Минимум полей на Этап 1

Чтобы не утонуть, на первом этапе создаём только:

```
source      id, kind, name, url, external_id, poll_interval_min, is_active, health-поля
raw_item    id, source_id, content_hash UNIQUE, raw_text, raw_html, published_at,
            fetched_at, status, error, cost_usd
event       id, title, description, starts_at, ends_at, city, price_min, price_max,
            price_note, source_url, confidence, needs_review, status
category    id, slug, name
venue       id, name, address, city
```

`post`, `channel`, `event_sources`, `post_channels` — Этап 2 и 4. Не создаём раньше,
чтобы не тащить пустые таблицы.

## Ключевые инварианты

- `raw_item.content_hash` UNIQUE → дубль не попадёт в базу даже при повторном опросе.
- `raw_item` никогда не обновляется после обработки (только status/error/cost_usd).
  Это позволяет переизвлечь событие другой моделью без повторного похода к источнику.
- `event_sources` доказывает дедупликацию: одно событие из 3 групп = 1 Event + 3 RawItem.
- `event.status` не переходит из `rejected` обратно в `draft` автоматически.
- `category.slug` UNIQUE, `venue (name, city)` UNIQUE — защита от размножения сущностей.
