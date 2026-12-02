#!/usr/bin/env bash
# Установка Instagram Autopilot на сервер одной командой.
# Запуск:  curl -fsSL https://raw.githubusercontent.com/sergosilach230-blip/instagram-autopilot/main/install.sh | sudo bash
set -e
REPO="https://github.com/sergosilach230-blip/instagram-autopilot.git"
DIR="/opt/instagram-autopilot"

if [ "$(id -u)" -ne 0 ]; then echo "Запустите от root (через sudo)"; exit 1; fi

echo "==> Устанавливаю git и Docker (если их нет)…"
if ! command -v git >/dev/null; then
  (apt-get update -y && apt-get install -y git curl) || dnf install -y git curl || yum install -y git curl
fi
if ! command -v docker >/dev/null; then curl -fsSL https://get.docker.com | sh; fi
systemctl enable --now docker >/dev/null 2>&1 || true

echo "==> Скачиваю приложение…"
if [ -d "$DIR/.git" ]; then
  # тема сайта хранится на сервере и не должна мешать обновлению
  git -C "$DIR" checkout -- config/theme.json 2>/dev/null || true
  git -C "$DIR" pull --ff-only
else
  git clone "$REPO" "$DIR"
fi
cd "$DIR"

if [ ! -f .env ]; then
  IP=$(curl -fsS https://api.ipify.org || hostname -I | awk '{print $1}')
  DOMAIN="${IP//./-}.sslip.io"
  PASS=$(tr -dc 'a-zA-Z0-9' </dev/urandom | head -c 12)
  VERIFY=$(tr -dc 'a-z0-9' </dev/urandom | head -c 16)
  cp .env.example .env
  sed -i "s#^PUBLIC_BASE_URL=.*#PUBLIC_BASE_URL=https://$DOMAIN#; \
          s#^DASHBOARD_PASSWORD=.*#DASHBOARD_PASSWORD=$PASS#; \
          s#^WEBHOOK_VERIFY_TOKEN=.*#WEBHOOK_VERIFY_TOKEN=$VERIFY#" .env
  echo "DOMAIN=$DOMAIN" >> .env
fi

echo "==> Запускаю…"
docker compose up -d --build

get() { grep "^$1=" .env | cut -d= -f2-; }
cat <<EOF

=============================================
  ГОТОВО! Приложение запущено.

  Панель:        $(get PUBLIC_BASE_URL)
  Пароль:        $(get DASHBOARD_PASSWORD)

  Для настройки Meta (вебхук):
  Callback URL:  $(get PUBLIC_BASE_URL)/webhook
  Verify token:  $(get WEBHOOK_VERIFY_TOKEN)

  Ключи Instagram вписать:  nano $DIR/.env
  Потом перезапустить:      cd $DIR && docker compose up -d
=============================================
EOF
