# Развёртывание на немецком сервере (vm180778)

Сервер: 1 vCPU, 957 МБ RAM, 20 ГБ диска (17 занято).
Ubuntu 22.04. Стоит старый проект (кино) — 9 контейнеров.

**Решение по базе: остаёмся на SQLite, не PostgreSQL.**
Причина: PostgreSQL занимает ~150 МБ, а свободной памяти 253 МБ.
Для старта SQLite хватает (WAL включён, бот и сборщик работают
одновременно). Переедем на Postgres, когда увеличим тариф.

---

## Часть 1. Освободить место

Посмотреть, что занимает 17 ГБ:

```bash
docker system df
journalctl --disk-usage
du -sh /var/lib/docker/volumes/* 2>/dev/null | sort -h | tail -10
du -sh /opt/* /root/* /home/* 2>/dev/null | sort -h | tail -10
```

### Что удалить

**1. Логи systemd** — часто гигабайты:

```bash
journalctl --vacuum-size=200M
```

**2. Неиспользуемые образы:**

```bash
docker image prune -a -f
docker builder prune -f
```

> `image prune -a` удалит образы остановленных контейнеров. Старый
> кино-проект после этого не запустится без пересборки — если он больше
> не нужен, это как раз то, что надо.

### Сначала бекап, потом удаление

```bash
docker exec cinema-postgres pg_dump -U postgres > /root/old-cinema-db.sql
ls -lh /root/old-cinema-db.sql
head -5 /root/old-cinema-db.sql
```

Файл не пустой — только тогда можно останавливать.

### Остановить старый проект

```bash
docker stop cinema-postgres telegram_bot_redis ai-gateway loki node_exporter
docker update --restart=no cinema-postgres telegram_bot_redis ai-gateway loki node_exporter
```

`restart=no` важно: иначе после перезагрузки контейнеры поднимутся и
снова займут память.

Мониторинг (loki, node_exporter) выключаем — он был для старого проекта,
а на 1 ГБ памяти только мешает.

**Цель: освободить 5+ ГБ и ~400 МБ памяти.**

Проверить после:

```bash
df -h /
free -h
```

---

## Часть 2. Установка

### 2.1. Python 3.11

В Ubuntu 22.04 по умолчанию Python 3.10 — нам нужен 3.11.

```bash
apt update
apt install -y software-properties-common
add-apt-repository -y ppa:deadsnakes/ppa
apt update
apt install -y python3.11 python3.11-venv git sqlite3
python3.11 --version
```

### 2.2. Код

```bash
adduser --system --group --home /opt/yourguide yourguide
cd /opt/yourguide
sudo -u yourguide git clone https://github.com/MooNMaN304/YourGuide2.0.git app
cd app
sudo -u yourguide python3.11 -m venv .venv
sudo -u yourguide .venv/bin/pip install --upgrade pip
sudo -u yourguide .venv/bin/pip install -r requirements.txt
du -sh .venv
```

### 2.3. .env

На Windows:

```bash
scp C:/Users/User/Desktop/programmer/YourGuide2.0/.env root@<IP>:/opt/yourguide/app/.env
```

На сервере:

```bash
chown yourguide:yourguide /opt/yourguide/app/.env
chmod 600 /opt/yourguide/app/.env
sudo -u yourguide grep -oE '^[A-Z_]+=' /opt/yourguide/app/.env | tr -d '='
```

Должно быть: DATABASE_URL, OPENROUTER_API_KEY, VK_SERVICE_TOKEN, BOT_TOKEN,
ADMIN_CHAT_ID, PUBLISH_CHANNEL_ID, PARSER_TOKEN.

### 2.4. База

```bash
cd /opt/yourguide/app
sudo -u yourguide .venv/bin/python -m scripts.migrate_dev
sudo -u yourguide ls -lh yourguide.db
```

### 2.5. Перенос данных

На Windows:

```bash
cd C:/Users/User/Desktop/programmer/YourGuide2.0
.venv/Scripts/python.exe -m scripts.export_db --out dump.json
scp dump.json root@<IP>:/tmp/dump.json
```

На сервере:

```bash
cd /opt/yourguide/app
sudo -u yourguide .venv/bin/python -m scripts.import_db --in /tmp/dump.json
rm /tmp/dump.json
```

Ожидается: 173 события, 65 заведений, 59 источников.

### 2.6. Проверка до запуска сервиса

```bash
sudo -u yourguide .venv/bin/python -m src.main --report
```

---

## Часть 3. systemd

Три файла в `/etc/systemd/system/`.

**yourguide-bot.service**

```ini
[Unit]
Description=YourGuide bot
After=network.target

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

**yourguide-scheduler.service**

```ini
[Unit]
Description=YourGuide scheduler
After=network.target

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

**yourguide-ingest.service**

