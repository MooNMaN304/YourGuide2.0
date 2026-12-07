#!/bin/bash
# Диагностика сервера YourGuide. Собирает всё, что нужно для разбора.
#
# Запуск:
#   bash -c "$(curl -fsSL https://raw.githubusercontent.com/MooNMaN304/YourGuide2.0/main/scripts/diagnose.sh)"
#
# Секреты не выводит: ключи заменяются на ***.

APP_DIR="/opt/yourguide/app"
echo "════════════════════════════════════════════"
echo " ДИАГНОСТИКА $(hostname) — $(date '+%d.%m %H:%M')"
echo "════════════════════════════════════════════"

echo -e "\n─── Система ───"
. /etc/os-release 2>/dev/null && echo "OS: $PRETTY_NAME"
echo "Ядер: $(nproc)"
free -h
df -h / | tail -1

echo -e "\n─── Сеть до сервисов ───"
for pair in "https://openrouter.ai/api/v1/models|OpenRouter" \
            "https://api.telegram.org|Telegram" \
            "https://api.vk.com/method/users.get?v=5.199|VK"; do
  url="${pair%|*}"; name="${pair##*|}"
  code=$(curl -s -o /dev/null -w "%{http_code}" --max-time 12 "$url" 2>/dev/null || echo "000")
  echo "$name: $code"
done

echo -e "\n─── Сервисы YourGuide ───"
for svc in bot scheduler ingest; do
  if systemctl list-unit-files | grep -q "yourguide-$svc.service"; then
    state=$(systemctl is-active "yourguide-$svc" 2>/dev/null || echo "unknown")
    enabled=$(systemctl is-enabled "yourguide-$svc" 2>/dev/null || echo "?")
    echo "yourguide-$svc: $state (автозапуск: $enabled)"
  else
    echo "yourguide-$svc: НЕ УСТАНОВЛЕН"
  fi
done

echo -e "\n─── Последние 15 строк лога бота ───"
journalctl -u yourguide-bot -n 15 --no-pager 2>/dev/null | cut -c1-160 || echo "нет логов"

echo -e "\n─── Последние 15 строк лога планировщика ───"
journalctl -u yourguide-scheduler -n 15 --no-pager 2>/dev/null | cut -c1-160 || echo "нет логов"

echo -e "\n─── Ошибки за сутки (все сервисы) ───"
journalctl -u yourguide-bot -u yourguide-scheduler -u yourguide-ingest \
  --since "24 hours ago" --no-pager 2>/dev/null | grep -iE "error|traceback|exception|critical" | tail -10 | cut -c1-160 || echo "ошибок нет"

echo -e "\n─── База ───"
if [ -f "$APP_DIR/yourguide.db" ]; then
  echo "Файл: $(du -h "$APP_DIR/yourguide.db" | cut -f1)"
  sqlite3 "$APP_DIR/yourguide.db" <<'SQL' 2>/dev/null || echo "sqlite3 не установлен"
.mode list
SELECT '  событий: ' || COUNT(*) FROM event;
SELECT '  в очереди: ' || COUNT(*) FROM event WHERE status='DRAFT' AND starts_at >= datetime('now');
SELECT '  опубликовано: ' || COUNT(*) FROM event WHERE status='PUBLISHED';
SELECT '  постов: ' || COUNT(*) FROM raw_item;
SELECT '  источников: ' || COUNT(*) FROM source;
SELECT '  потрачено: $' || ROUND(COALESCE(SUM(cost_usd),0),4) FROM raw_item;
SQL
else
  echo "базы нет: $APP_DIR/yourguide.db"
fi

echo -e "\n─── Порт приёма сырья ───"
ss -tlnp 2>/dev/null | grep -E ":8090" || echo "8090 не слушается"

echo -e "\n─── .env (только имена ключей) ───"
if [ -f "$APP_DIR/.env" ]; then
  grep -oE '^[A-Z_]+=' "$APP_DIR/.env" 2>/dev/null | tr -d '=' | sed 's/^/  /' || \
    sudo -u yourguide grep -oE '^[A-Z_]+=' "$APP_DIR/.env" | tr -d '=' | sed 's/^/  /'
else
  echo "  .env НЕТ"
fi

echo -e "\n════════════════════════════════════════════"
