#!/usr/bin/env bash
# Ubuntu sunucuda botu kurar ve servis olarak baslatir (sunucu yeniden baslasa da bot kendiliginden acilir).
# Kullanim:  bash sunucu_kurulum.sh
set -euo pipefail
cd "$(dirname "$0")"
KLASOR="$(pwd)"

sudo apt-get update -y
sudo apt-get install -y python3 python3-venv
echo; echo ">>> Python kutuphaneleri kuruluyor (1-3 dakika surebilir, bekle)..."
python3 -m venv .venv
.venv/bin/pip install --progress-bar off -r requirements.txt
echo ">>> Kutuphaneler tamam."

if [ ! -f config.json ] || grep -q BURAYA config.json; then
  echo
  echo "Simdi birkac bilgi soracagim. Kopyaladigin yaziyi yapistirmak icin sag tik ya da Ctrl+Shift+V."
  .venv/bin/python ayar_gir.py
fi

sudo tee /etc/systemd/system/araba-bot.service >/dev/null <<UNIT
[Unit]
Description=Araba ilani botu
After=network-online.target
Wants=network-online.target

[Service]
User=$(whoami)
WorkingDirectory=$KLASOR
ExecStart=$KLASOR/.venv/bin/python bot.py
Restart=always
RestartSec=30

[Install]
WantedBy=multi-user.target
UNIT

sudo systemctl daemon-reload
sudo systemctl enable araba-bot
sudo systemctl restart araba-bot
echo
echo "Bot servis olarak calisiyor. Durumu gormek icin:  sudo systemctl status araba-bot"
echo "Kayitlari izlemek icin:  tail -f $KLASOR/bot_log.txt"
