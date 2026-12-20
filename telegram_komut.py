# -*- coding: utf-8 -*-
"""
Telegram'dan ayar degistirme komutlari. Bot sunucudayken ayar paneli yerine bunu kullanirsin.
Sadece config.json'daki telegram_chat_id'den gelen mesajlari dinler, baskasinin komutunu yok sayar.
"""
import threading
import time

TARA = threading.Event()   # /tara gelince ana dongu beklemeyi birakip hemen tarar
TARA_SAYACI = [0]          # bilgisayardaki OfferUp botu da bu sayac degisince tarar
ACIK = ("ac", "aç", "basla", "başla", "baslat", "başlat", "on")
KAPALI = ("kapat", "dur", "durdur", "off")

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
/merkez 04101 200 - merkez zip kodu ve yaricap (mil)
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
/tara - beklemeden hemen tarar
/puan <link> - ilani Gemini okuyup puanlasin (okuyamazsa: /puan <link> <aciklama>)
/yeniden - butun siteleri bastan tarar, ilanlari yeni kurallara gore yeniden degerlendirir
/craigslist dur  veya  /craigslist basla
/offerup dur  veya  /offerup basla (OfferUp bilgisayarinda calisir)
/unclehenrys dur|basla
/ihale dur|basla - GovDeals, Public Surplus, Municibid
/kredibirligi dur|basla - Coast CCU, Acadia FCU
/dealerfiyat ac|kapat - 4995, 2999 gibi bayi fiyatlarini ele
/eposta ac|kapat - Gmail'deki ilan e-postalarini okuma
/ebay ac|kapat - eBay Motors aramasi
/facebook ac|kapat - Facebook Marketplace (Apify verisi)
/panel - telefondan ya da bilgisayardan ayar paneline giris linki
/guncelle - botu en son surume gunceller ve yeniden baslatir
/durum - bot calisiyor mu
Degisiklikler botun bir sonraki turunda devreye girer."""


def _ozet(a):
    return (f"💵 Fiyat: ${a['min_fiyat']:,} - ${a['max_fiyat']:,}\n"
            f"📅 En eski yil: {a['min_yil']}   🛣️ En fazla mil: {a['max_mil']:,}\n"
            f"⏱️ {a['kontrol_araligi_dakika']} dakikada bir\n"
            f"📍 Merkez: {(a.get('merkez_ad') or '-')} {a.get('merkez_zip', '')}, {a.get('merkez_yaricap_mil', 200)} mil\n"
            f"Craigslist bolgeleri: {', '.join(a.get('craigslist_bolgeleri', [])) or '-'}\n"
            f"Craigslist: {'acik' if a.get('craigslist_aktif', True) else 'durduruldu'}\n"
            f"OfferUp: {'acik' if a.get('offerup_aktif', True) else 'durduruldu'} "
            f"({a.get('offerup_sehir')}, {a.get('offerup_yaricap_mil')} mil)\n"
            f"Sadece sahibinden: {'evet' if a.get('sadece_sahibinden') else 'hayir'}\n"
            f"🚗 Modeller: {', '.join(a.get('aranan_modeller', [])) or 'hepsi'}\n"
            f"📊 En az puan: {a.get('kural_min_puan', 5)}/10\n"
            f"🤖 Yapay zeka: {'acik' if a.get('ai_aktif', a.get('foto_kontrol_aktif')) else 'kapali'}, "
            f"en az {a.get('ai_min_puan', 6)}/10, hedef kar ${a.get('hedef_net_kar', 1000):,}"
            f" ({'Gemini' if a.get('ai_saglayici', 'gemini') == 'gemini' else 'Claude'}"
            f"{'' if str(a.get('gemini_api_key' if a.get('ai_saglayici', 'gemini') == 'gemini' else 'anthropic_api_key', '')).strip() else ', anahtar yok'})\n"
            f"Elenen kelime sayisi: {len(a.get('elenecek_kelimeler', []))}  (/liste ele)")


def _kaydet(degisiklik):
    ayar, hatalar = panel.gelen_ayari_uygula(degisiklik)
    if hatalar:
        return "❌ " + ". ".join(hatalar)
    panel.yaz(ayar)
    return "✅ Kaydedildi, bir sonraki turda devreye girer."


def _guncelle():
    """GitHub'daki son surumu ceker; degisiklik varsa botu yeniden baslatir (systemd tekrar acar)."""
    import os
    import subprocess
    import sys
    from pathlib import Path
    klasor = Path(__file__).resolve().parent
    try:
        once = subprocess.run(["git", "rev-parse", "HEAD"], cwd=klasor, capture_output=True, text=True, timeout=30).stdout.strip()
        cekme = subprocess.run(["git", "pull", "--ff-only"], cwd=klasor, capture_output=True, text=True, timeout=120)
        sonra = subprocess.run(["git", "rev-parse", "HEAD"], cwd=klasor, capture_output=True, text=True, timeout=30).stdout.strip()
    except (OSError, subprocess.SubprocessError) as e:
        return f"❌ Guncelleme yapilamadi: {e}"
    if cekme.returncode != 0:
        return "❌ Guncelleme yapilamadi:\n" + (cekme.stderr or cekme.stdout)[-800:]
    if once == sonra:
        return "✅ Bot zaten en son surumde."
    degisen = subprocess.run(["git", "diff", "--name-only", once, sonra], cwd=klasor,
                             capture_output=True, text=True, timeout=30).stdout.split()
    if "requirements.txt" in degisen:
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-r", "requirements.txt"],
                       cwd=klasor, capture_output=True, timeout=600)
    # cevabi gonderdikten sonra kapan; systemd botu ~30 saniye icinde yeni surumle tekrar acar
    threading.Timer(5, lambda: os._exit(0)).start()
    return (f"⬇️ Yeni surum indirildi ({len(degisen)} dosya degisti: {', '.join(degisen[:8])}).\n"
            "🔄 Bot 30-40 saniye icinde yeniden baslayacak. 'Araba botu basladi' mesaji gelince hazir.")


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
            import konum
            return _ozet(konum.uygula(dict(a)))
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
        if komut == "/merkez" and 1 <= len(arg) <= 2:
            degisiklik = {"merkez_zip": arg[0]}
            if len(arg) == 2:
                degisiklik["merkez_yaricap_mil"] = arg[1]
            cevap = _kaydet(degisiklik)
            if cevap.startswith("✅"):
                import konum
                yeni = konum.uygula(panel.oku())
                cevap = (f"📍 Merkez: {yeni.get('merkez_ad')} ({yeni.get('merkez_zip')}), "
                         f"{yeni.get('merkez_yaricap_mil')} mil\nCraigslist bolgeleri: "
                         f"{', '.join(yeni.get('craigslist_bolgeleri', [])) or '-'}\n" + cevap)
            return cevap
        if komut == "/panel":
            if arg and arg[0].lower() in ("kapat", "cikis"):
                panel.tum_oturumlari_kapat()
                return "🔒 Panel butun cihazlarda kapatildi. Yeniden girmek icin /panel yaz."
            link = panel.giris_linki_uret(a)
            if not link:
                return ("Panel henuz kurulmamis. Sunucuda bir kez su komutu calistir:\n"
                        "cd ~/araba-bot && git pull && bash panel_kurulum.sh")
            return ("🔑 Ayar paneline kalici giris linkin:\n" + link +
                    "\n\nBu linke istedigin zaman dokun, panel acilir (tarayiciyi kapatsan da). Linki kimseyle paylasma."
                    "\nLinki iptal etmek ve butun cihazlardan cikmak icin: /panel kapat")
        if komut == "/puan" and arg:
            link, aciklama = arg[0], " ".join(metin.strip().split(None, 2)[2:])
            if not link.startswith("http"):
                return "Kullanim: /puan <ilan linki> <aciklamayi buraya yapistir>"
            try:
                puan, yorum, baslik, kaydedildi = panel.ilan_puanla(link=link, aciklama=aciklama,
                                                                    link_ile=not aciklama.strip())
            except panel.Okunamadi as e:
                return f"❌ {e}\nSoyle yazabilirsin: /puan {link} <aciklama metni>"
            except ValueError as e:
                return "❌ " + str(e)
            return f"🚗 {baslik}\n{yorum}" + ("\n\n(Panelde de bu ilanin altina kaydedildi.)" if kaydedildi else "")
        if komut == "/guncelle":
            return _guncelle()
        if komut == "/yeniden":
            panel.yeniden_tarama_iste()
            return ("🔄 Bastan tarama istendi. Bulunan butun ilanlar yeni kurallara gore yeniden degerlendirilecek. "
                    "Tek tek mesaj gelmez, bitince ozet gelir. Hepsi panelde 'Ilanlar' sekmesinde.")
        if komut == "/tara":
            TARA_SAYACI[0] += 1
            TARA.set()
            return "🔎 Taramaya basliyorum, yeni uygun ilan olursa birazdan gelir."
        if komut in ("/foto", "/sahibinden", "/offerup", "/eposta", "/ebay", "/facebook", "/ai", "/craigslist", "/unclehenrys", "/ihale", "/kredibirligi", "/dealerfiyat") \
                and len(arg) == 1 and arg[0].lower() in ACIK + KAPALI:
            alan = {"/foto": "ai_aktif", "/sahibinden": "sadece_sahibinden", "/craigslist": "craigslist_aktif",
                    "/offerup": "offerup_aktif", "/eposta": "eposta_aktif", "/ebay": "ebay_aktif", "/facebook": "facebook_aktif", "/ai": "ai_aktif",
                    "/unclehenrys": "unclehenrys_aktif", "/ihale": "ihale_aktif", "/kredibirligi": "kredibirligi_aktif", "/dealerfiyat": "dealer_fiyat_ele"}[komut]
            acik = arg[0].lower() in ACIK
            cevap = _kaydet({alan: acik})
            if komut in ("/craigslist", "/offerup", "/facebook", "/unclehenrys", "/ihale", "/kredibirligi") and cevap.startswith("✅"):
                cevap = f"{'▶️' if acik else '⏸️'} {komut[1:].capitalize()} {'basladi' if acik else 'durdu'}. " \
                        "Bir sonraki turda gecerli (hemen icin /tara)."
            return cevap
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
                                      data={"chat_id": sahip, "text": cevap, "disable_web_page_preview": True}, timeout=30)
                        log(f"Telegram komutu: {m['text'][:60]}")
            except (requests.RequestException, ValueError) as e:
                log(f"Telegram dinleme hatasi: {e}")
                time.sleep(30)

    threading.Thread(target=calis, daemon=True).start()
