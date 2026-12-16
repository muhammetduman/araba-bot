# -*- coding: utf-8 -*-
"""
Telegram'dan ayar degistirme komutlari. Bot sunucudayken ayar paneli yerine bunu kullanirsin.
Sadece config.json'daki telegram_chat_id'den gelen mesajlari dinler, baskasinin komutunu yok sayar.
"""
import threading
import time

import requests

import panel

LISTELER = {
    "model": "aranan_modeller",
    "marka": "aranan_modeller",
    "ele": "elenecek_kelimeler",
    "sari": "sari_bayrak_kelimeler",
    "arti": "artı_kelimeler",
    "curb": "curbstoner_kelimeler",
    "bolge": "craigslist_bolgeleri",
}

YARDIM = """Komutlar:
/ayarlar - su anki ayarlari gosterir
/fiyat 1000 4000 - fiyat araligi
/yil 2005 - en eski model yili
/mil 180000 - en fazla mil
/aralik 5 - kac dakikada bir baksin
/ekle model civic - sadece bu marka/modeller gelsin (ornek: /ekle model toyota)
/cikar model civic - listeden cikarir (liste bossa hepsi gelir)
/temizle model - model listesini bosaltir (hepsi gelir)
/cikar ele rust - listeden cikarir
   diger listeler: ele, sari, arti, curb, bolge  (/ekle ele salvage)
/liste ele - bir listenin tamamini gosterir
/ai ac|kapat - yapay zeka ilani okuyup karar versin
/minpuan 5 - en az kac puanli (1-10) ilanlar gelsin
/kar 1000 - hedef net kar ($)
/sahibinden ac  veya  /sahibinden kapat
/offerup ac|kapat - OfferUp sitesini tarama
/eposta ac|kapat - Gmail'deki ilan e-postalarini okuma
/ebay ac|kapat - eBay Motors aramasi
/durum - bot calisiyor mu
Degisiklikler botun bir sonraki turunda devreye girer."""


def _ozet(a):
    return (f"💵 Fiyat: ${a['min_fiyat']:,} - ${a['max_fiyat']:,}\n"
            f"📅 En eski yil: {a['min_yil']}   🛣️ En fazla mil: {a['max_mil']:,}\n"
            f"⏱️ {a['kontrol_araligi_dakika']} dakikada bir\n"
            f"📍 Craigslist: {', '.join(a.get('craigslist_bolgeleri', [])) or '-'}\n"
            f"OfferUp: {'acik' if a.get('offerup_aktif', True) else 'kapali'} "
            f"({a.get('offerup_sehir')}, {a.get('offerup_yaricap_mil')} mil)\n"
            f"Sadece sahibinden: {'evet' if a.get('sadece_sahibinden') else 'hayir'}\n"
            f"🚗 Modeller: {', '.join(a.get('aranan_modeller', [])) or 'hepsi'}\n"
            f"📊 En az puan: {a.get('kural_min_puan', 5)}/10\n"
            f"🤖 Yapay zeka: {'acik' if a.get('ai_aktif', a.get('foto_kontrol_aktif')) else 'kapali'}, "
            f"en az {a.get('ai_min_puan', 6)}/10, hedef kar ${a.get('hedef_net_kar', 1000):,}"
            f"{'' if str(a.get('anthropic_api_key', '')).strip() else ' (API anahtari yok)'}\n"
            f"Elenen kelime sayisi: {len(a.get('elenecek_kelimeler', []))}  (/liste ele)")


def _kaydet(degisiklik):
    ayar, hatalar = panel.gelen_ayari_uygula(degisiklik)
    if hatalar:
        return "❌ " + ". ".join(hatalar)
    panel.yaz(ayar)
    return "✅ Kaydedildi, bir sonraki turda devreye girer."


