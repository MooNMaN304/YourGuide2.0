# Перенос YourGuide 2.0 на серверы

Проверено на этой машине: **без VPN VK и все российские сайты открываются,
OpenRouter и Telegram — нет**. Отсюда схема разделения.

## Схема

```
┌──────────────────────────┐        ┌───────────────────────────┐
│ РУССКИЙ СЕРВЕР           │        │ ОСНОВНОЙ СЕРВЕР           │
│ (уже есть, 206 ₽/мес)    │        │ (DE-BUDGET-2, ~450 ₽/мес) │
│                          │        │                           │
│ • парсит mega48.ru       │  HTTP  │ • PostgreSQL (главная БД) │
│ • парсит liptur.ru       │ ─────▶ │ • LLM через OpenRouter    │
│ • парсит театры, парки   │  POST  │ • дедуп, категории        │
│ • VK API (тоже можно)    │        │ • бот @VaskoTobaskoBot    │
│                          │        │ • публикация в канал      │
│ НЕ вызывает модель       │        │ • планировщик             │
│ НЕ пишет в БД            │        │ • алерты и отчёт в TG     │
└──────────────────────────┘        └───────────────────────────┘
```

Почему Telegram на основном: он там недоступен без VPN, а бот обязан
работать круглосуточно. Русский сервер боту не нужен.

Почему БД на основном: дедуп, бот и планировщик пишут одновременно.
Две базы = две афиши, которые не видят друг друга.

---

## Часть 0. Подготовка (делается здесь, на Windows)

```bash
# 15. Убедиться, что всё запушено
git status                 # должно быть "nothing to commit"
git log --oneline -3
```

Если есть незакоммиченное — закоммитить и запушить. Сервер заберёт код из git.

---

## Часть 1. Основной сервер (Германия)

### 1.1. Что понадобится от тебя

- IP сервера и пароль root (придёт в панели хостера)
- Сгенерировать новый `PARSER_TOKEN` (общий секрет для приёма сырья)
- Проверить, что с сервера доступен OpenRouter

### 1.2. Первичная настройка

```bash
ssh root@<IP_ОСНОВНОГО>

# Обновление и базовые пакеты
apt update && apt upgrade -y
apt install -y python3.11 python3.11-venv python3-pip postgresql git ufw fail2ban

# Файрвол: наружу только SSH и приём сырья
ufw allow OpenSSH
ufw allow 8090/tcp
ufw enable
```

### 1.3. PostgreSQL

```bash
sudo -u postgres psql <<'SQL'
CREATE USER yourguide WITH PASSWORD 'ЗАМЕНИ_ЭТОТ_ПАРОЛЬ';
CREATE DATABASE yourguide OWNER yourguide;
GRANT ALL PRIVILEGES ON DATABASE yourguide TO yourguide;
SQL
```

### 1.4. Код

```bash
adduser --system --group yourguide
mkdir -p /opt/yourguide && chown yourguide:yourguide /opt/yourguide
sudo -u yourguide git clone https://github.com/MooNMaN304/YourGuide2.0.git /opt/yourguide/app
cd /opt/yourguide/app
sudo -u yourguide python3.11 -m venv .venv
sudo -u yourguide .venv/bin/pip install -r requirements.txt
```

### 1.5. .env

Скопировать локальный `.env` и заменить три вещи:

```
DATABASE_URL=postgresql+psycopg://yourguide:ПАРОЛЬ@localhost:5432/yourguide
ENV=prod
PARSER_TOKEN=<новый_секрет>
PARSER_URL=http://<IP_РУССКОГО_СЕРВЕРА>:8090
```

Остальное (ключи VK, OpenRouter, бот, канал) переносится как есть.

```bash
sudo -u yourguide chmod 600 .env
```

### 1.6. Таблицы

```bash
sudo -u yourguide .venv/bin/python -m scripts.migrate_dev
```

> На PostgreSQL `alembic upgrade head` — правильнее, но миграции ещё
> не все актуальны. На первом переносе достаточно `migrate_dev` +
> `create_all`, которые создают недостающее.

### 1.7. Проверка ДО запуска сервисов

```bash
# Модель доступна?
sudo -u yourguide .venv/bin/python -c \
  "import httpx; print(httpx.get('https://openrouter.ai/api/v1/models', timeout=15).status_code)"
# Ожидается: 200

# Telegram доступен?
sudo -u yourguide .venv/bin/python -c \
  "import httpx; print(httpx.get('https://api.telegram.org', timeout=15).status_code)"
# Ожидается: 302 или 200

# БД видна?
sudo -u yourguide .venv/bin/python -m src.main --report
```

