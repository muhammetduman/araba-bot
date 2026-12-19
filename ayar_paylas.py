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
    "merkez_zip", "merkez_lat", "merkez_lon", "merkez_ad", "merkez_slug", "merkez_yaricap_mil", "otomatik_bolge", "offerup_sehir_yedek", "yeniden_tara_iste",
    "sorunlar", "sorun_pazarlik_yuzde", "telegram_ilan_gonder",
]


# Bunlar sadece HTTPS (panel adresi) uzerinden bilgisayara gider, duz HTTP'den asla
GIZLI_PAYLASILAN = ["ai_aktif", "ai_saglayici", "gemini_api_key", "gemini_model", "ai_min_puan",
                    "ai_ek_kurallar", "foto_kontrol_sayisi", "hedef_net_kar", "tamir_tamponu"]


def anahtar(ayar):
    token = str(ayar.get("telegram_token", ""))
    return hashlib.sha256(("araba-bot-ayar:" + token).encode()).hexdigest()


ILAN_SUTUNLARI = ["id", "kaynak", "baslik", "fiyat", "konum", "link", "ilk_gorulme", "son_gorulme",
                  "gonderildi", "elenme_sebebi", "puan", "mil", "yil", "foto", "ozet", "degerlendirme", "yorum",
                  "piyasa", "kar", "teklif"]


def sunucuyu_baslat(ayar_oku, log, db_yolu=None):
    class Isleyici(BaseHTTPRequestHandler):
        def do_POST(self):
            # bilgisayardaki OfferUp botu buldugu ilanlari buraya yollar, panelde hepsi birlikte gorunsun
            a = ayar_oku()
            if self.path != "/ilanlar" or not db_yolu or \
                    not hmac.compare_digest(self.headers.get("X-Anahtar", ""), anahtar(a)):
                self.send_response(404)
                self.end_headers()
                return
            uzunluk = int(self.headers.get("Content-Length", 0) or 0)
            if uzunluk > 5_000_000:
                self.send_response(413)
                self.end_headers()
                return
            try:
                satirlar = json.loads(self.rfile.read(uzunluk))
                import sqlite3
                db = sqlite3.connect(db_yolu, timeout=30)
                n = 0
                for r in satirlar:
                    if not str(r.get("id", "")).startswith("ou-"):
                        continue   # sadece OfferUp ilanlarini kabul et
                    # elle puanlanan ilanin puani/yorumu bilgisayardan gelen veriyle ezilmesin
                    guncelle = ", ".join(
                        f"{k}=excluded.{k}" if k not in ("puan", "ozet", "yorum", "degerlendirme", "gonderildi", "elenme_sebebi", "piyasa", "kar", "teklif") else
                        f"{k}=CASE WHEN ilanlar.degerlendirme LIKE 'elle%' OR (ilanlar.degerlendirme LIKE '%yapay zeka%' "
                        f"AND COALESCE(excluded.degerlendirme,'') NOT LIKE '%yapay zeka%') THEN ilanlar.{k} ELSE excluded.{k} END"
                        for k in ILAN_SUTUNLARI if k != "id")
                    db.execute(f"INSERT INTO ilanlar ({', '.join(ILAN_SUTUNLARI)}) "
                               f"VALUES ({', '.join('?' * len(ILAN_SUTUNLARI))}) "
                               f"ON CONFLICT(id) DO UPDATE SET {guncelle}",
                               [r.get(k) for k in ILAN_SUTUNLARI])
                    n += 1
                db.commit()
                db.close()
                self.send_response(200)
                self.end_headers()
                self.wfile.write(str(n).encode())
            except Exception as e:
                log(f"bilgisayardan gelen ilanlar kaydedilemedi: {e}")
                self.send_response(400)
                self.end_headers()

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
    # once sifreli panel adresinden dene: yapay zeka anahtari da gelir
    import panel
    guvenli = panel.panel_adresi(ayar)
    if guvenli.startswith("https://"):
        try:
            r = requests.get(f"{guvenli}/pc/ayarlar", headers={"X-Anahtar": anahtar(ayar)}, timeout=15)
            if r.ok:
                ayar.update({k: v for k, v in r.json().items() if k in PAYLASILAN + GIZLI_PAYLASILAN})
                _son_hata["yazildi"] = False
                return ayar
        except (requests.RequestException, ValueError):
            pass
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


_son_gonderim = {"zaman": ""}


def ilanlari_sunucuya_gonder(ayar, db, log):
    """Bilgisayarda: son turdan beri degisen OfferUp ilanlarini sunucuya yollar (panelde gorunsunler)."""
    adres = str(ayar.get("sunucu_adresi", "")).strip()
    if not adres:
        return
    satirlar = db.execute(f"SELECT {', '.join(ILAN_SUTUNLARI)} FROM ilanlar WHERE son_gorulme >= ? "
                          f"ORDER BY son_gorulme DESC LIMIT 2000", (_son_gonderim["zaman"],)).fetchall()
    if not satirlar:
        return
    veri = [dict(zip(ILAN_SUTUNLARI, r)) for r in satirlar]
    try:
        r = requests.post(f"http://{adres}:{PORT}/ilanlar", headers={"X-Anahtar": anahtar(ayar)},
                          data=json.dumps(veri, ensure_ascii=False).encode(), timeout=30)
        r.raise_for_status()
        _son_gonderim["zaman"] = max(v["son_gorulme"] or "" for v in veri)
    except requests.RequestException as e:
        log(f"ilanlar sunucuya gonderilemedi ({e})")
