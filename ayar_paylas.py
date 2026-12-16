# -*- coding: utf-8 -*-
"""
Sunucu ile ev bilgisayari arasinda filtre ayarlarini paylasir.
Sunucu kucuk bir adreste filtre ayarlarini sunar; bilgisayardaki OfferUp botu her turda oradan ceker.
Boylece Telegram'dan yaptigin degisiklik iki tarafa da uygulanir.
Erisim anahtari Telegram token'indan turetilir (token'in kendisi gonderilmez); token, API anahtari ve
e-posta sifresi asla paylasilmaz.
"""
import hashlib
import hmac
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import requests

PORT = 8787
PAYLASILAN = [
    "min_fiyat", "max_fiyat", "min_yil", "max_mil", "sadece_sahibinden",
    "aranan_modeller", "elenecek_kelimeler", "sari_bayrak_kelimeler", "artı_kelimeler",
    "curbstoner_kelimeler", "kural_min_puan", "ai_min_puan", "hedef_net_kar", "tamir_tamponu",
    "offerup_sehir", "offerup_yaricap_mil", "offerup_aktif", "dealer_fiyat_ele", "_tara",
    "merkez_zip", "merkez_lat", "merkez_lon", "merkez_ad", "merkez_slug", "merkez_yaricap_mil", "otomatik_bolge", "offerup_sehir_yedek",
]


def anahtar(ayar):
    token = str(ayar.get("telegram_token", ""))
    return hashlib.sha256(("araba-bot-ayar:" + token).encode()).hexdigest()


def sunucuyu_baslat(ayar_oku, log):
    class Isleyici(BaseHTTPRequestHandler):
        def do_GET(self):
            a = ayar_oku()
            gelen = self.headers.get("X-Anahtar", "")
            if self.path != "/ayarlar" or not hmac.compare_digest(gelen, anahtar(a)):
                self.send_response(404)
                self.end_headers()
                return
            import telegram_komut
            paylas = {k: a[k] for k in PAYLASILAN if k in a}
            paylas["_tara"] = telegram_komut.TARA_SAYACI[0]
            veri = json.dumps(paylas, ensure_ascii=False).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(veri)))
            self.end_headers()
            self.wfile.write(veri)

        def log_message(self, *a):
            pass

    try:
        sunucu = ThreadingHTTPServer(("0.0.0.0", PORT), Isleyici)
    except OSError as e:
        log(f"ayar paylasimi baslatilamadi: {e}")
        return
    threading.Thread(target=sunucu.serve_forever, daemon=True).start()
    log(f"ayar paylasimi acik (port {PORT})")


_son_hata = {"yazildi": False}


def sunucudan_al(ayar, log):
    """Bilgisayarda: sunucudaki filtre ayarlarini yerel ayarlarin ustune yazar. Ulasilamazsa yerel ayar kalir."""
    adres = str(ayar.get("sunucu_adresi", "")).strip()
    if not adres:
        return ayar
    try:
        r = requests.get(f"http://{adres}:{PORT}/ayarlar", headers={"X-Anahtar": anahtar(ayar)}, timeout=10)
        r.raise_for_status()
        ayar.update({k: v for k, v in r.json().items() if k in PAYLASILAN})
        _son_hata["yazildi"] = False
    except (requests.RequestException, ValueError) as e:
        if not _son_hata["yazildi"]:
            log(f"sunucudan ayar alinamadi, bilgisayardaki ayarlar kullaniliyor ({e})")
            _son_hata["yazildi"] = True
    return ayar
