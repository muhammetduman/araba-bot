# -*- coding: utf-8 -*-
"""
Ayar paneli: filtreleri tarayicidan (bilgisayar ya da telefon) degistirmek icin.

Sunucuda: bot calisirken panel de calisir. Telegram'a /panel yazinca bot sana tek kullanimlik
bir giris linki gonderir. Linke dokununca panel acilir ve o cihazda 30 gun girisli kalir.
Panel internete sadece HTTPS ile (Caddy uzerinden) acilir, kendisi sadece sunucunun icinden dinler.

Bilgisayarda: 5_ayarlar_paneli.bat sunucudaki paneli tarayicida acar.
Sunucu yoksa (config.json'da sunucu_adresi yoksa) eskisi gibi bu bilgisayarda yerel panel acar.

Kaydettigin ayarlari bot bir sonraki turda kendiliginden kullanir.
Telegram token, chat id ve sifrelere panel dokunmaz.
"""
import hashlib
import json
import re
import secrets
import sys
import threading
import time
import webbrowser
from datetime import datetime
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

KLASOR = Path(__file__).resolve().parent
AYAR_DOSYASI = KLASOR / "config.json"
OTURUM_DOSYASI = KLASOR / "panel_oturumlar.json"
PORT = 8765

GIRIS_LINKI_OMRU = 10 * 60          # Telegram'daki link 10 dakika gecerli, tek kullanimlik
OTURUM_OMRU = 30 * 24 * 3600        # girdikten sonra o cihazda 30 gun acik kalir
CEREZ = "panel_oturum"

# Panelin degistirebilecegi alanlar ve tipleri. Token, chat id ve sifreler burada YOK, bilerek.
ALANLAR = {
    "min_fiyat": int, "max_fiyat": int, "min_yil": int, "max_mil": int,
    "kontrol_araligi_dakika": int, "durum_raporu_saat": int, "telegram_ilan_gonder": bool,
    "sadece_sahibinden": bool, "sadece_temiz_title": bool, "dealer_fiyat_ele": bool,
    "craigslist_bolgeleri": list,
    "merkez_zip": str, "merkez_yaricap_mil": int, "otomatik_bolge": bool,
    "craigslist_aktif": bool, "offerup_aktif": bool, "offerup_sehir": str, "offerup_yaricap_mil": int,
    "unclehenrys_aktif": bool, "ihale_aktif": bool, "kredibirligi_aktif": bool,
    "eposta_aktif": bool, "ebay_aktif": bool, "facebook_aktif": bool, "apify_actor": str,
    "facebook_arama_dakika": int, "facebook_ilan_sayisi": int, "facebook_konum": str, "facebook_detay": bool,
    "aranan_modeller": list,
    "elenecek_kelimeler": list, "sari_bayrak_kelimeler": list,
    "artı_kelimeler": list, "curbstoner_kelimeler": list,
    "ai_aktif": bool, "ai_min_puan": int, "kural_min_puan": int, "hedef_net_kar": int, "tamir_tamponu": int,
    "foto_kontrol_sayisi": int, "claude_model": str, "ai_saglayici": str, "gemini_model": str, "ai_ek_kurallar": str,
    "sorunlar": "sorun", "sorun_pazarlik_yuzde": int,
}

VARSAYILAN = {
    "craigslist_aktif": True, "offerup_aktif": True, "offerup_sehir": "portland-me", "offerup_yaricap_mil": 200,
    "unclehenrys_aktif": False, "ihale_aktif": False, "kredibirligi_aktif": False,
    "eposta_aktif": False, "ebay_aktif": False, "dealer_fiyat_ele": True,
    "facebook_aktif": True, "apify_actor": "U5DUNxhH3qKt5PnCf",
    "facebook_arama_dakika": 1440, "facebook_ilan_sayisi": 25, "facebook_konum": "103121573060967", "facebook_detay": False,
    "merkez_zip": "", "merkez_yaricap_mil": 200, "otomatik_bolge": True,
    "sari_bayrak_kelimeler": [], "aranan_modeller": [],
    "ai_aktif": False, "ai_min_puan": 6, "kural_min_puan": 5, "hedef_net_kar": 1000, "tamir_tamponu": 300,
    "foto_kontrol_sayisi": 4, "claude_model": "claude-opus-5-5", "durum_raporu_saat": 6,
    "ai_saglayici": "gemini", "gemini_model": "gemini-3.6-flash", "sorun_pazarlik_yuzde": 15,
    "telegram_ilan_gonder": False,   # ilanlar sadece panelden 'Telegram'a gonder' ile gider
}

_kilit = threading.Lock()


def oku():
    with open(AYAR_DOSYASI, encoding="utf-8-sig") as f:
        ayar = json.load(f)
    for k, v in VARSAYILAN.items():
        ayar.setdefault(k, v)
    if not ayar.get("sorunlar"):
        import sorunlar
        ayar["sorunlar"] = sorunlar.liste(ayar)
    return ayar


def yaz(ayar):
    with _kilit:
        gecici = AYAR_DOSYASI.with_suffix(".json.tmp")
        gecici.write_text(json.dumps(ayar, ensure_ascii=False, indent=2), encoding="utf-8")
        gecici.replace(AYAR_DOSYASI)   # yarim yazilmis dosya kalmasin


def gelen_ayari_uygula(gelen):
    ayar = oku()
    hatalar = []
    for k, tip in ALANLAR.items():
        if k not in gelen:
            continue
        v = gelen[k]
        try:
            if tip == "sorun":
                import sorunlar
                v = sorunlar.temizle(v)
            elif tip is int:
                v = int(str(v).replace(",", "").strip())
            elif tip is bool:
                v = v if isinstance(v, bool) else str(v).lower() in ("1", "true", "evet", "on")
            elif tip is list:
                if isinstance(v, str):
                    v = [s.strip() for s in v.replace(",", "\n").splitlines()]
                v = [s for s in (str(x).strip() for x in v) if s]
                v = list(dict.fromkeys(v))
            else:
                v = str(v).strip()
        except ValueError:
            hatalar.append(f"{k} sayi olmali")
            continue
        ayar[k] = v
    # API anahtari: sadece yeni bir sey yazildiysa degistir, bos birakildiysa eskisi kalsin
    anahtar = str(gelen.get("anthropic_api_key", "")).strip()
    if anahtar:
        ayar["anthropic_api_key"] = anahtar
    if gelen.get("anthropic_api_key_sil"):
        ayar["anthropic_api_key"] = ""
    g_anahtar = str(gelen.get("gemini_api_key", "")).strip()
    if g_anahtar:
        ayar["gemini_api_key"] = g_anahtar
    g_adres = str(gelen.get("eposta_adres", "")).strip()
    if g_adres:
        ayar["eposta_adres"] = g_adres
    g_sifre = str(gelen.get("eposta_uygulama_sifresi", "")).replace(" ", "").strip()
    if g_sifre:
        if len(g_sifre) != 16:
            hatalar.append("Gmail uygulama sifresi 16 harf olmali")
        else:
            ayar["eposta_uygulama_sifresi"] = g_sifre
    a_token = str(gelen.get("apify_token", "")).strip()
    if a_token:
        ayar["apify_token"] = a_token
    ayar["facebook_konum"] = re.sub(r".*marketplace/", "", str(ayar.get("facebook_konum", ""))).split("/")[0].split("?")[0].strip()
    if ayar.get("facebook_ilan_sayisi", 30) < 1 or ayar.get("facebook_arama_dakika", 1440) < 0:
        hatalar.append("Facebook ilan sayisi en az 1, arama dakikasi 0 ya da daha fazla olmali")
    if ayar.get("ai_saglayici") not in ("gemini", "claude"):
        hatalar.append("Yapay zeka saglayicisi gemini ya da claude olmali")
    # merkez zip degistiyse yerini bul (bolgeler, OfferUp ve eBay buna gore ayarlanir)
    zip_kodu = str(ayar.get("merkez_zip", "")).strip()
    if not zip_kodu:
        for k in ("merkez_lat", "merkez_lon", "merkez_ad", "merkez_slug"):
            ayar.pop(k, None)
    elif zip_kodu != ayar.get("_merkez_bulunan_zip") or ayar.get("merkez_lat") is None:
        import konum
        try:
            lat, lon, ad, slug = konum.zip_bul(zip_kodu)
            ayar.update(merkez_zip=zip_kodu[:5], merkez_lat=lat, merkez_lon=lon, merkez_ad=ad,
                        merkez_slug=slug, _merkez_bulunan_zip=zip_kodu[:5])
        except Exception as e:
            hatalar.append(str(e))
    if not 5 <= ayar.get("merkez_yaricap_mil", 200) <= 1000:
        hatalar.append("Yaricap 5 ile 1000 mil arasinda olmali")
    if ayar["min_fiyat"] > ayar["max_fiyat"]:
        hatalar.append("En dusuk fiyat en yuksekten buyuk olamaz")
    if ayar["kontrol_araligi_dakika"] < 2:
        hatalar.append("Kontrol araligi en az 2 dakika olmali (siteleri yormayalim)")
    if not 0 <= ayar.get("sorun_pazarlik_yuzde", 15) <= 50:
        hatalar.append("Pazarlik payi 0 ile 50 arasinda olmali")
    for k in ("kural_min_puan", "ai_min_puan"):
        if not 1 <= ayar.get(k, 5) <= 10:
            hatalar.append("Puan 1 ile 10 arasinda olmali")
            break
    return ayar, hatalar


def disari_ver(ayar):
    """Tarayiciya gidecek ayarlar: token, sifreler ve API anahtari gizli."""
    d = {k: ayar.get(k) for k in ALANLAR}
    d["api_key_var"] = bool(str(ayar.get("anthropic_api_key", "")).strip())
    d["gemini_key_var"] = bool(str(ayar.get("gemini_api_key", "")).strip())
    d["eposta_ayarli"] = bool(str(ayar.get("eposta_uygulama_sifresi", "")).strip())
    d["eposta_adres_kayitli"] = str(ayar.get("eposta_adres", "")).strip()
    d["ebay_ayarli"] = bool(str(ayar.get("ebay_app_id", "")).strip())
    d["apify_ayarli"] = bool(str(ayar.get("apify_token", "")).strip())
    import konum
    d["merkez_ad"] = ayar.get("merkez_ad", "")
    d["merkez_lat"], d["merkez_lon"] = ayar.get("merkez_lat"), ayar.get("merkez_lon")
    d["bolge_tablosu"] = konum.BOLGELER
    return d


# ---------------------------------------------------------------- giris (sadece sunucuda)

_giris_linkleri = {}   # sha256(token) -> son gecerlilik zamani (bellekte, tek kullanimlik)


def _ozet_al(s):
    return hashlib.sha256(s.encode()).hexdigest()


