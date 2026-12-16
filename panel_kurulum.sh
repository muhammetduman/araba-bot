#!/usr/bin/env bash
# Ayar panelini telefondan/bilgisayardan HTTPS ile acilir hale getirir.
# Caddy kurar, ucretsiz sertifikayi kendisi alir. Panelin kendisi sadece sunucunun icinden dinler,
# disaridan sadece Caddy uzerinden (sifreli) ulasilir. Giris Telegram'daki /panel linkiyle olur.
# Kullanim:  cd ~/araba-bot && bash panel_kurulum.sh
set -euo pipefail
cd "$(dirname "$0")"

IP="$(hostname -I | awk '{print $1}')"
ALAN="${IP//./-}.sslip.io"
echo ">>> Panel adresi: https://$ALAN"

if ! command -v caddy >/dev/null; then
  echo ">>> Caddy kuruluyor (1-2 dakika)..."
  sudo apt-get update -y
  if ! sudo apt-get install -y caddy; then
    sudo apt-get install -y debian-keyring debian-archive-keyring apt-transport-https curl gnupg
    curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | sudo gpg --dearmor --yes -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
    curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | sudo tee /etc/apt/sources.list.d/caddy-stable.list >/dev/null
    sudo apt-get update -y
    sudo apt-get install -y caddy
  fi
fi

sudo tee /etc/caddy/Caddyfile >/dev/null <<CADDY
$ALAN {
	reverse_proxy 127.0.0.1:8765
	header Strict-Transport-Security "max-age=31536000"
}
CADDY

if command -v ufw >/dev/null && sudo ufw status | grep -q "Status: active"; then
  sudo ufw allow 80/tcp
  sudo ufw allow 443/tcp
fi

.venv/bin/python - "$ALAN" <<'PY'
import json, sys
ayar = json.load(open("config.json", encoding="utf-8-sig"))
ayar["panel_adres"] = "https://" + sys.argv[1]
json.dump(ayar, open("config.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)
PY

sudo systemctl enable caddy >/dev/null 2>&1 || true
sudo systemctl restart caddy
sudo systemctl restart araba-bot
echo
echo ">>> Tamam. Telegram'da bota /panel yaz, gelen linke dokun."
echo ">>> Ilk acilista sertifika alinirken 1 dakika kadar hata verebilir, biraz bekleyip tekrar dene."
