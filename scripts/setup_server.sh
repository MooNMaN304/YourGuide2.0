#!/bin/bash
# Установка YourGuide 2.0 на немецкий сервер.
#
# Запуск на сервере от root:
#   bash -c "$(curl -fsSL https://raw.githubusercontent.com/MooNMaN304/YourGuide2.0/main/scripts/setup_server.sh)"
#
# Скрипт идемпотентен: повторный запуск не ломает уже установленное.
# Ничего не удаляет — только ставит и обновляет.

set -euo pipefail

REPO="https://github.com/MooNMaN304/YourGuide2.0.git"
APP_DIR="/opt/yourguide/app"
USER_NAME="yourguide"

log()  { echo -e "\n[$(date +%H:%M:%S)] $*"; }
fail() { echo -e "\n❌ $*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || fail "Запускать от root"

log "1/8. Проверка окружения"
. /etc/os-release
echo "  OS: $PRETTY_NAME"
echo "  RAM: $(free -h | awk '/^Mem:/{print $2}')"
echo "  Диск свободно: $(df -h / | awk 'NR==2{print $4}')"
command -v curl >/dev/null || apt install -y curl

log "2/8. Python 3.11"
if ! command -v python3.11 >/dev/null; then
  apt update
  apt install -y software-properties-common
  add-apt-repository -y ppa:deadsnakes/ppa
  apt update
  apt install -y python3.11 python3.11-venv python3.11-dev
fi
echo "  $(python3.11 --version)"

log "3/8. Базовые пакеты"
apt install -y git sqlite3 ufw >/dev/null
echo "  git: $(git --version)"

log "4/8. Пользователь приложения"
if ! id "$USER_NAME" &>/dev/null; then
  adduser --system --group --home /opt/yourguide "$USER_NAME"
  echo "  создан $USER_NAME"
else
  echo "  $USER_NAME уже есть"
fi

log "5/8. Код"
mkdir -p /opt/yourguide
chown "$USER_NAME:$USER_NAME" /opt/yourguide
if [ -d "$APP_DIR/.git" ]; then
  sudo -u "$USER_NAME" git -C "$APP_DIR" pull --ff-only
  echo "  обновлено"
else
  sudo -u "$USER_NAME" git clone "$REPO" "$APP_DIR"
fi

log "6/8. Виртуальное окружение"
if [ ! -d "$APP_DIR/.venv" ]; then
  sudo -u "$USER_NAME" python3.11 -m venv "$APP_DIR/.venv"
fi
sudo -u "$USER_NAME" "$APP_DIR/.venv/bin/pip" install --quiet --upgrade pip
sudo -u "$USER_NAME" "$APP_DIR/.venv/bin/pip" install --quiet -r "$APP_DIR/requirements.txt"
echo "  зависимостей установлено: $(sudo -u "$USER_NAME" "$APP_DIR/.venv/bin/pip" list | wc -l)"

log "7/8. .env"
if [ ! -f "$APP_DIR/.env" ]; then
  fail "Нет $APP_DIR/.env — сначала загрузи его через scp:
  scp .env root@<IP>:$APP_DIR/.env
  chown $USER_NAME:$USER_NAME $APP_DIR/.env && chmod 600 $APP_DIR/.env"
fi
chown "$USER_NAME:$USER_NAME" "$APP_DIR/.env"
chmod 600 "$APP_DIR/.env"
echo "  ключи в .env:"
sudo -u "$USER_NAME" grep -oE '^[A-Z_]+=' "$APP_DIR/.env" | tr -d '=' | sed 's/^/    /'

log "8/8. База и таблицы"
cd "$APP_DIR"
sudo -u "$USER_NAME" .venv/bin/python -m scripts.migrate_dev

log "Проверка сети"
for url in "https://openrouter.ai/api/v1/models:OpenRouter" \
           "https://api.telegram.org:Telegram" \
           "https://api.vk.com/method/users.get?v=5.199:VK"; do
  target="${url%:*}"
  label="${url##*:}"
  code=$(curl -s -o /dev/null -w "%{http_code}" --max-time 15 "$target" || echo "000")
  case "$code" in
    200|302) echo "  ✅ $label: $code" ;;
    *)       echo "  ⚠️  $label: $code" ;;
  esac
done

log "systemd-сервисы"
for svc in bot scheduler ingest; do
  case $svc in
    bot)       desc="YourGuide bot";       exec="python -m src.bot.main" ;;
    scheduler) desc="YourGuide scheduler"; exec="python -m src.main" ;;
    ingest)    desc="YourGuide ingest";    exec="python -m scripts.ingest_server --host 0.0.0.0 --port 8090" ;;
  esac
  cat > "/etc/systemd/system/yourguide-$svc.service" <<EOF
[Unit]
Description=$desc
After=network.target

[Service]
Type=simple
User=$USER_NAME
WorkingDirectory=$APP_DIR
Environment=PYTHONUNBUFFERED=1
ExecStart=$APP_DIR/.venv/bin/$exec
Restart=always
RestartSec=10
StandardOutput=append:/var/log/yourguide-$svc.log
StandardError=append:/var/log/yourguide-$svc.log

[Install]
WantedBy=multi-user.target
EOF
  echo "  yourguide-$svc.service"
done

systemctl daemon-reload
systemctl enable --now yourguide-bot yourguide-scheduler yourguide-ingest

log "Ждём 20 секунд и проверяем, что не упало"
sleep 20
for svc in bot scheduler ingest; do
  state=$(systemctl is-active "yourguide-$svc" || true)
  echo "  yourguide-$svc: $state"
  if [ "$state" != "active" ]; then
    echo "    --- последние строки лога ---"
    journalctl -u "yourguide-$svc" -n 10 --no-pager | sed 's/^/    /'
  fi
done

log "Память после запуска"
free -h | sed 's/^/  /'

log "Готово. Дальше:
  systemctl status yourguide-bot --no-pager
  journalctl -u yourguide-bot -f
  Написать боту в Telegram: /queue"