def komutu_isle(metin, durum_fn):
    parca = metin.strip().split()
    if not parca:
        return None
    komut = parca[0].lower().split("@")[0]
    arg = parca[1:]
    a = panel.oku()
    try:
        if komut in ("/start", "/yardim", "/help"):
            return YARDIM
        if komut == "/ayarlar":
            return _ozet(a)
        if komut == "/durum":
            return durum_fn()
        if komut == "/fiyat" and len(arg) == 2:
            return _kaydet({"min_fiyat": arg[0], "max_fiyat": arg[1]})
        if komut == "/yil" and len(arg) == 1:
            return _kaydet({"min_yil": arg[0]})
        if komut == "/mil" and len(arg) == 1:
            return _kaydet({"max_mil": arg[0]})
        if komut == "/minpuan" and len(arg) == 1:
            return _kaydet({"ai_min_puan": arg[0], "kural_min_puan": arg[0]})
        if komut == "/kar" and len(arg) == 1:
            return _kaydet({"hedef_net_kar": arg[0]})
        if komut == "/aralik" and len(arg) == 1:
            return _kaydet({"kontrol_araligi_dakika": arg[0]})
        if komut in ("/foto", "/sahibinden", "/offerup", "/eposta", "/ebay", "/ai") and len(arg) == 1 and arg[0].lower() in ("ac", "aç", "kapat"):
            alan = {"/foto": "ai_aktif", "/sahibinden": "sadece_sahibinden",
                    "/offerup": "offerup_aktif", "/eposta": "eposta_aktif", "/ebay": "ebay_aktif", "/ai": "ai_aktif"}[komut]
            return _kaydet({alan: arg[0].lower() != "kapat"})
        if komut == "/temizle" and len(arg) == 1 and arg[0].lower() in LISTELER:
            return _kaydet({LISTELER[arg[0].lower()]: []})
        if komut == "/liste" and len(arg) == 1 and arg[0].lower() in LISTELER:
            liste = a.get(LISTELER[arg[0].lower()], [])
            return ", ".join(liste) if liste else "(bos)"
        if komut in ("/ekle", "/cikar", "/çıkar") and len(arg) >= 2 and arg[0].lower() in LISTELER:
            alan = LISTELER[arg[0].lower()]
            kelime = " ".join(arg[1:]).strip().lower()
            liste = list(a.get(alan, []))
            if komut == "/ekle":
                if kelime in (k.lower() for k in liste):
                    return f"'{kelime}' zaten listede."
                liste.append(kelime)
            else:
                yeni = [k for k in liste if k.lower() != kelime]
                if len(yeni) == len(liste):
                    return f"'{kelime}' listede yok."
                liste = yeni
            return _kaydet({alan: liste})
    except (ValueError, KeyError) as e:
        return f"❌ Anlayamadim: {e}"
    return "Bu komutu anlamadim.\n\n" + YARDIM


def dinlemeye_basla(log, durum_fn):
    """Arka planda Telegram mesajlarini dinler. Bot ana dongusunu bekletmez."""
    def calis():
        sira = None
        while True:
            a = panel.oku()
            token = a.get("telegram_token", "")
            sahip = str(a.get("telegram_chat_id", "")).strip()
            if not token or "BURAYA" in token or not sahip:
                time.sleep(60)
                continue
            try:
                params = {"timeout": 50, "allowed_updates": '["message"]'}
                if sira is not None:
                    params["offset"] = sira
                r = requests.get(f"https://api.telegram.org/bot{token}/getUpdates", params=params, timeout=70)
                veri = r.json()
                if not veri.get("ok"):
                    time.sleep(30)
                    continue
                for u in veri["result"]:
                    sira = u["update_id"] + 1
                    m = u.get("message") or {}
                    if str(m.get("chat", {}).get("id")) != sahip or not m.get("text", "").startswith("/"):
                        continue
                    cevap = komutu_isle(m["text"], durum_fn)
                    if cevap:
                        requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                                      data={"chat_id": sahip, "text": cevap}, timeout=30)
                        log(f"Telegram komutu: {m['text'][:60]}")
            except (requests.RequestException, ValueError) as e:
                log(f"Telegram dinleme hatasi: {e}")
                time.sleep(30)

    threading.Thread(target=calis, daemon=True).start()
