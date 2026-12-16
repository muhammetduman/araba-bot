# -*- coding: utf-8 -*-
"""
Telegram sohbet numarani (chat id) bulur ve config.json'a yazar.
Once Telegram'da kendi botuna bir mesaj at (ornegin "merhaba"), sonra 1_telegram_bagla.bat dosyasina cift tikla.
"""
import json
import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

try:
    import requests
except ImportError:
    raise SystemExit("HATA: 'requests' kutuphanesi kurulu degil.\n"
                     "Cozum: py -m pip install requests beautifulsoup4")

AYAR = Path(__file__).resolve().parent / "config.json"
try:
    ayar = json.loads(AYAR.read_text(encoding="utf-8-sig"))
except json.JSONDecodeError as e:
    raise SystemExit(f"HATA: config.json bozuk (satir {e.lineno}). Tirnak ya da virgul silinmis olabilir.")

token = ayar.get("telegram_token", "").strip()
if not token or "BURAYA" in token:
    raise SystemExit("HATA: config.json icine BotFather'dan aldigin tokeni yapistirmamissin.")

try:
    r = requests.get(f"https://api.telegram.org/bot{token}/getUpdates", timeout=30).json()
except requests.RequestException as e:
    raise SystemExit(f"HATA: Telegram'a ulasilamadi. Internet baglantisini kontrol et.\n({e})")

if not r.get("ok"):
    if r.get("error_code") == 401:
        raise SystemExit("HATA: Token gecersiz. BotFather'dan tokeni tekrar kopyala (tamamini, bosluksuz).")
    raise SystemExit(f"HATA: Telegram cevabi: {r.get('description')}")

mesajlar = [u.get("message") or u.get("edited_message") for u in r["result"]]
mesajlar = [m for m in mesajlar if m]
if not mesajlar:
    raise SystemExit("HATA: Botuna gelmis mesaj yok.\n"
                     "Cozum: Telegram'da botunu ac, START'a bas ve 'merhaba' yaz. Sonra bunu tekrar calistir.")

chat_id = mesajlar[-1]["chat"]["id"]
ayar["telegram_chat_id"] = str(chat_id)
AYAR.write_text(json.dumps(ayar, ensure_ascii=False, indent=2), encoding="utf-8")
print(f"TAMAM! Chat id: {chat_id}  -> config.json'a yazildi.")

requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
              data={"chat_id": chat_id, "text": "✅ Baglanti tamam, bot sana yazabiliyor."}, timeout=30)
print("Telegram'a test mesaji gonderildi, telefonuna bak.")