```ini
[Unit]
Description=YourGuide ingest
After=network.target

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

Создать сразу все три:

```bash
cat > /etc/systemd/system/yourguide-bot.service <<'EOF'
[Unit]
Description=YourGuide bot
After=network.target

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
EOF
systemctl daemon-reload
systemctl enable --now yourguide-bot
```

Аналогично для двух других (заменить описание и ExecStart).

### Проверка — обязательна

```bash
sleep 60
systemctl status yourguide-bot --no-pager
journalctl -u yourguide-bot -n 30 --no-pager
free -h
```

Сервис может стартовать и упасть через минуту. Смотреть логи, а не только
`Active: active`.

Памяти должно остаться не меньше 100 МБ.

---

## Часть 4. Файрвол

```bash
apt install -y ufw
ufw allow OpenSSH
# Порт приёма — только для IP русского сервера
ufw allow from 195.209.212.102 to any port 8090
ufw enable
ufw status
```

---

## Часть 5. Бекап

`/etc/cron.daily/yourguide-backup`:

```bash
cat > /etc/cron.daily/yourguide-backup <<'EOF'
#!/bin/bash
mkdir -p /var/backups/yourguide
sqlite3 /opt/yourguide/app/yourguide.db ".backup /tmp/yg.db"
gzip -c /tmp/yg.db > /var/backups/yourguide/$(date +%F).db.gz
rm -f /tmp/yg.db
find /var/backups/yourguide -name "*.db.gz" -mtime +7 -delete
EOF
chmod +x /etc/cron.daily/yourguide-backup
```

7 дней × ~2 МБ = 14 МБ.

---

## Часть 6. Русский сервер (коллектор)

На `195.209.212.102` сейчас работают: celery_worker, browserless,
prometheus, loki, cadvisor, node_exporter. Памяти свободно 233 МБ,
диска 3.9 ГБ.

### 6.1. Что выключить

`browserless` (Chrome в контейнере) — самый тяжёлый, eat 300-500 МБ.
Для коллектора он не нужен: наших сайтов парсим через httpx.

```bash
docker stop telegram_bot_celery_worker telegram_bot_browserless cadvisor prometheus loki node_exporter promtail
docker update --restart=no telegram_bot_celery_worker telegram_bot_browserless cadvisor prometheus loki node_exporter promtail
```

Если кино-проект больше не нужен — удалить совсем:

```bash
docker rm -f telegram_bot_celery_worker telegram_bot_browserless cadvisor prometheus loki node_exporter promtail
```

**Проверить свободное место и память после:**

```bash
free -h
df -h /
```

### 6.2. Коллектор

```bash
apt update
apt install -y software-properties-common
add-apt-repository -y ppa:deadsnakes/ppa
apt update
apt install -y python3.11 python3.11-venv git

sudo adduser --system --group --home /opt/yg-collector ygcollector
cd /opt/yg-collector
sudo -u ygcollector git clone https://github.com/MooNMaN304/YourGuide2.0.git app
cd app
sudo -u ygcollector python3.11 -m venv .venv
sudo -u ygcollector .venv/bin/pip install -r requirements.txt
```

`.env` коллектора — только нужное:

```bash
cat > /opt/yg-collector/app/.env <<'EOF'
ENV=prod
LOG_LEVEL=INFO
PARSER_URL=http://<IP_НЕМЕЦКОГО>:8090
PARSER_TOKEN=<тот_же_секрет>
VK_SERVICE_TOKEN=<ключ VK>
EOF
chown ygcollector:ygcollector /opt/yg-collector/app/.env
chmod 600 /opt/yg-collector/app/.env
```

### 6.3. Список сайтов

Отредактировать `scripts/parser_agent.py`, заполнить `RU_SITES`.
Проверить, есть ли у сайтов RSS:

```bash
curl -s -o /dev/null -w "%{http_code}\n" https://mega48.ru/rss
curl -s -o /dev/null -w "%{http_code}\n" https://liptur.ru/rss
```

Если RSS нет — нужен HTML-коллектор (ещё не написан).

### 6.4. Таймер

`/etc/systemd/system/yg-collector.service`:

```ini
[Unit]
Description=YourGuide RU collector
After=network.target

[Service]
Type=oneshot
User=ygcollector
WorkingDirectory=/opt/yg-collector/app
ExecStart=/opt/yg-collector/app/.venv/bin/python -m scripts.parser_agent --push
```

`/etc/systemd/system/yg-collector.timer`:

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
systemctl enable --now yg-collector.timer
systemctl list-timers | grep yg-collector
```

`Persistent=true`: пропущенный при лежащем сервере запуск выполнится
при подъёме.

---

## Порядок

1. Немецкий: освободить место, бекап, остановить старое
2. Немецкий: Python 3.11, код, .env, база, перенос данных
3. Немецкий: systemd, запуск, **проверка логов через минуту**
4. Немецкий: файрвол, бекап
5. Русский: выключить старое, поставить коллектор
6. Русский: заполнить RU_SITES, включить таймер

Каждый шаг с проверкой. Если что-то не так — останавливаемся.