def _oturumlar():
    try:
        return json.loads(OTURUM_DOSYASI.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _oturumlari_yaz(d):
    simdi = time.time()
    d = {k: v for k, v in d.items() if v > simdi}
    gecici = OTURUM_DOSYASI.with_suffix(".tmp")
    gecici.write_text(json.dumps(d), encoding="utf-8")
    gecici.replace(OTURUM_DOSYASI)


def panel_adresi(ayar):
    adres = str(ayar.get("panel_adres", "")).strip().rstrip("/")
    if adres:
        return adres
    ip = str(ayar.get("sunucu_adresi", "")).strip()
    return f"https://{ip.replace('.', '-')}.sslip.io" if ip else ""


def giris_linki_uret(ayar):
    """Telegram /panel komutu icin tek kullanimlik giris linki. Panel kurulu degilse None."""
    adres = str(ayar.get("panel_adres", "")).strip().rstrip("/")
    if not adres:
        return None
    token = secrets.token_urlsafe(32)
    simdi = time.time()
    for k in [k for k, v in _giris_linkleri.items() if v < simdi]:
        del _giris_linkleri[k]
    _giris_linkleri[_ozet_al(token)] = simdi + GIRIS_LINKI_OMRU
    return f"{adres}/giris?t={token}"


VERITABANI = KLASOR / "ilanlar.db"
SIRALAMA = {
    "yeni": "ilk_gorulme DESC",
    "puan": "puan IS NULL, puan DESC, ilk_gorulme DESC",
    "fiyat": "fiyat IS NULL, fiyat ASC",
    "fiyat_azalan": "fiyat IS NULL, fiyat DESC",
    "mil": "mil IS NULL, mil ASC",
    "yil": "yil IS NULL, yil DESC",
    "kar": "kar IS NULL, kar DESC, puan DESC",
}


def ilanlari_listele(sorgu):
    """Panelin 'Ilanlar' sekmesi icin veritabanindan ilanlari ceker."""
    import sqlite3
    if not VERITABANI.exists():
        return {"ilanlar": [], "toplam": 0}
    al = lambda k, v="": (sorgu.get(k) or [v])[0]
    kosul, deger = [], []
    durum = al("durum", "uygun")
    if durum == "uygun":
        kosul.append("gonderildi=1")
    elif durum == "yorumlanan":
        kosul.append("degerlendirme LIKE 'elle%'")
    elif durum == "elenen":
        kosul.append("gonderildi=0 AND COALESCE(elenme_sebebi,'') NOT IN ('ilk tur - eski ilan','tur siniri asildi')")
    kaynak = al("kaynak")
    if kaynak == "craigslist":
        kosul.append("id LIKE 'cl-%'")
    elif kaynak == "offerup":
        kosul.append("id LIKE 'ou-%'")
    elif kaynak == "facebook":
        kosul.append("(id LIKE 'fb-%' OR kaynak LIKE 'Facebook%')")
    elif kaynak == "diger":
        kosul.append("id NOT LIKE 'cl-%' AND id NOT LIKE 'ou-%' AND id NOT LIKE 'fb-%' AND kaynak NOT LIKE 'Facebook%'")
    try:
        gun = max(1, min(365, int(al("gun", "14"))))
    except ValueError:
        gun = 14
    kosul.append("son_gorulme >= datetime('now', 'localtime', ?)")
    deger.append(f"-{gun} days")
    q = al("q").strip().lower()
    if q:
        kosul.append("lower(baslik) LIKE ?")
        deger.append(f"%{q}%")
    try:
        sayfa = max(0, int(al("sayfa", "0")))
    except ValueError:
        sayfa = 0
    nerede = " AND ".join(kosul) or "1=1"
    db = sqlite3.connect(f"file:{VERITABANI}?mode=ro", uri=True, timeout=10)
    try:
        sutunlar = {r[1] for r in db.execute("PRAGMA table_info(ilanlar)")}
        alanlar = [c for c in ("id", "kaynak", "baslik", "fiyat", "konum", "link", "ilk_gorulme", "son_gorulme",
                               "gonderildi", "elenme_sebebi", "puan", "mil", "yil", "foto", "ozet", "degerlendirme", "yorum",
                               "piyasa", "kar", "teklif", "telegram")
                   if c in sutunlar]
        sirala = SIRALAMA.get(al("sirala", "yeni"), SIRALAMA["yeni"])
        if "puan" not in sutunlar or ("kar" not in sutunlar and al("sirala") == "kar"):
            sirala = SIRALAMA["yeni"]
        toplam = db.execute(f"SELECT COUNT(*) FROM ilanlar WHERE {nerede}", deger).fetchone()[0]
        satirlar = db.execute(f"SELECT {', '.join(alanlar)} FROM ilanlar WHERE {nerede} ORDER BY {sirala} "
                              f"LIMIT 60 OFFSET ?", deger + [sayfa * 60]).fetchall()
    finally:
        db.close()
    return {"ilanlar": [dict(zip(alanlar, r)) for r in satirlar], "toplam": toplam}


def telegrama_gonder(ilan_id):
    """Paneldeki 'Telegram'a gonder' dugmesi: ilani veritabanindan alip Telegram'a yollar.
    Token ve chat id config.json'dan okunur, tarayiciya hic gitmez."""
    import sqlite3
    import requests
    ayar = oku()
    token = str(ayar.get("telegram_token", "")).strip()
    chat = str(ayar.get("telegram_chat_id", "")).strip()
    if not token or "BURAYA" in token or not chat:
        raise ValueError("Telegram ayarli degil (1_telegram_bagla.bat)")
    if not VERITABANI.exists():
        raise ValueError("Ilan bulunamadi")
    db = sqlite3.connect(VERITABANI, timeout=10)
    try:
        r = db.execute("SELECT baslik, fiyat, konum, kaynak, link, yorum, aciklama, puan FROM ilanlar WHERE id=?",
                       (ilan_id,)).fetchone()
        if not r:
            raise ValueError("Ilan bulunamadi")
        baslik, fiyat, konum_yazi, kaynak, link, yorum, aciklama, puan = r
        aciklama = (aciklama or "").split(" || ")[0].strip()
        satirlar = [f"🚗 {baslik}" + (f"  ({puan}/10)" if puan is not None else ""),
                    f"💵 {'$' + format(fiyat, ',') if fiyat is not None else 'fiyat yok'}   📍 {konum_yazi or '-'}   ({kaynak})"]
        if yorum:
            satirlar.append(yorum)
        if aciklama:
            satirlar.append("\n" + aciklama[:500] + ("..." if len(aciklama) > 500 else ""))
        satirlar.append("\n" + link)
        mesaj = "\n".join(satirlar)[:4000]   # Telegram siniri 4096
        try:
            c = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                              data={"chat_id": chat, "text": mesaj}, timeout=30)
        except requests.RequestException:
            raise ValueError("Telegram'a ulasilamadi, tekrar dene")
        if not c.ok:
            raise ValueError(f"Telegram hatasi ({c.status_code})")
        simdi = datetime.now().isoformat(timespec="seconds")
        if "telegram" in {x[1] for x in db.execute("PRAGMA table_info(ilanlar)")}:
            db.execute("UPDATE ilanlar SET telegram=? WHERE id=?", (simdi, ilan_id))
            db.commit()
        return simdi
    finally:
        db.close()


class Okunamadi(ValueError):
    pass


def ilan_puanla(ilan_id=None, link=None, aciklama="", link_ile=False):
    """Bir ilani elle puanlatir (OfferUp gibi aciklamasi okunamayan ilanlar icin).
    Yapistirilan aciklama + baslik/fiyat/mil/kucuk foto Gemini'ye gider; olmazsa ucretsiz kural puani.
    Sonucu veritabanina yazar, (puan, yorum, baslik, kaydedildi_mi) dondurur."""
    import sqlite3
    import ai_degerlendir
    import kural_puan
    import piyasa
    if not VERITABANI.exists():
        raise ValueError("Veritabani yok")
    db = sqlite3.connect(VERITABANI, timeout=30)
    try:
        if ilan_id:
            r = db.execute("SELECT id, kaynak, baslik, fiyat, konum, link, mil, foto, aciklama, yorum FROM ilanlar WHERE id=?",
                           (ilan_id,)).fetchone()
        else:
            temiz = (link or "").split("?")[0].rstrip("/")
            r = db.execute("SELECT id, kaynak, baslik, fiyat, konum, link, mil, foto, aciklama, yorum FROM ilanlar "
                           "WHERE link=? OR link LIKE ? ORDER BY son_gorulme DESC LIMIT 1",
                           (temiz, "%" + temiz.rsplit("/", 1)[-1])).fetchone()
        if not r:
            if (not (aciklama or "").strip() and not (link_ile and link)) or ilan_id:
                raise ValueError("Bu ilan botun listesinde yok. Linkin arkasina ilanin basligini ve aciklamasini "
                                 "yapistirirsan yine de puanlarim (Facebook ilanlari icin de olur).")
            # listede olmayan ilan (Facebook vb.): yapistirilan metinle puanla, kaydetme
            ilk_satir = aciklama.strip().splitlines()[0][:120] if (aciklama or "").strip() else link
            fiyat_m = re.search(r"\$\s?([\d,]{3,7})", aciklama)
            r = (None, "elle", ilk_satir, int(fiyat_m.group(1).replace(",", "")) if fiyat_m else None,
                 "", link, None, None, "", "")
        id_, kaynak, baslik, fiyat, konum, link_, mil, foto, eski_aciklama, eski_yorum = r
        aciklama = (aciklama or "").strip()[:6000]
        if not aciklama and eski_aciklama and eski_aciklama.strip(" |"):
            aciklama = eski_aciklama.split(" || ")[0]
        ilan = {"id": id_, "kaynak": kaynak, "baslik": baslik, "fiyat": fiyat, "konum": konum, "link": link_,
                "mil": mil, "aciklama": aciklama, "fotolar": [foto] if foto else []}
        uyarilar = [] if aciklama else ["aciklama verilmedi, sadece baslik/fiyat/mil/fotografa gore"]
        ayar = oku()
        # botun bu ilan icin daha once verdigi uyarilar (curbstoner, ayni telefon, bayi fiyati...) Gemini'ye de gitsin
        for satir in (eski_yorum or "").splitlines():
            if satir.startswith("⚠️") and "aciklama" not in satir and "Kural:" not in satir:
                uyarilar.append(satir.lstrip("⚠️ ").strip())
        metin = f"{baslik} {aciklama}".lower()
        curb = [k for k in ayar.get("curbstoner_kelimeler", [])
                if re.search(r"(?<![a-z])" + re.escape(k.lower()) + r"(?![a-z])", metin)]
        if curb:
            uyarilar.append("curbstoner suphesi (kelime): " + ", ".join(curb))
        if fiyat and fiyat >= 1000 and fiyat % 100 in (95, 98, 99) and ayar.get("dealer_fiyat_ele", True):
            uyarilar.append(f"bayi tipi fiyat ({fiyat})")
        uyarilar = list(dict.fromkeys(uyarilar))
        ayar["ai_aktif"] = True
        satirlar, notlar = [], []
        if link_ile and aciklama:
            link_ile = False   # aciklama zaten elimizde (Craigslist gibi): linke gerek yok, dogrudan puanlat
        if link_ile:
            # kullanici bu ilan icin 'Puanla'ya bastı: linki Gemini kendi okuyucusuyla acar (tek istek)
            ai, sebep = ai_degerlendir.gemini_link_ile(ilan, ayar, lambda m: notlar.append(m.strip()), uyarilar)
            if not ai:
                raise Okunamadi("Gemini ilan sayfasini okuyamadi. Aciklamayi kopyalayip asagiya yapistir."
                                if sebep == "okunamadi" else sebep)
            aciklama = (ai.get("aciklama") or "").strip()[:6000]
            uyarilar = [u for u in uyarilar if not u.startswith("aciklama verilmedi")]
            satir_on = ["🔗 Gemini ilan sayfasini okudu"]
        else:
            ai = ai_degerlendir.degerlendir(ilan, ayar, uyarilar, lambda m: notlar.append(m.strip()))
            satir_on = []
        if ai:
            ilan["aciklama"] = aciklama
            kp, arti, eksi = kural_puan.puanla(ilan, uyarilar, ayar)
            erisilemez = not aciklama
            puan, fark = kural_puan.birlestir(ai["puan"], kp, erisilemez)
            ozet, tur = ai.get("gerekce"), "elle (yapay zeka + bot)"
            satirlar = [f"⭐ Ortak puan {puan}/10  (yapay zeka {ai['puan']}" + ("" if erisilemez else f", bot {kp}") + ")"
                        + ("  ⚖️ puanlar cok farkli, ilana kendin bak" if fark else "")]
            pz = piyasa.hesapla(ilan, ai, db, ayar)
            ilan["ai"], ilan["ortak"] = ai, puan
            puan = piyasa.karla_sinirla(ilan, ayar)   # kar hedefin altindaysa puan da dusuk
            if ilan.get("kar_notu"):
                satirlar[0] = f"⭐ Ortak puan {puan}/10" + satirlar[0].split("/10", 1)[1]
            satirlar += satir_on + pz["satirlar"] + ([ilan["kar_notu"]] if ilan.get("kar_notu") else []) \
                + ai_degerlendir.mesaj_ekleri(ai)
            if not erisilemez:
                if arti:
                    satirlar.append("📊 Bot 👍 " + ", ".join(arti))
                if eksi:
                    satirlar.append("📊 Bot 👎 " + ", ".join(eksi))
            if ai.get("karar") == "ele" and ai["puan"] <= 3:
                satirlar.insert(0, "🚫 Yapay zeka: alinmaya degmez")
            if ai.get("galeri_isareti_fotoda"):
                satirlar.append("⚠️ fotografta galeri/bayi isareti olabilir")
        else:
            p, arti, eksi = kural_puan.puanla(ilan, uyarilar, ayar)
            puan, tur = p, "elle (kural)"
            ozet = "; ".join(x for x in (arti and "+ " + ", ".join(arti[:4]), eksi and "- " + ", ".join(eksi[:4])) if x)
            pz = piyasa.hesapla(ilan, None, db, ayar)
            satirlar = [f"📊 Puan {p}/10 (ucretsiz puanlama)"] + pz["satirlar"]
            if arti:
                satirlar.append("👍 " + ", ".join(arti))
            if eksi:
                satirlar.append("👎 " + ", ".join(eksi))
            if notlar:
                satirlar.append("ℹ️ Yapay zeka kullanilamadi: " + notlar[-1])
        satirlar += ["⚠️ " + u for u in uyarilar]
        yorum = "\n".join(satirlar)
        if id_ is None:
            return puan, yorum, baslik, False
        db.execute("UPDATE ilanlar SET puan=?, ozet=?, yorum=?, degerlendirme=?, aciklama=CASE WHEN ?<>'' THEN ? ELSE aciklama END, "
                   "piyasa=?, kar=?, teklif=? WHERE id=?",
                   (puan, ozet, yorum, tur, aciklama, aciklama, pz["piyasa"] or 0, pz["kar"], pz.get("teklif"), id_))
        db.commit()
        return puan, yorum, baslik, True
    finally:
        db.close()


