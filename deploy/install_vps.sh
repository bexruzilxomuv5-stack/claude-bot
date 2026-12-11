#!/usr/bin/env bash
# CLAUDE.BOT ni Ubuntu/Debian serverda 24/7 ishlaydigan qilib o'rnatadi.
# Ishlatish:  sudo bash install_vps.sh [YUKLANGAN_FAYLLAR_PAPKASI]
# (deploy.ps1 fayllarni yuklab, buni o'zi ishga tushiradi.)
# Qayta ishga tushirish xavfsiz: yangilash uchun ham shu skript ishlatiladi.
set -euo pipefail

SRC_DIR="${1:-$(cd "$(dirname "$0")" && pwd)}"
APP_DIR=/opt/claude-bot
APP_USER=botsvc
SERVICE=claude-bot
FILES="bot.py formatting.py tools.py media.py library.py requirements.txt .env"

if [ "$(id -u)" -ne 0 ]; then
  echo "Bu skriptni root sifatida ishga tushiring (sudo bash install_vps.sh)"; exit 1
fi

# Kichik serverlar (1 GB RAM, masalan Google e2-micro) uchun swap - kutubxona o'rnatishda xotira yetmay qolmasin
if [ "$(awk '/MemTotal/ {print $2}' /proc/meminfo)" -lt 1600000 ] && [ "$(swapon --show | wc -l)" -eq 0 ]; then
  echo "==> Xotira kam - 2 GB swap qo'shilmoqda..."
  fallocate -l 2G /swapfile 2>/dev/null || dd if=/dev/zero of=/swapfile bs=1M count=2048 status=none
  chmod 600 /swapfile
  mkswap /swapfile >/dev/null
  swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

echo "==> Kerakli dasturlar o'rnatilmoqda..."
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq python3 python3-venv python3-pip >/dev/null

PYV=$(python3 -c 'import sys; print(sys.version_info >= (3, 10))')
if [ "$PYV" != "True" ]; then
  echo "Python 3.10 yoki undan yangi kerak. Ubuntu 22.04 / 24.04 ishlating."; exit 1
fi

echo "==> Fayllar /opt/claude-bot ga ko'chirilmoqda..."
id -u "$APP_USER" >/dev/null 2>&1 || useradd --system --home "$APP_DIR" --shell /usr/sbin/nologin "$APP_USER"
mkdir -p "$APP_DIR/data"
for f in $FILES; do
  [ -f "$SRC_DIR/$f" ] || { echo "XATO: $SRC_DIR/$f topilmadi"; exit 1; }
  if [ "$SRC_DIR" != "$APP_DIR" ]; then cp "$SRC_DIR/$f" "$APP_DIR/$f"; fi
  sed -i 's/\r$//' "$APP_DIR/$f"
done
# Suhbat tarixi - faqat serverda hali yo'q bo'lsa
if [ -f "$SRC_DIR/data/chats.json" ] && [ ! -f "$APP_DIR/data/chats.json" ]; then
  cp "$SRC_DIR/data/chats.json" "$APP_DIR/data/chats.json"
fi

echo "==> Python kutubxonalari (bir necha daqiqa olishi mumkin)..."
python3 -m venv "$APP_DIR/venv"
"$APP_DIR/venv/bin/pip" install -q --upgrade pip
"$APP_DIR/venv/bin/pip" install -q -r "$APP_DIR/requirements.txt"

chown -R "$APP_USER:$APP_USER" "$APP_DIR"
chmod 600 "$APP_DIR/.env"

echo "==> systemd xizmati..."
cat > /etc/systemd/system/$SERVICE.service <<EOF
[Unit]
Description=CLAUDE.BOT Telegram bot
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$APP_USER
WorkingDirectory=$APP_DIR
Environment=PYTHONUNBUFFERED=1
Environment=MPLCONFIGDIR=$APP_DIR/.matplotlib
ExecStart=$APP_DIR/venv/bin/python $APP_DIR/bot.py
Restart=always
RestartSec=5
NoNewPrivileges=true
ProtectSystem=full
PrivateTmp=true

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable "$SERVICE" >/dev/null
systemctl restart "$SERVICE"
sleep 6

if systemctl is-active --quiet "$SERVICE"; then
  echo ""
  echo "✅ Bot ishga tushdi va 24/7 ishlaydi (server qayta yoqilsa ham o'zi yonadi)."
  journalctl -u "$SERVICE" -n 5 --no-pager || true
else
  echo "❌ Bot ishga tushmadi. Jurnal:"
  journalctl -u "$SERVICE" -n 40 --no-pager
  exit 1
fi
