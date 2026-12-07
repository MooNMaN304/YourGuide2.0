#!/bin/bash
# Что занимает место на сервере. Только читает, ничего не удаляет.
#
#   bash -c "$(curl -fsSL https://raw.githubusercontent.com/MooNMaN304/YourGuide2.0/main/scripts/disk_report.sh)"

echo "════════════════════════════════════════"
echo " ДИСК: $(hostname)"
echo "════════════════════════════════════════"
df -h / | tail -1

echo -e "\n─── Топ директорий в / (без /proc /sys) ───"
du -xh --max-depth=1 / 2>/dev/null | sort -h | tail -15

echo -e "\n─── /var ───"
du -xh --max-depth=1 /var 2>/dev/null | sort -h | tail -10

echo -e "\n─── /opt и /home ───"
du -xh --max-depth=2 /opt /home /root 2>/dev/null | sort -h | tail -15

echo -e "\n─── Docker ───"
if command -v docker >/dev/null 2>&1; then
  docker system df 2>/dev/null
  echo "контейнеры:"
  docker ps -a --format "  {{.Names}} {{.Status}} {{.Size}}" 2>/dev/null
  echo "образы:"
  docker images --format "  {{.Repository}}:{{.Tag}} {{.Size}}" 2>/dev/null | head -20
  echo "тома:"
  docker volume ls -q 2>/dev/null | head -20
else
  echo "docker не установлен"
fi

echo -e "\n─── Логи ───"
journalctl --disk-usage 2>/dev/null
du -sh /var/log 2>/dev/null
ls -lhS /var/log/*.log 2>/dev/null | head -5

echo -e "\n─── Крупные файлы (100 МБ+) ───"
find / -xdev -type f -size +100M 2>/dev/null | head -20 | while read -r f; do
  echo "  $(du -h "$f" 2>/dev/null | cut -f1)  $f"
done

echo -e "\n─── Кеши пакетов ───"
du -sh /var/cache/apt 2>/dev/null

echo -e "\n════════════════════════════════════════"