def yeniden_tarama_iste():
    """'Bastan tara' istegi: bot bir sonraki turda bulunan butun ilanlari yeni kurallara gore yeniden degerlendirir."""
    from datetime import datetime
    ayar = oku()
    ayar["yeniden_tara_iste"] = datetime.now().isoformat(timespec="seconds")
    yaz(ayar)
    if "telegram_komut" in sys.modules:   # bot ayni programdaysa beklemeyi kes, hemen basla
        sys.modules["telegram_komut"].TARA.set()


def tum_oturumlari_kapat():
    _oturumlari_yaz({})


SAYFA = r"""<!DOCTYPE html>
<html lang="tr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#0f172a">
<title>Araba botu</title>
<style>
  :root {
    --bg:#f2f4f7; --kart:#ffffff; --yazi:#101828; --soluk:#667085; --cizgi:#e4e7ec; --alan:#f9fafb;
    --ana:#2563eb; --ana-yumusak:#eff4ff; --iyi:#12b76a; --kotu:#f04438; --sari:#f79009;
    --golge:0 1px 2px rgba(16,24,40,.06), 0 1px 3px rgba(16,24,40,.08); --r:14px;
  }
  @media (prefers-color-scheme: dark) { :root {
    --bg:#0b1120; --kart:#131b2e; --yazi:#e8ecf4; --soluk:#94a0b8; --cizgi:#243049; --alan:#0f172a;
    --ana:#5b8cff; --ana-yumusak:#1a2747; --golge:none; } }
  * { box-sizing:border-box; -webkit-tap-highlight-color:transparent; }
  [hidden] { display:none !important; }
  body { margin:0; font:15px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Inter,system-ui,sans-serif; background:var(--bg); color:var(--yazi); }
  header { position:sticky; top:0; z-index:5; background:#0f172a; color:#fff; padding:14px 16px calc(14px); }
  header .ic { max-width:880px; margin:0 auto; display:flex; align-items:center; gap:12px; }
  header .logo { width:36px; height:36px; border-radius:10px; background:linear-gradient(135deg,#3b82f6,#22c55e); display:grid; place-items:center; font-size:20px; }
  header h1 { font-size:17px; margin:0; font-weight:650; letter-spacing:-.01em; }
  header p { margin:0; font-size:13px; color:#a5b4cf; }
  #cikis { margin-left:auto; background:transparent; border:1px solid #334155; color:#cbd5e1; padding:6px 12px; font-size:13px; border-radius:8px; cursor:pointer; }
  main { max-width:880px; margin:0 auto; padding:16px 14px 130px; display:grid; gap:14px; }
  @media (min-width:860px) { main { grid-template-columns:1fr 1fr; align-items:start; } .genis { grid-column:1 / -1; } }
  .kart { background:var(--kart); border:1px solid var(--cizgi); border-radius:var(--r); box-shadow:var(--golge); padding:18px; }
  .kart h2 { display:flex; align-items:center; gap:10px; font-size:16px; margin:0 0 4px; font-weight:650; letter-spacing:-.01em; }
  .kart h2 .ikon { width:30px; height:30px; border-radius:8px; background:var(--ana-yumusak); display:grid; place-items:center; font-size:16px; }
  .aciklama { color:var(--soluk); font-size:13px; margin:0 0 14px; }
  label.baslik { display:block; font-size:13px; font-weight:550; color:var(--soluk); margin:0 0 6px; }
  input[type=number], input[type=text], input[type=password], input[type=search], textarea {
    width:100%; padding:11px 12px; border:1px solid var(--cizgi); border-radius:10px; background:var(--alan); color:var(--yazi);
    font:inherit; font-size:16px; outline:none; transition:border-color .15s, box-shadow .15s; }
  input:focus, textarea:focus { border-color:var(--ana); box-shadow:0 0 0 3px var(--ana-yumusak); }
  textarea { min-height:120px; resize:vertical; font-size:14px; line-height:1.6; }
  .cift { display:grid; grid-template-columns:1fr auto 1fr; gap:8px; align-items:center; }
  .cift span { color:var(--soluk); }
  .izgara { display:grid; grid-template-columns:repeat(auto-fill,minmax(130px,1fr)); gap:12px; }
  .blok { margin-top:14px; }
  .on-ek { position:relative; } .on-ek input { padding-left:26px; } .on-ek::before { content:"$"; position:absolute; left:12px; top:50%; transform:translateY(-50%); color:var(--soluk); }
  /* anahtar (toggle) */
  .satir { display:flex; align-items:center; gap:12px; padding:12px 0; border-top:1px solid var(--cizgi); cursor:pointer; }
  .satir:first-of-type { border-top:0; }
  .satir .metin { flex:1; } .satir .metin b { font-weight:550; display:block; } .satir .metin small { color:var(--soluk); font-size:13px; }
  .anahtar { position:relative; width:46px; height:28px; flex:none; }
  .anahtar input { opacity:0; width:0; height:0; position:absolute; }
  .anahtar i { position:absolute; inset:0; border-radius:99px; background:var(--cizgi); transition:.2s; }
  .anahtar i::after { content:""; position:absolute; top:3px; left:3px; width:22px; height:22px; border-radius:50%; background:#fff; box-shadow:0 1px 3px rgba(0,0,0,.25); transition:.2s; }
  .anahtar input:checked + i { background:var(--ana); }
  .anahtar input:checked + i::after { transform:translateX(18px); }
  .anahtar input:focus-visible + i { box-shadow:0 0 0 3px var(--ana-yumusak); }
  /* konum */
  .zip-satir { display:grid; grid-template-columns:130px 1fr; gap:12px; align-items:end; }
  .yer { display:flex; align-items:center; gap:8px; min-height:46px; padding:0 12px; border-radius:10px; background:var(--ana-yumusak); color:var(--ana); font-weight:600; }
  .yer.bos { background:var(--alan); color:var(--soluk); font-weight:400; }
  .kaydirici { display:flex; align-items:center; gap:12px; }
  input[type=range] { flex:1; accent-color:var(--ana); height:28px; }
  .yaricap-deger { min-width:84px; text-align:right; font-weight:650; font-variant-numeric:tabular-nums; }
  .ciplar { display:flex; flex-wrap:wrap; gap:6px; }
  .cip { display:inline-flex; align-items:center; gap:6px; padding:6px 12px; border-radius:99px; border:1px solid var(--cizgi); background:var(--alan); font-size:14px; cursor:pointer; user-select:none; transition:.12s; }
  .cip:hover { border-color:var(--ana); }
  .cip.on { background:var(--ana); border-color:var(--ana); color:#fff; }
  .cip.pasif { cursor:default; } .cip.pasif:hover { border-color:var(--cizgi); }
  .cip small { opacity:.75; font-size:12px; }
  .secili { display:flex; flex-wrap:wrap; gap:6px; min-height:46px; padding:8px; border:1.5px dashed var(--cizgi); border-radius:12px; margin-bottom:12px; }
  .secili .bos { color:var(--soluk); font-size:14px; padding:4px 6px; }
  .secili .cip { background:var(--ana-yumusak); border-color:transparent; color:var(--ana); font-weight:550; }
  .secili .cip b { font-weight:400; opacity:.7; }
  .marka { border-top:1px solid var(--cizgi); }
  .marka-bas { display:flex; align-items:center; gap:12px; padding:11px 2px; cursor:pointer; }
  .marka-bas .ad { font-weight:550; } .marka-bas .sayac { margin-left:auto; color:var(--soluk); font-size:13px; }
  .marka-bas .ok { color:var(--soluk); transition:transform .15s; } .marka.acik .ok { transform:rotate(180deg); }
  .marka-bas input { width:20px; height:20px; accent-color:var(--ana); }
  .modeller { display:none; flex-wrap:wrap; gap:6px; padding:0 0 12px 32px; }
  .marka.acik .modeller { display:flex; }
  #katalog { max-height:420px; overflow:auto; margin-top:10px; padding-right:4px; }
  .ekle { display:flex; gap:8px; margin-top:12px; } .ekle input { flex:1; }
  button { font:600 15px -apple-system,BlinkMacSystemFont,"Segoe UI",system-ui,sans-serif; border-radius:10px; cursor:pointer; }
  .dugme { background:var(--ana); color:#fff; border:0; padding:12px 26px; }
  .dugme:disabled { opacity:.5; cursor:default; }
  .ikincil { background:transparent; color:var(--ana); border:1px solid var(--cizgi); padding:10px 16px; }
  .bag { color:var(--soluk); font-size:13px; background:none; border:0; padding:0; text-decoration:underline; font-weight:400; }
  .alt-cubuk { position:fixed; left:0; right:0; bottom:0; z-index:5; background:color-mix(in srgb, var(--kart) 92%, transparent); backdrop-filter:blur(8px); border-top:1px solid var(--cizgi); padding:12px 16px calc(12px + env(safe-area-inset-bottom)); }
  .alt-cubuk .ic { max-width:880px; margin:0 auto; display:flex; align-items:center; gap:14px; }
  #durum { font-size:14px; color:var(--soluk); }
  #durum.iyi { color:var(--iyi); } #durum.kotu { color:var(--kotu); } #durum.degisti { color:var(--sari); }
  .sekmeler { max-width:880px; margin:12px auto 0; display:flex; gap:6px; }
  .sekme { flex:1; background:#1e293b; color:#cbd5e1; border:0; padding:9px; border-radius:10px; font-size:14px; }
  .sekme.on { background:#fff; color:#0f172a; }
  .araclar { display:grid; grid-template-columns:repeat(auto-fill,minmax(140px,1fr)); gap:8px; }
  select { width:100%; padding:10px; border:1px solid var(--cizgi); border-radius:10px; background:var(--alan); color:var(--yazi); font:inherit; font-size:15px; }
  .ilan { display:flex; gap:12px; padding:12px 0; border-top:1px solid var(--cizgi); }
  .ilan:first-child { border-top:0; }
  .ilan img, .ilan .resimsiz { width:96px; height:72px; border-radius:10px; object-fit:cover; flex:none; background:var(--alan); display:grid; place-items:center; color:var(--soluk); font-size:26px; }
  .ilan .govde { flex:1; min-width:0; }
  .ilan a.baslik-bag { color:var(--yazi); font-weight:600; text-decoration:none; display:block; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
  .ilan .fiyat { font-weight:700; } .ilan .bilgi { color:var(--soluk); font-size:13px; }
  .ilan .neden { font-size:13px; margin-top:2px; color:var(--soluk); display:-webkit-box; -webkit-line-clamp:2; -webkit-box-orient:vertical; overflow:hidden; }
  .yorum { white-space:pre-wrap; font-size:13px; line-height:1.5; margin-top:6px; padding:8px 10px; background:var(--alan); border-radius:8px; max-height:4.6em; overflow:hidden; cursor:pointer; position:relative; }
  .yorum.acik { max-height:none; }
  .yorum:not(.acik)::after { content:"devami ▾"; position:absolute; right:8px; bottom:4px; font-size:12px; color:var(--ana); background:var(--alan); padding-left:6px; }
  .puanla-bag { margin-top:6px; font-size:13px; padding:5px 12px; }
  .puanla-kutu { margin-top:8px; } .puanla-kutu textarea { min-height:90px; font-size:14px; }
  .puanla-kutu .satirlar { display:flex; gap:8px; align-items:center; margin-top:6px; } .puanla-kutu small { color:var(--soluk); }
  .rozet { display:inline-block; min-width:42px; text-align:center; padding:2px 8px; border-radius:99px; font-size:12px; font-weight:700; margin-right:6px; }
  .rozet.y { background:#dcfce7; color:#166534; } .rozet.o { background:#fef3c7; color:#92400e; } .rozet.d { background:#fee2e2; color:#991b1b; } .rozet.n { background:var(--alan); color:var(--soluk); }
  .piyasa { font-size:13px; margin-top:2px; } .kar { font-weight:700; } .kar.y { color:#15803d; } .kar.o { color:#b45309; } .kar.d { color:#b91c1c; }
  .sorun { display:grid; grid-template-columns:46px 1fr 90px 32px; gap:8px; align-items:center; padding:10px 0; border-top:1px solid var(--cizgi); }
  .sorun:first-child { border-top:0; } .sorun .kel { grid-column:2 / 5; font-size:12px; padding:6px 8px; color:var(--soluk); }
  .sorun.kapali .ad, .sorun.kapali .tl { opacity:.55; } .sorun .sil { background:none; border:0; font-size:18px; color:var(--soluk); cursor:pointer; padding:0; }
  .sorun-alt { display:flex; flex-wrap:wrap; gap:12px; align-items:center; justify-content:space-between; margin-top:10px; font-size:14px; }
  .ozet-satir { display:flex; align-items:center; gap:10px; justify-content:space-between; margin:12px 0 4px; color:var(--soluk); font-size:14px; }
  details summary { cursor:pointer; color:var(--ana); font-size:14px; font-weight:550; margin-top:12px; }
  .not { color:var(--soluk); font-size:13px; margin:8px 0 0; }
</style></head>
<body>
<header><div class="ic"><div class="logo">🚗</div><div><h1>Araba botu</h1><p id="ust_ozet">Ayarlar yukleniyor...</p></div>
  <button id="cikis" type="button" hidden>Cikis</button></div>
  <div class="sekmeler"><button class="sekme on" data-g="ayarlar" type="button">Ayarlar</button><button class="sekme" data-g="ilanlar" type="button">Ilanlar</button><button class="sekme" data-g="yorumlanan" type="button">Puanladiklarim</button></div></header>

<main id="ilanlar_gorunum" hidden>
<section class="kart genis">
  <div class="araclar">
    <select id="f_durum"><option value="uygun">Uygun olanlar</option><option value="elenen">Elenenler</option><option value="hepsi">Hepsi</option><option value="yorumlanan">Puanladiklarim</option></select>
    <select id="f_sirala"><option value="yeni">En yeni</option><option value="puan">En yuksek puan</option><option value="fiyat">En ucuz</option><option value="fiyat_azalan">En pahali</option><option value="mil">En az mil</option><option value="yil">En yeni model</option><option value="kar">En karli</option></select>
    <select id="f_kaynak"><option value="">Butun kaynaklar</option><option value="craigslist">Craigslist</option><option value="offerup">OfferUp</option><option value="facebook">Facebook</option><option value="diger">Ihale ve diger</option></select>
    <select id="f_gun"><option value="3">Son 3 gun</option><option value="7">Son 7 gun</option><option value="14" selected>Son 14 gun</option><option value="60">Son 60 gun</option></select>
  </div>
  <input type="search" id="f_q" placeholder="Baslikta ara (ornek: civic)" style="margin-top:8px">
  <div class="ozet-satir"><span id="ilan_sayisi"></span><button class="ikincil" id="yeniden" type="button">Bastan tara</button></div>
  <div id="ilan_listesi"></div>
  <p style="text-align:center"><button class="ikincil" id="daha" type="button" hidden>Daha fazla</button></p>
</section>
</main>

<main id="ayarlar_gorunum">

<section class="kart genis">
  <h2><span class="ikon">📍</span>Konum</h2>
  <p class="aciklama">Merkez zip kodunu ve yaricapi yaz. Craigslist bolgeleri, OfferUp ve eBay buna gore ayarlanir.</p>
  <div class="zip-satir">
    <div><label class="baslik" for="merkez_zip">Zip kodu</label><input type="text" inputmode="numeric" maxlength="5" id="merkez_zip" placeholder="04101"></div>
    <div class="yer bos" id="merkez_ad">Kaydedince sehir burada gorunur</div>
  </div>
  <div class="blok"><label class="baslik" for="merkez_yaricap_mil">Yaricap</label>
    <div class="kaydirici"><input type="range" id="merkez_yaricap_mil" min="10" max="400" step="5"><span class="yaricap-deger" id="yaricap_yazi"></span></div></div>
  <p class="not" id="tek_arama_not" hidden>Craigslist bu yaricapin tamamini tek aramada tariyor.</p>
  <div id="bolge_kutu"><div class="blok"><label class="baslik">Bakilacak Craigslist bolgeleri</label><div class="ciplar" id="bolge_ciplar"></div></div>
  <label class="satir" style="border-top:0;margin-top:6px"><span class="metin"><b>Bolgeleri otomatik sec</b><small>Kapatirsan bolgelere dokunup kendin secersin</small></span>
    <span class="anahtar"><input type="checkbox" id="otomatik_bolge"><i></i></span></label></div>
</section>

<section class="kart genis">
  <h2><span class="ikon">🚙</span>Marka ve model</h2>
  <p class="aciklama">Hic secim yoksa butun markalar gelir. Markanin kutusu o markanin butun modelleri demek. Sadece bazi modelleri istiyorsan markaya dokunup modelleri sec.</p>
  <div class="secili" id="secili"></div>
  <input type="search" id="ara" placeholder="Marka ya da model ara (ornek: corolla)">
  <div id="katalog"></div>
  <div class="ekle"><input type="text" id="ozel" placeholder="Listede yoksa yaz (ornek: crown victoria)"><button class="ikincil" id="ozel_ekle" type="button">Ekle</button></div>
  <p class="not"><button class="bag" id="hepsini_temizle" type="button">Secimi temizle (butun markalar gelsin)</button></p>
</section>

<section class="kart">
  <h2><span class="ikon">💵</span>Fiyat, yil, mil</h2>
  <p class="aciklama">Bu araligin disindaki ilanlar hic gelmez.</p>
  <label class="baslik">Fiyat</label>
  <div class="cift"><div class="on-ek"><input type="number" inputmode="numeric" id="min_fiyat"></div><span>-</span><div class="on-ek"><input type="number" inputmode="numeric" id="max_fiyat"></div></div>
  <div class="izgara blok">
    <div><label class="baslik" for="min_yil">En eski yil</label><input type="number" inputmode="numeric" id="min_yil"></div>
    <div><label class="baslik" for="max_mil">En fazla mil</label><input type="number" inputmode="numeric" id="max_mil" step="1000"></div>
  </div>
</section>

<section class="kart">
  <h2><span class="ikon">🛡️</span>Eleme</h2>
  <p class="aciklama">Bayileri, kotu durumdaki arabalari ve dusuk puanlilari ayiklar.</p>
  <label class="satir"><span class="metin"><b>Sadece sahibinden</b><small>Bayi ilanlarini alma</small></span><span class="anahtar"><input type="checkbox" id="sadece_sahibinden"><i></i></span></label>
  <label class="satir"><span class="metin"><b>Bayi tipi fiyatlari ele</b><small>4995, 2999 gibi</small></span><span class="anahtar"><input type="checkbox" id="dealer_fiyat_ele"><i></i></span></label>
  <label class="satir"><span class="metin"><b>Sadece temiz title</b><small>Craigslist</small></span><span class="anahtar"><input type="checkbox" id="sadece_temiz_title"><i></i></span></label>
  <div class="izgara blok">
    <div><label class="baslik" for="kural_min_puan">En az puan (1-10)</label><input type="number" inputmode="numeric" id="kural_min_puan" min="1" max="10"></div>
  </div>
</section>

<section class="kart">
  <h2><span class="ikon">🔎</span>Kaynaklar</h2>
  <p class="aciklama">Hangi sitelere baksin.</p>
  <label class="satir"><span class="metin"><b>Craigslist</b><small>Sahibinden ilanlar, aciklamayi da okur</small></span><span class="anahtar"><input type="checkbox" id="craigslist_aktif"><i></i></span></label>
  <label class="satir"><span class="metin"><b>OfferUp</b><small>Ev bilgisayarinda calisir</small></span><span class="anahtar"><input type="checkbox" id="offerup_aktif"><i></i></span></label>
  <label class="satir"><span class="metin"><b>Uncle Henry's</b><small>Su an ilanlari okuyamiyor</small></span><span class="anahtar"><input type="checkbox" id="unclehenrys_aktif"><i></i></span></label>
  <label class="satir"><span class="metin"><b>Devlet ihaleleri</b><small>Public Surplus, Municibid</small></span><span class="anahtar"><input type="checkbox" id="ihale_aktif"><i></i></span></label>
  <label class="satir"><span class="metin"><b>Kredi birligi ilanlari</b><small>Coast CCU</small></span><span class="anahtar"><input type="checkbox" id="kredibirligi_aktif"><i></i></span></label>
  <label class="satir"><span class="metin"><b>Facebook Marketplace (Apify)</b><small id="facebook_not">Apify'daki actor'unun son sonuclari</small></span><span class="anahtar"><input type="checkbox" id="facebook_aktif"><i></i></span></label>
  <div class="izgara blok">
    <div><label class="baslik" for="apify_token">Apify API token</label><input type="password" id="apify_token" autocomplete="off"></div>
    <div><label class="baslik" for="apify_actor">Apify actor id</label><input type="text" id="apify_actor" autocomplete="off"></div>
    <div><label class="baslik" for="facebook_arama_dakika">Facebook aramasi (dakikada bir)</label><input type="number" inputmode="numeric" id="facebook_arama_dakika" min="0"></div>
    <div><label class="baslik" for="facebook_ilan_sayisi">Her aramada en fazla ilan</label><input type="number" inputmode="numeric" id="facebook_ilan_sayisi" min="1"></div>
    <div><label class="baslik" for="facebook_konum">Facebook konum (sehir numarasi)</label><input type="text" id="facebook_konum" autocomplete="off"></div>
  </div>
  <label class="satir"><span class="metin"><b>Facebook ilan aciklamasini da cek</b><small>Puanlama daha iyi olur, Apify ilan basina iki kat ucret alir</small></span><span class="anahtar"><input type="checkbox" id="facebook_detay"><i></i></span></label>
  <p class="not">Token: Apify &gt; Settings &gt; API &amp; Integrations. Ucretsiz Apify (ayda 5 dolar) icin varsayilan: gunde 1 arama (1440 dk), 25 ilan, aciklama kapali. Bot, Facebook aramasini yukaridaki fiyat, yil, mil ve yaricap ayarlarinla Apify'da kendisi baslatir (0 dakika yazarsan baslatmaz). Konum: Facebook Marketplace'te konumu Portland ME yap, adres cubugundaki marketplace/ sonrasindaki numarayi yapistir.</p>
  <label class="satir"><span class="metin"><b>E-posta uyarilari</b><small id="eposta_not">Facebook, cars.com, AutoTempest</small></span><span class="anahtar"><input type="checkbox" id="eposta_aktif"><i></i></span></label>
  <div class="izgara blok">
    <div><label class="baslik" for="eposta_adres">Gmail adresi</label><input type="email" id="eposta_adres" autocomplete="off"></div>
    <div><label class="baslik" for="eposta_uygulama_sifresi">Gmail uygulama sifresi</label><input type="password" id="eposta_uygulama_sifresi" autocomplete="off"></div>
  </div>
  <p class="not">Uygulama sifresi: myaccount.google.com/apppasswords (once 2 adimli dogrulama acik olmali). Bot Gmail'i sadece okur, okundu isareti bile koymaz.</p>
  <label class="satir"><span class="metin"><b>eBay Motors</b><small id="ebay_not">Yakindan teslim</small></span><span class="anahtar"><input type="checkbox" id="ebay_aktif"><i></i></span></label>
</section>

<section class="kart">
  <h2><span class="ikon">⏱️</span>Zamanlama</h2>
  <p class="aciklama">Ne siklikla baksin, ne siklikla haber versin.</p>
  <div class="izgara">
    <div><label class="baslik" for="kontrol_araligi_dakika">Kac dakikada bir</label><input type="number" inputmode="numeric" id="kontrol_araligi_dakika" min="2"></div>
    <div><label class="baslik" for="durum_raporu_saat">"Calisiyorum" mesaji (saat)</label><input type="number" inputmode="numeric" id="durum_raporu_saat" min="0"></div>
  </div>
  <p class="not">0 saat yazarsan "calisiyorum" mesaji gelmez.</p>
  <label class="satir"><span class="metin"><b>Uygun ilanlar Telegram'a kendiliginden gelsin</b><small>Kapaliyken ilanlar sadece panelde durur. Istedigini 'Ilanlar' sekmesinde "Telegram'a gonder" ile yollarsin.</small></span><span class="anahtar"><input type="checkbox" id="telegram_ilan_gonder"><i></i></span></label>
</section>

<section class="kart genis">
  <h2><span class="ikon">📝</span>Kelimeler</h2>
  <p class="aciklama">Her satira bir tane. Ilan basliginda ve aciklamasinda aranir. "no rust" gibi olumsuz kullanimlar eleme sebebi sayilmaz.</p>
  <div class="izgara" style="grid-template-columns:repeat(auto-fill,minmax(220px,1fr))">
    <div><label class="baslik">Gorurse direkt elesin</label><textarea id="elenecek_kelimeler"></textarea></div>
    <div><label class="baslik">Elemesin ama uyarsin</label><textarea id="sari_bayrak_kelimeler"></textarea></div>
    <div><label class="baslik">Arti puan</label><textarea id="artı_kelimeler"></textarea></div>
    <div><label class="baslik">Curbstoner suphesi</label><textarea id="curbstoner_kelimeler"></textarea></div>
  </div>
</section>

<section class="kart genis">
  <h2><span class="ikon">🔧</span>Kabul ettigim sorunlar</h2>
  <p class="aciklama">Tikli sorunu olan arabalar da gelsin: elenmez, tamir maliyeti kar hesabindan duser, mesajda "en fazla su kadar teklif et" yazar. Tiksiz sorun gorulurse ilan elenir. Kelimeler ilanda aranir (Ingilizce, virgulle), Gemini de fotograf ve aciklamadan bakar.</p>
  <div id="sorun_listesi"></div>
  <div class="sorun-alt"><button class="ikincil" id="sorun_ekle" type="button">+ Sorun ekle</button>
    <label>Sorunlu arabada pazarlik payi % <input type="number" inputmode="numeric" id="sorun_pazarlik_yuzde" style="width:70px"></label></div>
</section>

<section class="kart genis">
  <h2><span class="ikon">🤖</span>Yapay zeka</h2>
  <p class="aciklama">Ilani ve fotograflari yapay zeka okusun, sadece begendiklerini gondersin. Google Gemini ucretsiz. Ucretsiz kota dolarsa bot kendi puanlamasina gecer.</p>
  <label class="satir" style="border-top:0"><span class="metin"><b>Yapay zeka degerlendirmesi</b><small id="api_durum"></small></span><span class="anahtar"><input type="checkbox" id="ai_aktif"><i></i></span></label>
  <div class="ciplar blok" id="saglayici">
    <span class="cip" data-s="gemini">Google Gemini (ucretsiz)</span><span class="cip" data-s="claude">Claude (ucretli)</span>
  </div>
  <div class="blok" id="gemini_kutu"><label class="baslik" for="gemini_api_key">Gemini API anahtari</label><input type="password" id="gemini_api_key" autocomplete="off">
    <p class="not">aistudio.google.com/apikey adresinden ucretsiz alinir.</p></div>
  <div class="blok" id="claude_kutu"><label class="baslik" for="anthropic_api_key">Anthropic API anahtari</label><input type="password" id="anthropic_api_key" autocomplete="off"></div>
  <div class="blok"><label class="baslik" for="ai_ek_kurallar">Yapay zekaya ek kurallarin (Turkce yazabilirsin)</label>
    <textarea id="ai_ek_kurallar" placeholder="ornek: Subaru'larda kafa contasi sorusu sor. 2 kapili arabalara 1 puan dusur. Manuel vites arti puan."></textarea>
    <p class="not">Yapay zeka zaten sunlari uyguluyor: fiyat/yil/mil aralikin, sectigin modeller, eleme ve uyari kelimelerin, motor/sanziman sorunu olani gecme, cerceve pasi olani gecme, bayi ve curbstoner isaretleri, hedef karin. Aciklamasi olmayan ilan en fazla 4 puan alir, cok kisa aciklama 2 puan duser.</p></div>
  <details><summary>Ayrintilar</summary>
    <div class="izgara blok">
      <div><label class="baslik">En az puan</label><input type="number" inputmode="numeric" id="ai_min_puan" min="1" max="10"></div>
      <div><label class="baslik">Hedef net kar ($)</label><input type="number" inputmode="numeric" id="hedef_net_kar"></div>
      <div><label class="baslik">Tamir tamponu ($)</label><input type="number" inputmode="numeric" id="tamir_tamponu"></div>
      <div><label class="baslik">Fotograf sayisi</label><input type="number" inputmode="numeric" id="foto_kontrol_sayisi" min="1" max="8"></div>
      <div><label class="baslik">Gemini modeli</label><input type="text" id="gemini_model"></div>
      <div><label class="baslik">Claude modeli</label><input type="text" id="claude_model"></div>
    </div>
  </details>
</section>
</main>

<div class="alt-cubuk"><div class="ic"><button class="dugme" id="kaydet">Kaydet</button><span id="durum"></span></div></div>

<script>
const KATALOG = {
  "Toyota": ["Corolla","Camry","Prius","RAV4","Sienna","Matrix","Highlander","Tacoma","Avalon","Yaris","Solara","4Runner","Tundra","Venza"],
  "Honda": ["Civic","Accord","CR-V","Fit","Odyssey","Element","Pilot","Insight","HR-V"],
  "Nissan": ["Altima","Sentra","Versa","Maxima","Rogue","Murano","Frontier","Xterra","Pathfinder","Cube","Leaf"],
  "Hyundai": ["Elantra","Sonata","Accent","Santa Fe","Tucson","Azera"],
  "Kia": ["Forte","Optima","Soul","Rio","Sorento","Sportage","Sedona"],
  "Mazda": ["Mazda3","Mazda6","CX-5","CX-7","Tribute","Protege","MX-5"],
  "Subaru": ["Forester","Outback","Impreza","Legacy","Crosstrek"],
  "Ford": ["Focus","Fusion","Escape","Ranger","Taurus","Crown Victoria","F-150","Explorer","Edge","Five Hundred"],
  "Chevrolet": ["Malibu","Impala","Cruze","Cobalt","Equinox","Silverado","S-10","Trailblazer","Sonic","Aveo","HHR","Colorado"],
  "Buick": ["LeSabre","Century","LaCrosse","Lucerne","Park Avenue","Regal"],
  "Mercury": ["Grand Marquis","Sable","Mariner","Milan"],
  "Lexus": ["ES 300","ES 330","ES 350","RX 300","RX 330","RX 350","IS 250","GS 300"],
  "Acura": ["TSX","TL","MDX","RDX","RSX"],
  "Jeep": ["Cherokee","Grand Cherokee","Liberty","Wrangler","Patriot","Compass"],
  "Dodge": ["Grand Caravan","Caravan","Dakota","Avenger","Charger","Journey"],
  "Chrysler": ["Town & Country","Pacifica","300","Sebring","PT Cruiser"],
  "Volkswagen": ["Jetta","Golf","Passat","Beetle","Tiguan"],
  "Scion": ["xB","xA","tC","xD"],
  "Pontiac": ["Vibe","G6","Grand Prix","Montana"],
  "Mitsubishi": ["Lancer","Outlander","Galant","Eclipse"],
  "Saturn": ["Ion","Vue","Aura"],
  "GMC": ["Sierra","Canyon","Envoy","Acadia"],
  "Volvo": ["S60","S40","V70","XC70","XC90"],
  "BMW": ["3 Series","5 Series","X3","X5"],
  "Mercedes-Benz": ["C-Class","E-Class"],
  "Infiniti": ["G35","G37","FX35","I35"],
  "Cadillac": ["DeVille","DTS","CTS","SRX"],
  "Lincoln": ["Town Car","MKZ"]
};
const TAKMA = {"chevrolet":["chevy"], "volkswagen":["vw"], "mercedes-benz":["mercedes"]};
const SAYI = ["sorun_pazarlik_yuzde","min_fiyat","max_fiyat","min_yil","max_mil","kontrol_araligi_dakika","foto_kontrol_sayisi","durum_raporu_saat","ai_min_puan","hedef_net_kar","tamir_tamponu","kural_min_puan","merkez_yaricap_mil","facebook_arama_dakika","facebook_ilan_sayisi"];
const TIK = ["telegram_ilan_gonder","sadece_sahibinden","sadece_temiz_title","dealer_fiyat_ele","craigslist_aktif","offerup_aktif","unclehenrys_aktif","ihale_aktif","kredibirligi_aktif","eposta_aktif","ebay_aktif","facebook_aktif","facebook_detay","ai_aktif","otomatik_bolge"];
const LISTE = ["elenecek_kelimeler","sari_bayrak_kelimeler","artı_kelimeler","curbstoner_kelimeler"];
const YAZI = ["claude_model","gemini_model","merkez_zip","ai_ek_kurallar","apify_actor","facebook_konum"];
let saglayici = "gemini";
const $ = id => document.getElementById(id);
const kucuk = s => s.toLowerCase();
const kacis = s => String(s).replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
let secim = [], bolgeSecim = [], tablo = [], merkez = null, kayitli = "";

// ---- marka / model
const markaSecili = m => secim.includes(kucuk(m));
const modelSecili = md => secim.includes(kucuk(md));
function ekle(...k) { k.map(kucuk).forEach(x => { if (!secim.includes(x)) secim.push(x); }); ciz(); }
function cikar(...k) { const s = new Set(k.map(kucuk)); secim = secim.filter(x => !s.has(x)); ciz(); }
function markaDegistir(m) {
  const takma = TAKMA[kucuk(m)] || [];
  if (markaSecili(m)) cikar(m, ...takma); else { cikar(...KATALOG[m]); ekle(m, ...takma); }
}
function modelDegistir(m, md) {
  if (modelSecili(md)) return cikar(md);
  if (markaSecili(m)) cikar(m, ...(TAKMA[kucuk(m)] || []));
  ekle(md);
}
function ciz() {
  const kutu = $("secili"); kutu.innerHTML = "";
  if (!secim.length) kutu.innerHTML = '<span class="bos">Hic secim yok: butun markalar gelir</span>';
  secim.forEach(x => {
    const c = document.createElement("span"); c.className = "cip"; c.innerHTML = `${kacis(x)} <b>✕</b>`;
    c.onclick = () => cikar(x); kutu.appendChild(c);
  });
  const q = kucuk($("ara").value.trim());
  const kat = $("katalog"); const acik = new Set([...kat.querySelectorAll(".marka.acik")].map(e => e.dataset.m));
  kat.innerHTML = "";
  Object.entries(KATALOG).forEach(([m, modeller]) => {
    const uyan = q ? modeller.filter(md => kucuk(md).includes(q)) : modeller;
    if (q && !kucuk(m).includes(q) && !uyan.length) return;
    const d = document.createElement("div"); d.className = "marka"; d.dataset.m = m;
    if (acik.has(m) || (q && uyan.length)) d.classList.add("acik");
    const kac = modeller.filter(modelSecili).length;
    d.innerHTML = `<div class="marka-bas"><input type="checkbox" ${markaSecili(m) ? "checked" : ""} aria-label="${m} butun modeller">
      <span class="ad">${m}</span><span class="sayac">${markaSecili(m) ? "butun modeller" : kac ? kac + " model" : ""}</span><span class="ok">▾</span></div><div class="modeller"></div>`;
    d.querySelector("input").onclick = e => { e.stopPropagation(); markaDegistir(m); degisti(); };
    d.querySelector(".marka-bas").onclick = () => d.classList.toggle("acik");
    const md = d.querySelector(".modeller");
    (q && !kucuk(m).includes(q) ? uyan : modeller).forEach(x => {
      const c = document.createElement("span"); c.className = "cip" + (modelSecili(x) ? " on" : ""); c.textContent = x;
      c.onclick = () => { modelDegistir(m, x); degisti(); }; md.appendChild(c);
    });
    kat.appendChild(d);
  });
}
$("ara").oninput = ciz;
$("ozel_ekle").onclick = () => { const v = $("ozel").value.trim(); if (v) { ekle(v); $("ozel").value = ""; degisti(); } };
$("ozel").onkeydown = e => { if (e.key === "Enter") { e.preventDefault(); $("ozel_ekle").click(); } };
$("hepsini_temizle").onclick = () => { secim = []; ciz(); degisti(); };

// ---- konum
function mesafe(a1, o1, a2, o2) {
  const r = 3958.8, rad = x => x * Math.PI / 180;
  const dp = rad(a2 - a1), dl = rad(o2 - o1);
  const a = Math.sin(dp/2)**2 + Math.cos(rad(a1)) * Math.cos(rad(a2)) * Math.sin(dl/2)**2;
  return 2 * r * Math.asin(Math.sqrt(a));
}
function bolgeCiz() {
  const r = +$("merkez_yaricap_mil").value;
  $("yaricap_yazi").textContent = r + " mil";
  const oto = $("otomatik_bolge").checked && merkez;
  const kutu = $("bolge_ciplar"); kutu.innerHTML = "";
  const secilen = oto ? tablo.filter(([k,,la,lo,by]) => mesafe(merkez[0], merkez[1], la, lo) <= r + by).map(b => b[0]) : bolgeSecim;
  tablo.forEach(([k, ad, la, lo]) => {
    const c = document.createElement("span");
    c.className = "cip" + (secilen.includes(k) ? " on" : "") + (oto ? " pasif" : "");
    c.innerHTML = kacis(ad) + (merkez ? ` <small>${Math.round(mesafe(merkez[0], merkez[1], la, lo))} mi</small>` : "");
    if (!oto) c.onclick = () => { bolgeSecim = bolgeSecim.includes(k) ? bolgeSecim.filter(x => x !== k) : [...bolgeSecim, k]; bolgeCiz(); degisti(); };
    kutu.appendChild(c);
  });
}
$("merkez_yaricap_mil").oninput = () => { bolgeCiz(); degisti(); };
$("otomatik_bolge").addEventListener("change", bolgeCiz);

// ---- yapay zeka saglayicisi
function saglayiciCiz() {
  document.querySelectorAll("#saglayici .cip").forEach(c => c.classList.toggle("on", c.dataset.s === saglayici));
  $("gemini_kutu").hidden = saglayici !== "gemini"; $("claude_kutu").hidden = saglayici !== "claude";
  const var_ = (window._anahtarlar || {})[saglayici];
  $("api_durum").textContent = var_ ? (saglayici === "gemini" ? "Gemini anahtari kayitli" : "Claude anahtari kayitli")
                                    : "Anahtar yok, acsan da bot kendi puanlamasini kullanir";
}
document.querySelectorAll("#saglayici .cip").forEach(c => c.onclick = () => { saglayici = c.dataset.s; saglayiciCiz(); degisti(); });

// ---- kabul ettigim sorunlar
let sorunlar = [];
function sorunCiz() {
  const kutu = $("sorun_listesi"); kutu.innerHTML = "";
  sorunlar.forEach((x, n) => {
    const el = document.createElement("div"); el.className = "sorun" + (x.tavir === "dus" ? "" : " kapali");
    el.innerHTML = `<label class="anahtar" title="Tikli: bu sorunlu arabalar da gelsin"><input type="checkbox" ${x.tavir === "dus" ? "checked" : ""}><i></i></label>
      <input class="ad" value="${kacis(x.ad)}" placeholder="Sorun adi">
      <input class="tl" type="number" inputmode="numeric" value="${+x.maliyet || 0}" title="Tahmini tamir maliyeti ($)">
      <button class="sil" type="button" title="Sil">✕</button>
      <input class="kel" value="${kacis((x.kelimeler || []).join(", "))}" placeholder="ilanda aranacak kelimeler, virgulle">`;
    const tik = el.querySelector("input[type=checkbox]");
    tik.onchange = () => { x.tavir = tik.checked ? "dus" : "ele"; el.classList.toggle("kapali", !tik.checked); };
    el.querySelector(".ad").oninput = e => x.ad = e.target.value;
    el.querySelector(".tl").oninput = e => x.maliyet = e.target.value;
    el.querySelector(".kel").oninput = e => x.kelimeler = e.target.value.split(",").map(k => k.trim()).filter(Boolean);
    el.querySelector(".sil").onclick = () => { sorunlar.splice(n, 1); sorunCiz(); degisti(); };
    kutu.appendChild(el);
  });
}
$("sorun_ekle").onclick = () => { sorunlar.push({ad: "", maliyet: 0, tavir: "dus", kelimeler: []}); sorunCiz(); degisti();
  const s = document.querySelectorAll("#sorun_listesi .ad"); s[s.length - 1].focus(); };

// ---- yukle / kaydet
function topla() {
  const g = {};
  SAYI.forEach(k => g[k] = $(k).value);
  TIK.forEach(k => g[k] = $(k).checked);
  LISTE.forEach(k => g[k] = $(k).value);
  YAZI.forEach(k => g[k] = $(k).value);
  g.aranan_modeller = secim;
  g.craigslist_bolgeleri = bolgeSecim;
  g.anthropic_api_key = $("anthropic_api_key").value;
  g.gemini_api_key = $("gemini_api_key").value;
  g.apify_token = $("apify_token").value;
  g.eposta_adres = $("eposta_adres").value;
  g.eposta_uygulama_sifresi = $("eposta_uygulama_sifresi").value;
  g.ai_saglayici = saglayici;
  g.sorunlar = sorunlar.filter(x => String(x.ad).trim()).map(x => ({ad: x.ad, maliyet: +x.maliyet || 0, tavir: x.tavir, kelimeler: x.kelimeler || []}));
  return g;
}
function degisti() {
  const d = $("durum");
  if (JSON.stringify(topla()) !== kayitli) { d.className = "degisti"; d.textContent = "Kaydedilmemis degisiklik var"; }
  else if (d.className === "degisti") { d.className = ""; d.textContent = ""; }
}
document.addEventListener("input", e => { if (e.target.id !== "ara") degisti(); });
document.addEventListener("change", degisti);
window.addEventListener("beforeunload", e => { if ($("durum").className === "degisti") { e.preventDefault(); e.returnValue = ""; } });

async function yukle() {
  const r = await fetch("ayarlar");
  if (r.status === 401) { location.href = "giris"; return; }
  const a = await r.json();
  SAYI.forEach(k => $(k).value = a[k] ?? "");
  TIK.forEach(k => $(k).checked = !!a[k]);
  LISTE.forEach(k => $(k).value = (a[k] || []).join("\n"));
  YAZI.forEach(k => $(k).value = a[k] ?? "");
  secim = (a.aranan_modeller || []).map(kucuk); ciz();
  sorunlar = JSON.parse(JSON.stringify(a.sorunlar || [])); sorunCiz();
  tablo = a.bolge_tablosu || []; bolgeSecim = a.craigslist_bolgeleri || [];
  merkez = a.merkez_lat != null ? [a.merkez_lat, a.merkez_lon] : null;
  const yer = $("merkez_ad");
  yer.textContent = a.merkez_ad ? "📍 " + a.merkez_ad : "Kaydedince sehir burada gorunur";
  yer.className = "yer" + (a.merkez_ad ? "" : " bos");
  bolgeCiz();
  $("bolge_kutu").hidden = !!merkez; $("tek_arama_not").hidden = !merkez;
  $("anthropic_api_key").value = ""; $("gemini_api_key").value = ""; $("apify_token").value = ""; $("eposta_uygulama_sifresi").value = "";
  $("eposta_adres").value = a.eposta_adres_kayitli || "";
  $("eposta_uygulama_sifresi").placeholder = a.eposta_ayarli ? "Kayitli (degistirmek icin yenisini yapistir)" : "16 harf";
  $("apify_token").placeholder = a.apify_ayarli ? "Kayitli (degistirmek icin yenisini yapistir)" : "apify_api_...";
  if (!a.apify_ayarli) $("facebook_not").textContent = "Apify token girilmemis (ya da facebook_json klasorune JSON koy)";
  $("anthropic_api_key").placeholder = a.api_key_var ? "Kayitli (degistirmek icin yenisini yapistir)" : "sk-ant-...";
  $("gemini_api_key").placeholder = a.gemini_key_var ? "Kayitli (degistirmek icin yenisini yapistir)" : "AIza...";
  saglayici = a.ai_saglayici || "gemini";
  window._anahtarlar = {gemini: a.gemini_key_var, claude: a.api_key_var};
  saglayiciCiz();
  if (!a.eposta_ayarli) $("eposta_not").textContent = "Gmail sifresi girilmemis, calismaz";
  if (!a.ebay_ayarli) $("ebay_not").textContent = "eBay anahtari girilmemis, calismaz";
  $("cikis").hidden = !a.uzak;
  const n = secim.length;
  $("ust_ozet").textContent = `$${(+a.min_fiyat).toLocaleString()}-$${(+a.max_fiyat).toLocaleString()} · ${a.min_yil}+ · ` +
    (a.merkez_ad ? `${a.merkez_ad} ${a.merkez_yaricap_mil} mil` : "merkez yok") + ` · ${n ? n + " marka/model" : "butun markalar"}`;
  kayitli = JSON.stringify(topla());
}

$("kaydet").onclick = async () => {
  const d = $("durum"), b = $("kaydet"); d.className = ""; d.textContent = "Kaydediliyor..."; b.disabled = true;
  try {
    const cevap = await fetch("kaydet", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(topla())});
    if (cevap.status === 401) { d.className = "kotu"; d.textContent = "Oturum bitmis. Telegram'a /panel yaz."; return; }
    const r = await cevap.json();
    if (r.ok) { await yukle(); d.className = "iyi"; d.textContent = "✓ Kaydedildi. Bir sonraki turda devreye girer."; }
    else { d.className = "kotu"; d.textContent = r.hatalar.join(". "); }
  } catch (e) { d.className = "kotu"; d.textContent = "Panele ulasilamadi. Interneti kontrol et."; }
  finally { b.disabled = false; }
};
// ---- ilanlar
let ilanSayfa = 0, ilanYukleniyor = false;
document.querySelectorAll(".sekme").forEach(b => b.onclick = () => {
  document.querySelectorAll(".sekme").forEach(x => x.classList.toggle("on", x === b));
  const ilan = b.dataset.g !== "ayarlar";
  if (b.dataset.g === "yorumlanan") { $("f_durum").value = "yorumlanan"; $("f_sirala").value = "puan"; $("f_gun").value = "60"; }
  else if (b.dataset.g === "ilanlar" && $("f_durum").value === "yorumlanan") { $("f_durum").value = "uygun"; $("f_sirala").value = "yeni"; }
  $("ilanlar_gorunum").hidden = !ilan; $("ayarlar_gorunum").hidden = ilan;
  document.querySelector(".alt-cubuk").hidden = ilan;
  if (ilan) ilanlariGetir(true);
});
function para(n) { return (n < 0 ? "-$" : "$") + Math.abs(n).toLocaleString(); }
function karSatiri(i) {
  if (!i.piyasa && i.kar == null) return "";
  const k = i.kar == null ? "" : ` · <span class="kar ${i.kar >= 1000 ? "y" : i.kar > 0 ? "o" : "d"}">kar ~${para(i.kar)}</span>`;
  const t = i.teklif != null && i.fiyat && i.teklif < i.fiyat ? ` · 🤝 en fazla ${i.teklif > 0 ? para(i.teklif) : "-"}` : "";
  return `<div class="piyasa">💰 ${i.piyasa ? "piyasa ~" + para(i.piyasa) : "piyasa ?"}${k}${t}</div>`;
}
function rozet(p) {
  if (p == null) return '<span class="rozet n">-</span>';
  return `<span class="rozet ${p >= 7 ? "y" : p >= 5 ? "o" : "d"}">${p}/10</span>`;
}
function tarih(t) {
  if (!t) return "";
  const d = new Date(t.replace(" ", "T")), fark = (Date.now() - d) / 36e5;
  return fark < 1 ? "az once" : fark < 24 ? Math.round(fark) + " saat once" : Math.round(fark / 24) + " gun once";
}
async function ilanlariGetir(bastan) {
  if (ilanYukleniyor) return; ilanYukleniyor = true;
  if (bastan) { ilanSayfa = 0; $("ilan_listesi").innerHTML = ""; }
  const q = new URLSearchParams({durum: $("f_durum").value, sirala: $("f_sirala").value, kaynak: $("f_kaynak").value,
                                 gun: $("f_gun").value, q: $("f_q").value, sayfa: ilanSayfa});
  try {
    const r = await fetch("ilanlar.json?" + q);
    if (r.status === 401) { location.href = "giris"; return; }
    const d = await r.json();
    $("ilan_sayisi").textContent = d.toplam + " ilan";
    const liste = $("ilan_listesi");
    if (!d.toplam) liste.innerHTML = '<p class="not">Bu secimde ilan yok.</p>';
    d.ilanlar.forEach(i => {
      const el = document.createElement("div"); el.className = "ilan";
      const bilgi = [i.fiyat ? "$" + i.fiyat.toLocaleString() : "fiyat yok", i.mil ? Math.round(i.mil / 1000) + "k mil" : "", i.konum, (i.kaynak || "").replace(/ \(.*\)/, ""), tarih(i.ilk_gorulme)].filter(Boolean);
      el.innerHTML = (i.foto ? `<img loading="lazy" referrerpolicy="no-referrer" src="${kacis(i.foto)}" alt="">` : '<div class="resimsiz">🚗</div>') +
        `<div class="govde"><a class="baslik-bag" href="${kacis(i.link)}" target="_blank" rel="noopener noreferrer">${rozet(i.puan)}${kacis(i.baslik)}</a>
         <div class="bilgi"><span class="fiyat">${kacis(bilgi[0])}</span> · ${kacis(bilgi.slice(1).join(" · "))}</div>
         ${karSatiri(i)}
         ${!i.gonderildi && i.elenme_sebebi ? `<div class="neden">❌ ${kacis(i.elenme_sebebi)}</div>` : ""}
         ${i.yorum ? `<div class="yorum">${kacis(i.yorum)}</div>` : (i.gonderildi && i.ozet ? `<div class="neden">${kacis(i.ozet)}</div>` : "")}</div>`;
      const pb = document.createElement("button"); pb.type = "button"; pb.className = "ikincil puanla-bag";
      pb.textContent = i.yorum ? "Tekrar puanla" : "Puanla";
      pb.onclick = () => puanlaAc(el, i, pb);
      el.querySelector(".govde").appendChild(pb);
      const tb = document.createElement("button"); tb.type = "button"; tb.className = "ikincil puanla-bag";
      tb.style.marginLeft = "6px";
      tb.textContent = i.telegram ? "✓ Telegram'a gitti (tekrar)" : "📲 Telegram'a gonder";
      tb.onclick = () => telegramaGonder(i, tb);
      pb.after(tb);
      const y = el.querySelector(".yorum"); if (y) y.onclick = () => y.classList.toggle("acik");
      const img = el.querySelector("img"); if (img) img.onerror = () => { img.outerHTML = '<div class="resimsiz">🚗</div>'; };
      liste.appendChild(el);
    });
    ilanSayfa++;
    $("daha").hidden = ilanSayfa * 60 >= d.toplam;
  } finally { ilanYukleniyor = false; }
}
async function telegramaGonder(i, tb) {
  tb.disabled = true; tb.textContent = "Gonderiliyor...";
  try {
    const c = await fetch("telegram", {method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify({id: i.id})});
    if (c.status === 401) throw new Error("Oturum bitmis, Telegram'a /panel yaz");
    const r = await c.json();
    if (!r.ok) throw new Error(r.hata || "Gonderilemedi");
    i.telegram = r.zaman; tb.textContent = "✓ Telegram'a gitti (tekrar)";
  } catch (e) { tb.textContent = "📲 Telegram'a gonder"; alert(e.message || "Baglanti hatasi"); }
  finally { tb.disabled = false; }
}
function puanlaGoster(el, i, pb, r) {
  i.puan = r.puan; i.yorum = r.yorum;
  el.querySelector(".rozet").outerHTML = rozet(r.puan);
  let y = el.querySelector(".yorum");
  if (!y) { y = document.createElement("div"); y.className = "yorum"; y.onclick = () => y.classList.toggle("acik"); pb.before(y); }
  y.textContent = r.yorum; y.classList.add("acik");
  pb.textContent = "Tekrar puanla"; pb.disabled = false;
}
async function puanlaGonder(i, ekstra) {
  const cevap = await fetch("puanla", {method:"POST", headers:{"Content-Type":"application/json"},
                                       body: JSON.stringify(Object.assign({id: i.id}, ekstra))});
  if (cevap.status === 401) throw new Error("Oturum bitmis, Telegram'a /panel yaz");
  return cevap.json();
}
async function puanlaAc(el, i, pb) {
  const eski = el.querySelector(".puanla-kutu"); if (eski) eski.remove();
  pb.disabled = true; pb.textContent = "Gemini ilani okuyor (10-40 sn)...";
  let r;
  try { r = await puanlaGonder(i, {link_ile: true}); }
  catch (e) { r = {ok: false, okunamadi: true, hata: e.message || "Baglanti hatasi"}; }
  if (r.ok) return puanlaGoster(el, i, pb, r);
  pb.textContent = i.yorum ? "Tekrar puanla" : "Puanla"; pb.disabled = false;
  const k = document.createElement("div"); k.className = "puanla-kutu";
  k.innerHTML = `<p class="not" style="margin:0 0 6px">${kacis(r.hata || "Okunamadi")}</p>
    <textarea placeholder="OfferUp'ta ilani ac, aciklamayi kopyalayip buraya yapistir. Bos birakirsan baslik, fiyat, mil ve fotografa gore puanlar."></textarea>
    <div class="satirlar"><button class="dugme" type="button" style="padding:8px 18px">Gonder</button><small></small></div>`;
  pb.after(k);
  const bt = k.querySelector("button"), not = k.querySelector("small");
  bt.onclick = async () => {
    bt.disabled = true; not.textContent = "Degerlendiriliyor...";
    try {
      const s = await puanlaGonder(i, {aciklama: k.querySelector("textarea").value});
      if (!s.ok) { not.textContent = s.hata; bt.disabled = false; return; }
      k.remove(); puanlaGoster(el, i, pb, s);
    } catch (e) { not.textContent = "Baglanti hatasi, tekrar dene."; bt.disabled = false; }
  };
}
["f_durum","f_sirala","f_kaynak","f_gun"].forEach(id => $(id).onchange = () => ilanlariGetir(true));
let araZaman; $("f_q").oninput = () => { clearTimeout(araZaman); araZaman = setTimeout(() => ilanlariGetir(true), 300); };
$("daha").onclick = () => ilanlariGetir(false);
$("yeniden").onclick = async () => {
  if (!confirm("Butun siteler bastan taranip bulunan ilanlar yeni kurallara gore yeniden degerlendirilecek. Telegram'a tek tek mesaj gelmez, bitince ozet gelir. Baslasin mi?")) return;
  const r = await fetch("yeniden", {method:"POST"});
  $("ilan_sayisi").textContent = r.ok ? "Bastan tarama basladi. Birkac dakika sonra bu listeyi yenile." : "Baslatilamadi.";
};

$("cikis").onclick = async () => { await fetch("cikis", {method:"POST"}); location.href = "giris"; };
yukle();
</script></body></html>"""