**Если OpenRouter или Telegram недоступны — этот сервер не подходит.**
Нужен другой хостинг (проверить до оплаты на месяц).

### 1.8. systemd: три сервиса

`/etc/systemd/system/yourguide-scheduler.service`:

```ini
[Unit]
Description=YourGuide scheduler
After=network.target postgresql.service

[Service]
Type=simple
User=yourguide
WorkingDirectory=/opt/yourguide/app
Environment=PYTHONUNBUFFERED=1
ExecStart=/opt/yourguide/app/.venv/bin/python -m src.main
Restart=always
RestartSec=10
StandardOutput=append:/var/log/yourguide-scheduler.log
StandardError=append:/var/log/yourguide-scheduler.log

[Install]
WantedBy=multi-user.target
```

`/etc/systemd/system/yourguide-bot.service`:

```ini
[Unit]
Description=YourGuide bot
After=network.target postgresql.service

[Service]
Type=simple
User=yourguide
WorkingDirectory=/opt/yourguide/app
Environment=PYTHONUNBUFFERED=1
ExecStart=/opt/yourguide/app/.venv/bin/python -m src.bot.main
Restart=always
RestartSec=10
StandardOutput=append:/var/log/yourguide-bot.log
StandardError=append:/var/log/yourguide-bot.log

[Install]
WantedBy=multi-user.target
```

`/etc/systemd/system/yourguide-ingest.service`:

```ini
[Unit]
Description=YourGuide ingest server
After=network.target postgresql.service

[Service]
Type=simple
User=yourguide
WorkingDirectory=/opt/yourguide/app
Environment=PYTHONUNBUFFERED=1
ExecStart=/opt/yourguide/app/.venv/bin/python -m scripts.ingest_server --host 0.0.0.0 --port 8090
Restart=always
RestartSec=10
StandardOutput=append:/var/log/yourguide-ingest.log
StandardError=append:/var/log/yourguide-ingest.log

[Install]
WantedBy=multi-user.target
```

Запуск:

```bash
systemctl daemon-reload
systemctl enable --now yourguide-scheduler yourguide-bot yourguide-ingest
systemctl status yourguide-scheduler --no-pager
journalctl -u yourguide-bot -n 20 --no-pager
```

### 1.9. Бекап базы

`/etc/cron.daily/yourguide-backup`:

```bash
#!/bin/bash
mkdir -p /var/backups/yourguide
sudo -u postgres pg_dump yourguide | gzip > /var/backups/yourguide/$(date +%F).sql.gz
find /var/backups/yourguide -name "*.sql.gz" -mtime +14 -delete
```

```bash
chmod +x /etc/cron.daily/yourguide-backup
```

---

## Часть 2. Русский сервер (коллектор)

### 2.1. Очистка от прошлого проекта

**До удаления посмотреть, что там:** оно может пригодиться.

```bash
ssh root@<IP_РУССКОГО>
docker ps -a                     # что стояло
docker compose ls                # какие стеки
systemctl list-units --type=service --state=running | grep -iE "bot|cinema|film"
crontab -l
ls /opt /root                     # где код
```

Сначала **выключить** старое, чтобы не мешало, но не удалять:

```bash
docker compose -f /path/to/old/docker-compose.yml down
```

Удалять — только когда основной сервер заработает и ты убедишься, что
проект фильмов больше не нужен. Базу старого проекта (`cnema-postgres`)
сначала забекапить:

```bash
docker exec cinema-postgres pg_dump -U postgres > /root/old-project-db.sql
```

**Проверить перед выключением `ai-gateway`:** он может быть прокси к
OpenRouter, и если с русского сервера OpenRouter недоступен напрямую,
этот прокси может пригодиться.

### 2.2. Установка коллектора

```bash
apt update && apt install -y python3.11 python3.11-venv git

adduser --system --group yourguide
mkdir -p /opt/yourguide-collector && chown yourguide:yourguide /opt/yourguide-collector
sudo -u yourguide git clone https://github.com/MooNMaN304/YourGuide2.0.git /opt/yourguide-collector/app
cd /opt/yourguide-collector/app
sudo -u yourguide python3.11 -m venv .venv
sudo -u yourguide .venv/bin/pip install -r requirements.txt
```

