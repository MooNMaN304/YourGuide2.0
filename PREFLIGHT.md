# Быстрая проверка серверов перед переносом

Две проверки: что доступно с сервера в Германии, и что стоит на
московском. Выполнять в SSH на соответствующем сервере.

---

## Часть 1. Немецкий сервер: проверить ДО переноса

Это решает, годится ли сервер вообще: нужны и OpenRouter, и Telegram.

```bash
# Модель доступна?
curl -s -o /dev/null -w "openrouter: %{http_code}\n" --max-time 15 https://openrouter.ai/api/v1/models

# Telegram доступен?
curl -s -o /dev/null -w "telegram: %{http_code}\n" --max-time 15 https://api.telegram.org

# VK доступен? (если нет — VK-сбор оставим на русском сервере)
curl -s -o /dev/null -w "vk: %{http_code}\n" --max-time 15 "https://api.vk.com/method/users.get?v=5.199"

# Скорость сети до OpenRouter
curl -o /dev/null -s -w "скорость: %{speed_download} байт/с\n" --max-time 20 \
  https://openrouter.ai/api/v1/models
```

**Ожидается:** openrouter `200`, telegram `302` или `200`, vk `200`.

**Если openrouter или telegram не 200** — этот сервер не подходит для
основного. Тогда: основной берём на другом хостинге, этот — как запасной.

### Ресурсы

```bash
free -h          # сколько памяти реально доступно
df -h /          # сколько диска
nproc            # сколько ядер
lsb_release -a   # версия Ubuntu
```

---

## Часть 2. Московский сервер: что там стоит

Подключение (с твоей машины):

```bash
ssh ubuntu@195.209.212.102
```

### 2.1. Что запущено

```bash
# Контейнеры
docker ps -a
docker compose ls 2>/dev/null

# Сервисы
systemctl list-units --type=service --state=running | grep -viE "ssh|systemd|dbus|network|udev|cron"

# Автозапуск
crontab -l 2>/dev/null
ls -la /etc/cron.d/ 2>/dev/null
systemctl list-timers --no-pager

# Что занимает место
df -h /
du -sh /opt/* /root/* /home/* 2>/dev/null | sort -h | tail -15
```

Прислать вывод — по нему видно, что удалять, а что оставить.

### 2.2. Ресурсы

```bash
free -h
df -h /
nproc
lsb_release -a
```

### 2.3. Сеть с московского сервера

Это ключевое: что доступно из России, а что нет.

```bash
curl -s -o /dev/null -w "openrouter: %{http_code}\n" --max-time 15 https://openrouter.ai/api/v1/models
curl -s -o /dev/null -w "telegram: %{http_code}\n" --max-time 15 https://api.telegram.org
curl -s -o /dev/null -w "mega48: %{http_code}\n" --max-time 15 https://mega48.ru/
curl -s -o /dev/null -w "liptur: %{http_code}\n" --max-time 15 https://liptur.ru/program/
```

**Ожидается:** openrouter `403` (или таймаут), telegram таймаут,
mega48 и liptur `200`.

Если openrouter вдруг `200` — на сервере прокси, и это надо учесть.

### 2.4. Что такое ai-gateway

Если контейнер `ai-gateway` есть — посмотреть, что он делает,
прежде чем решать его судьбу:

```bash
docker inspect ai-gateway --format '{{.Config.Env}}' | tr ',' '\n' | grep -iE "url|proxy|openrouter|api" | sed -E 's/(KEY|TOKEN)=.*/\1=***/'
docker logs --tail 20 ai-gateway
docker port ai-gateway
```

Проверить, работает ли прокси:

```bash
curl -s -o /dev/null -w "via proxy: %{http_code}\n" --max-time 15 http://127.0.0.1:8080/v1/models
```

### 2.5. Бекап перед любой очисткой

**Обязательно до удаления чего-либо.**

```bash
# Если база в контейнере
docker exec cinema-postgres pg_dump -U postgres > ~/old-project-db.sql

# Проверить, что бекап не пустой
ls -lh ~/old-project-db.sql
head -20 ~/old-project-db.sql
```

Если база не нужна совсем — оставить бекап всё равно: он весит немного,
а «вдруг понадобится» случается.

---

## Часть 3. Что прислать

Скопировать вывод четырёх групп:

1. **Немецкий:** четыре `curl` + `free -h` + `df -h /`
2. **Московский, что запущено:** `docker ps -a` + `systemctl list-units`
3. **Московский, сеть:** четыре `curl`
4. **ai-gateway:** `docker inspect` (без ключей) + `curl` через прокси

По этим данным решим:
- какой сервер основной
- что на московском удалить, а что оставить
- нужен ли прокси для OpenRouter
- хватает ли ресурсов