GIRIS_SAYFASI = """<!DOCTYPE html><html lang="tr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Araba botu</title>
<style>body{font:16px/1.5 system-ui,sans-serif;max-width:480px;margin:60px auto;padding:0 18px;color:#1d2330}
@media (prefers-color-scheme: dark){body{background:#0f1218;color:#e6e9ef}}</style></head>
<body><h1 style="font-size:22px">Araba botu paneli</h1><p>{mesaj}</p></body></html>"""


class Isleyici(BaseHTTPRequestHandler):
    uzak = False          # sunucuda True: her istek giris ister
    izinli_koken = ()     # kaydet isteginin gelebilecegi adresler

    def _gonder(self, kod, govde, tip="application/json; charset=utf-8", basliklar=()):
        veri = govde.encode("utf-8")
        self.send_response(kod)
        self.send_header("Content-Type", tip)
        self.send_header("Content-Length", str(len(veri)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        # "no-referrer" tarayicinin Origin basligini "null" yapiyor, giris reddediliyordu
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in basliklar:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(veri)

    def _giris_sayfasi(self, kod, mesaj, basliklar=()):
        self._gonder(kod, GIRIS_SAYFASI.replace("{mesaj}", mesaj), "text/html; charset=utf-8", basliklar)

    def _oturum_gecerli(self):
        if not self.uzak:
            return True
        c = SimpleCookie(self.headers.get("Cookie", ""))
        if CEREZ not in c:
            return False
        bitis = _oturumlar().get(_ozet_al(c[CEREZ].value))
        return bool(bitis and bitis > time.time())

    def do_GET(self):
        yol = urlparse(self.path)
        if yol.path == "/pc/ayarlar" and self.uzak:
            # ev bilgisayarindaki OfferUp botu: filtreler + yapay zeka ayarlari (sadece HTTPS uzerinden gelir)
            import hmac
            import ayar_paylas
            import telegram_komut
            a = oku()
            if not hmac.compare_digest(self.headers.get("X-Anahtar", ""), ayar_paylas.anahtar(a)):
                return self._gonder(404, "{}")
            import konum
            a = konum.uygula(a)
            d = {k: a[k] for k in ayar_paylas.PAYLASILAN + ayar_paylas.GIZLI_PAYLASILAN if k in a}
            d["_tara"] = telegram_komut.TARA_SAYACI[0]
            return self._gonder(200, json.dumps(d, ensure_ascii=False))
        if yol.path == "/giris":
            # link onizleme botlari linki acinca token harcanmasin diye giris bir dugmeyle (POST) yapilir
            token = parse_qs(yol.query).get("t", [""])[0]
            if not self.uzak:
                return self._gonder(302, "", basliklar=[("Location", "/")])
            if not token:
                return self._giris_sayfasi(200, "Girmek icin Telegram'da bota <b>/panel</b> yaz ve gelen linke dokun.")
            guvenli = "".join(ch for ch in token if ch.isalnum() or ch in "-_")
            return self._giris_sayfasi(200, f'''<form method="post" action="/giris">
                <input type="hidden" name="t" value="{guvenli}">
                <button style="font:600 17px system-ui;padding:12px 28px;border:0;border-radius:8px;background:#1f6feb;color:#fff">Panele gir</button></form>''')
        if not self._oturum_gecerli():
            if yol.path in ("/ayarlar", "/ilanlar.json"):
                return self._gonder(401, "{}")
            return self._giris_sayfasi(401, "Girmek icin Telegram'da bota <b>/panel</b> yaz ve gelen linke dokun.")
        if yol.path in ("/", "/index.html"):
            self._gonder(200, SAYFA, "text/html; charset=utf-8")
        elif yol.path == "/ilanlar.json":
            self._gonder(200, json.dumps(ilanlari_listele(parse_qs(yol.query)), ensure_ascii=False))
        elif yol.path == "/ayarlar":
            d = disari_ver(oku())
            d["uzak"] = self.uzak
            self._gonder(200, json.dumps(d, ensure_ascii=False))
        else:
            self._gonder(404, "{}")

    def _giris(self, token):
        if not self.uzak:
            return self._gonder(302, "", basliklar=[("Location", "/")])
        bitis = _giris_linkleri.pop(_ozet_al(token), None) if token else None
        if not bitis or bitis < time.time():
            return self._giris_sayfasi(
                403, "Bu link gecersiz ya da suresi dolmus (linkler 10 dakika gecerli ve tek kullanimlik). "
                     "Telegram'da bota <b>/panel</b> yazip yenisini al.")
        oturum = secrets.token_urlsafe(32)
        with _kilit:
            d = _oturumlar()
            d[_ozet_al(oturum)] = time.time() + OTURUM_OMRU
            _oturumlari_yaz(d)
        cerez = f"{CEREZ}={oturum}; Path=/; Max-Age={OTURUM_OMRU}; HttpOnly; Secure; SameSite=Strict"
        # linkteki token adres cubugunda kalmasin diye ana sayfaya yonlendir
        self._gonder(302, "", basliklar=[("Set-Cookie", cerez), ("Location", "/")])

    def do_POST(self):
        yol = urlparse(self.path).path
        # baska bir sitenin tarayicin uzerinden ayar degistirmesini engelle
        koken = self.headers.get("Origin")
        if koken and koken not in self.izinli_koken:
            if yol == "/giris":
                return self._giris_sayfasi(403, "Giris reddedildi. Telegram'da bota <b>/panel</b> yazip yeni linkle tekrar dene.")
            return self._gonder(403, json.dumps({"ok": False, "hatalar": ["izin yok"]}))
        if yol == "/giris" and self.uzak:
            uzunluk = min(int(self.headers.get("Content-Length", 0) or 0), 2000)
            token = parse_qs(self.rfile.read(uzunluk).decode("utf-8", "ignore")).get("t", [""])[0]
            return self._giris(token)
        if not self._oturum_gecerli():
            return self._gonder(401, json.dumps({"ok": False, "hatalar": ["giris gerekli"]}))
        if yol == "/cikis":
            c = SimpleCookie(self.headers.get("Cookie", ""))
            if CEREZ in c:
                with _kilit:
                    d = _oturumlar()
                    d.pop(_ozet_al(c[CEREZ].value), None)
                    _oturumlari_yaz(d)
            return self._gonder(200, "{}", basliklar=[("Set-Cookie", f"{CEREZ}=; Path=/; Max-Age=0; Secure; HttpOnly")])
        if yol == "/puanla":
            try:
                uzunluk = int(self.headers.get("Content-Length", 0))
                gelen = json.loads(self.rfile.read(min(uzunluk, 100_000)) or b"{}")
                puan, yorum, _, _ = ilan_puanla(ilan_id=str(gelen.get("id", "")), aciklama=str(gelen.get("aciklama", "")),
                                                link_ile=bool(gelen.get("link_ile")))
            except Okunamadi as e:
                return self._gonder(200, json.dumps({"ok": False, "okunamadi": True, "hata": str(e)}, ensure_ascii=False))
            except (ValueError, json.JSONDecodeError) as e:
                return self._gonder(200, json.dumps({"ok": False, "hata": str(e)}, ensure_ascii=False))
            except Exception as e:   # beklenmeyen hata: paneli dusurme, sebebini goster
                print(f"puanla hatasi: {e!r}", flush=True)
                return self._gonder(200, json.dumps({"ok": False, "okunamadi": True,
                                                     "hata": f"Puanlanamadi ({type(e).__name__}). Aciklamayi yapistirip tekrar dene."},
                                                    ensure_ascii=False))
            return self._gonder(200, json.dumps({"ok": True, "puan": puan, "yorum": yorum}, ensure_ascii=False))
        if yol == "/telegram":
            try:
                uzunluk = int(self.headers.get("Content-Length", 0))
                gelen = json.loads(self.rfile.read(min(uzunluk, 10_000)) or b"{}")
                zaman = telegrama_gonder(str(gelen.get("id", "")))
            except (ValueError, json.JSONDecodeError) as e:
                return self._gonder(200, json.dumps({"ok": False, "hata": str(e)}, ensure_ascii=False))
            return self._gonder(200, json.dumps({"ok": True, "zaman": zaman}))
        if yol == "/yeniden":
            yeniden_tarama_iste()
            return self._gonder(200, json.dumps({"ok": True}))
        if yol != "/kaydet":
            return self._gonder(404, "{}")
        try:
            uzunluk = int(self.headers.get("Content-Length", 0))
            if uzunluk > 200_000:
                return self._gonder(413, "{}")
            gelen = json.loads(self.rfile.read(uzunluk) or b"{}")
            ayar, hatalar = gelen_ayari_uygula(gelen)
        except (ValueError, json.JSONDecodeError) as e:
            return self._gonder(400, json.dumps({"ok": False, "hatalar": [str(e)]}))
        if hatalar:
            return self._gonder(200, json.dumps({"ok": False, "hatalar": hatalar}, ensure_ascii=False))
        yaz(ayar)
        print("Ayarlar kaydedildi.", flush=True)
        self._gonder(200, json.dumps({"ok": True}))

    def log_message(self, *a):
        pass


def sunucuda_baslat(log=print):
    """Bot sunucudayken cagrilir: paneli sadece sunucunun icinden (127.0.0.1) acar.
    Disaridan erisim Caddy uzerinden HTTPS ile gelir (panel_kurulum.sh)."""
    ayar = oku()
    adres = str(ayar.get("panel_adres", "")).strip().rstrip("/")
    if not adres:
        log("Panel kurulu degil (config.json'da panel_adres yok). Kurmak icin: bash panel_kurulum.sh")
        return
    Isleyici.uzak = True
    Isleyici.izinli_koken = (adres,)
    try:
        sunucu = ThreadingHTTPServer(("127.0.0.1", PORT), Isleyici)
    except OSError as e:
        log(f"Panel baslatilamadi: {e}")
        return
    threading.Thread(target=sunucu.serve_forever, daemon=True).start()
    log(f"Ayar paneli acik: {adres} (giris icin Telegram'a /panel)")


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    uzak_adres = panel_adresi(oku()) if "--yerel" not in sys.argv else ""
    if uzak_adres:
        print(f"Ayarlar artik sunucuda: {uzak_adres}")
        print("Ilk kez aciyorsan ya da 'giris' sayfasi gelirse Telegram'da bota /panel yaz ve gelen linke tikla.")
        webbrowser.open(uzak_adres)
        return
    Isleyici.uzak = False
    Isleyici.izinli_koken = (f"http://localhost:{PORT}", f"http://127.0.0.1:{PORT}")
    sunucu = ThreadingHTTPServer(("127.0.0.1", PORT), Isleyici)
    adres = f"http://localhost:{PORT}"
    print(f"Ayar paneli acik: {adres}")
    print("Bu pencere acik kaldikca panel calisir. Isin bitince kapatabilirsin, bot etkilenmez.")
    if "--tarayici-acma" not in sys.argv:
        threading.Timer(0.8, lambda: webbrowser.open(adres)).start()
    sunucu.serve_forever()


if __name__ == "__main__":
    main()