### 2.3. .env коллектора

Коллектору нужен минимум:

```
PARSER_URL=http://<IP_ОСНОВНОГО>:8090
PARSER_TOKEN=<тот_же_секрет_что_на_основном>
VK_SERVICE_TOKEN=<ключ VK>
ENV=prod
```

Базы на русском сервере нет — это осознанно.

### 2.4. Список сайтов

Отредактировать `scripts/parser_agent.py`, заполнить `RU_SITES`:

```python
RU_SITES = [
    {"name": "mega48.ru", "url": "https://mega48.ru/feed", "kind": "rss"},
    {"name": "liptur.ru", "url": "https://liptur.ru/program/", "kind": "html"},
]
```

Точные адреса RSS проверить на место: у части сайтов ленты нет, и нужен
HTML-коллектор (`src/collectors/web.py` — ещё не написан).

### 2.5. Запуск по расписанию

`/etc/systemd/system/yourguide-collector.service`:

```ini
[Unit]
Description=YourGuide collector (RU)
After=network.target

[Service]
Type=simple
User=yourguide
WorkingDirectory=/opt/yourguide-collector/app
ExecStart=/opt/yourguide-collector/app/.venv/bin/python -m scripts.parser_agent --push
Restart=on-failure
RestartSec=60
```

`/etc/systemd/system/yourguide-collector.timer`:

```ini
[Unit]
Description=Collect RU sites hourly

[Timer]
OnCalendar=hourly
Persistent=true

[Install]
WantedBy=timers.target
```

```bash
systemctl daemon-reload
systemctl enable --now yourguide-collector.timer
systemctl list-timers | grep yourguide
```

`Persistent=true` важно: если сервер лежал, пропущенный запуск
выполнится при подъёме.

### 2.6. Проверка связки

```bash
# На основном
curl http://127.0.0.1:8090/health

# На русском — собрать и отправить
sudo -u yourguide .venv/bin/python -m scripts.parser_agent --dry-run   # сначала без отправки
sudo -u yourguide .venv/bin/python -m scripts.parser_agent --push
```

Ожидается на основном в логе: `Записано: N, дублей: 0`.
Повторный запуск — `Записано: 0, дублей: N`.

---

## Часть 3. Миграция базы по��

Если важны накопленные события (173 события, 363 поста):

```bash
# На Windows: выгрузить
cd C:/Users/User/Desktop/programmer/YourGuide2.0
python -m scripts.export_db --out dump.json

# Перенести файл
scp dump.json root@<IP_ОСНОВНОГО>:/tmp/

# На основном: залить
sudo -u yourguide .venv/bin/python -m scripts.import_db --in /tmp/dump.json
```

Скрипт экспорта/импорта — **ещё не написан**, это отдельная задача.

Альтернатива для первого запуска: начать с чистой базы. Источники
восстановятся из справочника (`scripts/seed_venues.py` + аудит),
события соберутся заново. Потеряется только очередь на публикацию.

---

## Часть 4. Агент-наблюдатель (по желанию, позже)

Идея: Hermes на сервере, с которым переписываешься в TG.

**Что уже есть бесплатно:** планировщик присылает алерты при поломке
источника, падении сбора и дневной отчёт в 21:00. Это покрывает 80%
«следить, что всё ок».

**Чего стоит добавить агента:**

- память: агент + модель ~300-500 МБ на 2 ГБ сервере — заметно
- доступ к LLM: серверу и так нужен OpenRouter, но агент тратит токены постоянно
- риск: агент с root-правами может выполнить неверную команду

**Порядок:** сначала пожить с алертами неделю, записать вопросы, на
которые хотелось бы спросить сервер словами. Если вопросы повторяются —
делать маленького агента с узким набором команд (проверить статусы,
перезапустить сервис, показать лог), а не с полным доступом.

---

## Порядок работы

1. **Сейчас:** проверить, что сервер в Германии видит OpenRouter и Telegram
   (сделать до оплаты на месяц — многие хостеры дают тестовый период)
2. **Потом:** основной сервер — PostgreSQL, код, systemd, бот оживает
3. **Потом:** база — либо перенос, либо начать с чистой
4. **Потом:** русский сервер — почистить старое, поставить коллектор
5. **Последним:** HTML-коллектор для сайтов без RSS и заполнение RU_SITES

Перенос основного сервера — < 1 часа. Русский коллектор — ещё час.
