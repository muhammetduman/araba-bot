# -*- coding: utf-8 -*-
"""
Araba flip botu
Craigslist ve OfferUp'tan sahibinden araba ilanlarini ceker, filtreler,
istenirse fotograflarda galeri/bayi isareti arar,
yeni ve uygun olanlari Telegram'a gonderir.
Ayarlari degistirmek icin: 5_ayarlar_paneli.bat

Calistirmak icin:   py bot.py
Tek tur denemek:    py bot.py --tek
"""

import base64
import json
import re
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path

import requests
from bs4 import BeautifulSoup

KLASOR = Path(__file__).resolve().parent
AYAR_DOSYASI = KLASOR / "config.json"
VERITABANI = KLASOR / ("ilanlar_offerup_pc.db" if "--offerup-pc" in sys.argv else "ilanlar.db")

TARAYICI = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
}

DENEME_SINIRI = 10   # --hepsi ile denemede en fazla kac ilan gonderilsin
TUR_GONDERIM_SINIRI = 10   # bir kaynaktan tek turda en fazla kac mesaj (filtre degisince telefon bombalanmasin)
DETAY_BEKLEME_DK = 30      # site ilan sayfasini engellerse bu kadar dakika ilan sayfasi acma
DETAY_ENGEL = {}           # kaynak adi -> engelin bitecegi zaman

TELEFON_DESENI = re.compile(r"\(?\b(\d{3})\)?[\s.\-]*(\d{3})[\s.\-]*(\d{4})\b")


# ---------------------------------------------------------------- yardimcilar

PC_OFFERUP = "--offerup-pc" in sys.argv


def ayarlari_oku():
    with open(AYAR_DOSYASI, encoding="utf-8-sig") as f:
        ayar = json.load(f)
    if PC_OFFERUP:
        # ev bilgisayarinda sadece OfferUp'a bakar; gerisini sunucu yapiyor
        ayar.update(craigslist_bolgeleri=[], offerup_aktif=True, eposta_aktif=False, ebay_aktif=False)
    return ayar


LOG_DOSYASI = KLASOR / "bot_log.txt"


def log(mesaj):
    satir = f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {mesaj}"
    print(satir, flush=True)
    try:
        with open(LOG_DOSYASI, "a", encoding="utf-8") as f:
            f.write(satir + "\n")
    except OSError:
        pass


OLUMSUZLAR = ("no ", "zero ", "free of ", "without ", "not ", "never ", "doesn't ", "does not ",
              "doesnt ", "don't ", "dont ", "isn't ", "nothing ", "absolutely no ", "never had ",
              "no signs of ", "no sign of ", "0 ")


def kelime_var_mi(metin, kelimeler, olumsuzu_say=True):
    """Metinde gecen kelimeleri (tam kelime olarak) dondurur.
    olumsuzu_say=False ise 'no rust', 'rust free', 'never overheats' gibi olumsuz kullanimlari atlar."""
    bulunan = []
    for k in kelimeler:
        desen = re.compile(r"(?<![a-z])" + re.escape(k.lower()) + r"(?![a-z])")
        for m in desen.finditer(metin):
            if not olumsuzu_say:
                once = metin[max(0, m.start() - 20):m.start()]
                sonra = metin[m.end():m.end() + 6]
                # "no rust", "rust free", "no accidents or rust" gibi
                if (once.endswith(OLUMSUZLAR) or re.match(r"[\s-]*free", sonra)
                        or re.search(r"\b(no|zero|never|without)\b[a-z ]{0,20}\b(or|and|nor)\s*$", once)):
                    continue
            bulunan.append(k)
            break
    return bulunan


def fiyat_sayi(yazi):
    """'$3,500' -> 3500, '1000.00' -> 1000"""
    yazi = re.sub(r"[^\d.]", "", str(yazi or ""))
    yazi = re.sub(r"\.\d{1,2}$", "", yazi).replace(".", "")
    return int(yazi) if yazi else None


# ---------------------------------------------------------------- veritabani

def veritabani_ac():
    db = sqlite3.connect(VERITABANI)
    db.execute("""CREATE TABLE IF NOT EXISTS ilanlar (
        id TEXT PRIMARY KEY,
        kaynak TEXT,
        baslik TEXT,
        fiyat INTEGER,
        konum TEXT,
        link TEXT,
        telefon TEXT,
        ilk_gorulme TEXT,
        son_gorulme TEXT,
        gonderildi INTEGER DEFAULT 0,
        elenme_sebebi TEXT
    )""")
    sutunlar = {r[1] for r in db.execute("PRAGMA table_info(ilanlar)")}
    if "aciklama" not in sutunlar:   # eski veritabanina yeni sutun ekle
        db.execute("ALTER TABLE ilanlar ADD COLUMN aciklama TEXT")
    db.commit()
    return db


def ilan_biliniyor_mu(db, ilan_id):
    return db.execute("SELECT 1 FROM ilanlar WHERE id=?", (ilan_id,)).fetchone() is not None


def son_gorulmeyi_guncelle(db, ilan_id, fiyat):
    db.execute("UPDATE ilanlar SET son_gorulme=?, fiyat=COALESCE(?, fiyat) WHERE id=?",
               (datetime.now().isoformat(timespec="seconds"), fiyat, ilan_id))


def ilan_kaydet(db, ilan, gonderildi, sebep):
    simdi = datetime.now().isoformat(timespec="seconds")
    db.execute("""INSERT OR REPLACE INTO ilanlar
        (id, kaynak, baslik, fiyat, konum, link, telefon, ilk_gorulme, son_gorulme, gonderildi, elenme_sebebi, aciklama)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
        (ilan["id"], ilan["kaynak"], ilan["baslik"], ilan["fiyat"], ilan["konum"],
         ilan["link"], ilan.get("telefon"), simdi, simdi, int(gonderildi), sebep,
         ((ilan.get("aciklama") or "") + " || " + (ilan.get("ozellikler") or "")).strip(" |")))
    db.commit()


def telefon_kac_ilanda(db, telefon, haric_id):
    if not telefon:
        return 0
    satir = db.execute("SELECT COUNT(*) FROM ilanlar WHERE telefon=? AND id<>?",
                       (telefon, haric_id)).fetchone()
    return satir[0]


# ---------------------------------------------------------------- craigslist

def craigslist_ara(bolge, ayar):
    params = {
        "min_price": ayar["min_fiyat"],
        "max_price": ayar["max_fiyat"],
        "min_auto_year": ayar["min_yil"],
        "max_auto_miles": ayar["max_mil"],
        "sort": "date",
    }
    if ayar.get("sadece_temiz_title"):
        params["auto_title_status"] = 1
    yol = "cto" if ayar.get("sadece_sahibinden") else "cta"   # cto = sahibinden
    url = f"https://{bolge}.craigslist.org/search/{yol}"

    cevap = requests.get(url, params=params, headers=TARAYICI, timeout=30)
    log(f"{bolge}: HTTP {cevap.status_code}, sayfa {len(cevap.text)} karakter -> {cevap.url}")
    cevap.raise_for_status()
    sayfa = BeautifulSoup(cevap.text, "html.parser")

    ilanlar = []
    for li in sayfa.select("li.cl-static-search-result"):
        a = li.find("a", href=True)
        if not a:
            continue
        link = a["href"].split("?")[0].rstrip("/")
        # eski bicim: .../7801234567.html   yeni bicim: .../view/d/baslik/gRe4WVQgVyKD4RnvgQXWuV
        m = re.search(r"/(\d+)\.html$", link) or re.search(r"/([A-Za-z0-9]{8,})$", link)
        if not m:
            continue
        baslik_el = li.select_one(".title")
        fiyat_el = li.select_one(".price")
        konum_el = li.select_one(".location")
        ilanlar.append({
            "id": "cl-" + m.group(1),
            "kaynak": f"Craigslist ({bolge})",
            "baslik": (baslik_el.get_text(strip=True) if baslik_el else li.get("title", "")).strip(),
            "fiyat": fiyat_sayi(fiyat_el.get_text() if fiyat_el else ""),
            "konum": konum_el.get_text(strip=True) if konum_el else "",
            "link": link,
        })
    if not ilanlar:
        # ne geldigini gorebilmek icin sayfayi kaydet
        (KLASOR / f"debug_{bolge}.html").write_text(cevap.text, encoding="utf-8")
        log(f"{bolge}: ilan cikarilamadi, sayfa debug_{bolge}.html olarak kaydedildi")
    return ilanlar


def craigslist_detay(ilan):
    """Ilan sayfasini acip aciklama, yil, mil gibi bilgileri ekler."""
    cevap = requests.get(ilan["link"], headers=TARAYICI, timeout=30)
    if cevap.status_code in (404, 410):
        ilan["kaldirilmis"] = True
        return ilan
    cevap.raise_for_status()
    sayfa = BeautifulSoup(cevap.text, "html.parser")

    govde =sayfa.select_one("#postingbody") or sayfa.select_one("section.body, .posting-body, .postingbody")
    aciklama = govde.get_text(" ", strip=True) if govde else ""
    if not aciklama:
        meta = sayfa.find("meta", attrs={"property": "og:description"}) or sayfa.find("meta", attrs={"name": "description"})
        aciklama = meta.get("content", "") if meta else ""
        ornek = KLASOR / "debug_ilan_sayfasi.html"
        if not ornek.exists():
            ornek.write_text(cevap.text, encoding="utf-8")
            log("ilan aciklamasi bulunamadi, ornek sayfa debug_ilan_sayfasi.html olarak kaydedildi")
    aciklama = aciklama.replace("QR Code Link to This Post", "").strip()

    ozellikler = [s.get_text(" ", strip=True) for s in sayfa.select(".attrgroup span, .attrgroup .attr")]
    ilan["aciklama"] = aciklama
    ilan["ozellikler"] = " | ".join(dict.fromkeys(o for o in ozellikler if o))

    tel = TELEFON_DESENI.search(aciklama)
    ilan["telefon"] = "".join(tel.groups()) if tel else None
    ilan["fotolar"] = craigslist_fotolari(cevap.text)
    return ilan


def craigslist_fotolari(html):
    """Ilan sayfasindaki fotograf adreslerini 600x450 boyutunda, sirasiyla dondurur."""
    fotolar = []
    for m in re.finditer(r"https://images\.craigslist\.org/([A-Za-z0-9_]+?)_(?:\d+x\d+c?)\.jpg", html):
        url = f"https://images.craigslist.org/{m.group(1)}_600x450.jpg"
        if url not in fotolar:
            fotolar.append(url)
    return fotolar


# ---------------------------------------------------------------- offerup

def next_data(html):
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    return json.loads(m.group(1)) if m else None


def json_icinde_ara(o, kosul):
    """JSON agacinda kosulu saglayan ilk sozlugu bulur."""
    if isinstance(o, dict):
        if kosul(o):
            return o
        for v in o.values():
            bulunan = json_icinde_ara(v, kosul)
            if bulunan is not None:
                return bulunan
    elif isinstance(o, list):
        for v in o:
            bulunan = json_icinde_ara(v, kosul)
            if bulunan is not None:
                return bulunan
    return None


def offerup_ara(ayar):
    sehir = ayar.get("offerup_sehir", "portland-me")
    params = {
        # OfferUp sadece belirli mesafeleri kabul ediyor, istenene en yakin buyuk olani sec
        "DISTANCE": next((d for d in (5, 25, 30, 80, 100, 200, 1500)
                          if d >= int(ayar.get("offerup_yaricap_mil", 200))), 1500),
        "SORT": "-posted",
        "PRICE_MIN": ayar["min_fiyat"],
        "PRICE_MAX": ayar["max_fiyat"],
        "VEH_YEAR_MIN": ayar["min_yil"],
        "VEH_MILEAGE": ayar["max_mil"],
    }
    if ayar.get("sadece_sahibinden"):
        params["SELLER_TYPE"] = "C2C"
    url = f"https://offerup.com/c/cars-and-trucks/in/{sehir}"
    cevap = requests.get(url, params=params, headers=TARAYICI, timeout=30)
    log(f"offerup: HTTP {cevap.status_code}, sayfa {len(cevap.text)} karakter")
    cevap.raise_for_status()

    veri = next_data(cevap.text)
    if not veri:
        (KLASOR / "debug_offerup.html").write_text(cevap.text, encoding="utf-8")
        log("offerup: sayfada veri bulunamadi, debug_offerup.html kaydedildi")
        return []

    sf = veri.get("props", {}).get("pageProps", {}).get("searchFeedResponse", {})

    # filtrelerin site tarafinda uygulanip uygulanmadigini logla
    secili = []
    for f in sf.get("filters", []):
        for o in f.get("options") or []:
            if o.get("isSelected") and not o.get("isDefault"):
                secili.append(f"{f.get('targetName')}={o.get('value')}")
        for sinir in (f.get("lowerBound"), f.get("upperBound")):
            if isinstance(sinir, dict) and sinir.get("value") not in (None, ""):
                secili.append(f"{sinir.get('targetName')}={sinir.get('value')}")
    log(f"offerup: sitede uygulanan filtreler: {', '.join(secili) or 'gorunmuyor (bot kendi filtreler)'}")

    ilanlar = []
    for tile in sf.get("looseTiles", []):
        l = tile.get("listing")
        if not l or not l.get("listingId"):
            continue
        ilanlar.append({
            "id": "ou-" + l["listingId"],
            "kaynak": "OfferUp",
            "baslik": (l.get("title") or "").strip(),
            "fiyat": fiyat_sayi(l.get("price")),
            "konum": l.get("locationName") or "",
            "link": f"https://offerup.com/item/detail/{l['listingId']}",
            "mil": l.get("vehicleMiles"),
            "yil_zorunlu": True,
        })
    return ilanlar


def offerup_detay(ilan):
    """Ilan sayfasindan aciklama ve satici bilgilerini ekler."""
    cevap = requests.get(ilan["link"], headers=TARAYICI, timeout=30)
    if cevap.status_code in (404, 410):
        ilan["kaldirilmis"] = True
        return ilan
    cevap.raise_for_status()
    veri = next_data(cevap.text) or {}

    ornek = KLASOR / "debug_offerup_ilan.html"
    if not ornek.exists():   # ilk ilan sayfasini Claude incelesin diye sakla
        ornek.write_text(cevap.text, encoding="utf-8")

    l = json_icinde_ara(veri, lambda d: isinstance(d.get("description"), str) and "title" in d) or {}
    ilan["aciklama"] = (l.get("description") or "").strip()

    ozellik = []
    for anahtar in ("vehicleYear", "vehicleMake", "vehicleModel", "vehicleMiles", "condition"):
        deger = json_icinde_ara(veri, lambda d, a=anahtar: d.get(a) not in (None, ""))
        if deger:
            ozellik.append(f"{anahtar}: {deger[anahtar]}")
    ilan["ozellikler"] = " | ".join(ozellik)
    ilan["fotolar"] = offerup_fotolari(l, cevap.text)

    satici = json_icinde_ara(veri, lambda d: "id" in d and any(
        k in d for k in ("joinDate", "dateJoined", "memberSince", "isTruyouVerified", "ratingSummary")))
    if satici:
        bilgi = []
        for k in ("name", "firstName", "joinDate", "dateJoined", "memberSince"):
            if satici.get(k):
                bilgi.append(f"{k}: {satici[k]}")
        if satici.get("isTruyouVerified") is not None:
            bilgi.append("dogrulanmis" if satici["isTruyouVerified"] else "dogrulanmamis")
        puan = satici.get("ratingSummary") or {}
        if isinstance(puan, dict) and puan.get("count") is not None:
            bilgi.append(f"puan {puan.get('average')} ({puan.get('count')} yorum)")
        ilan["satici"] = ", ".join(bilgi)
        # ayni saticinin birden fazla araba ilani -> curbstoner kontrolu (telefon alanini yeniden kullaniyoruz)
        ilan["telefon"] = f"ou-satici-{satici['id']}"
    else:
        tel = TELEFON_DESENI.search(ilan["aciklama"])
        ilan["telefon"] = "".join(tel.groups()) if tel else None
    return ilan


def offerup_fotolari(ilan_json, html):
    """Once ilanin kendi 'photos' alanindan, bulamazsa sayfadaki OfferUp resim adreslerinden toplar."""
    def adresleri_topla(o):
        if isinstance(o, dict):
            return [u for v in o.values() for u in adresleri_topla(v)]
        if isinstance(o, list):
            return [u for v in o for u in adresleri_topla(v)]
        if isinstance(o, str) and o.startswith("https://images.offerup.com/"):
            return [o]
        return []

    adresler = []
    photos = ilan_json.get("photos") if isinstance(ilan_json, dict) else None
    for p in photos or []:
        boyutlar = adresleri_topla(p)   # ayni fotografin farkli boyutlari, en buyugunu al
        if boyutlar:
            adresler.append(max(boyutlar, key=_foto_boyutu))
    if not adresler:
        adresler = re.findall(r'https://images\.offerup\.com/[^"\'\s\\]+?\.(?:jpe?g|webp|png)', html)
    return list(dict.fromkeys(adresler))


def _foto_boyutu(url):
    m = re.search(r"/(\d+)x(\d+)/", url)
    return int(m.group(1)) * int(m.group(2)) if m else 0


# ---------------------------------------------------------------- fotograf kontrolu

FOTO_SORUSU = """These are photos from a used-car listing that claims to be a private seller.
I want to skip cars sold by dealers or curbstoners (people who flip cars while posing as private owners).

Look for clear signs the car is at or from a dealership:
- dealership signs, banners, or building signage in the background
- a lot with rows of other cars for sale, price stickers or numbers written on windshields
- a license plate frame, plate, or sticker showing a dealer name or logo, or dealer / temporary plates
- dealer window stickers, stock numbers, or watermarks with a dealer name

A plate frame from where the car was originally bought years ago is weak evidence on its own.
A normal driveway, street, or parking lot is not evidence.

Answer in Turkish in the "aciklama" field, one short sentence about what you saw."""

FOTO_SEMASI = {
    "type": "object",
    "properties": {
        "galeri_isareti": {"type": "boolean"},
        "guven": {"type": "string", "enum": ["yuksek", "orta", "dusuk"]},
        "aciklama": {"type": "string"},
    },
    "required": ["galeri_isareti", "guven", "aciklama"],
    "additionalProperties": False,
}

_foto_uyarildi = set()


def _bir_kere_log(anahtar, mesaj):
    if anahtar not in _foto_uyarildi:
        _foto_uyarildi.add(anahtar)
        log(mesaj)


def foto_indir(url):
    r = requests.get(url, headers=TARAYICI, timeout=30)
    r.raise_for_status()
    tip = r.headers.get("Content-Type", "").split(";")[0].strip().lower()
    if tip == "image/jpg":
        tip = "image/jpeg"
    if tip not in ("image/jpeg", "image/png", "image/webp", "image/gif") or len(r.content) > 4_500_000:
        return None
    return {"type": "image", "source": {"type": "base64", "media_type": tip,
                                        "data": base64.standard_b64encode(r.content).decode("ascii")}}


def foto_kontrol(ilan, ayar):
    """Fotograflarda galeri isareti var mi? Sonuc sozlugu ya da None (kontrol yapilamadi) dondurur."""
    if not ayar.get("foto_kontrol_aktif"):
        return None
    anahtar = str(ayar.get("anthropic_api_key", "")).strip()
    if not anahtar:
        _bir_kere_log("anahtar", "fotograf kontrolu acik ama API anahtari yok, atlaniyor (ayar panelinden ekle)")
        return None
    try:
        import anthropic
    except ImportError:
        _bir_kere_log("paket", "fotograf kontrolu icin 'anthropic' paketi kurulu degil: py -m pip install anthropic")
        return None

    fotolar = []
    for url in ilan.get("fotolar", [])[: max(1, int(ayar.get("foto_kontrol_sayisi", 4)))]:
        try:
            blok = foto_indir(url)
            if blok:
                fotolar.append(blok)
        except requests.RequestException as e:
            log(f"  foto indirilemedi: {url} ({e})")
    if not fotolar:
        return None

    client = anthropic.Anthropic(api_key=anahtar)
    model = ayar.get("claude_model") or "claude-opus-5-5"
    istek = dict(
        model=model,
        max_tokens=2000,
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": FOTO_SEMASI}},
        messages=[{"role": "user", "content": fotolar + [{"type": "text", "text": FOTO_SORUSU}]}],
    )
    try:
        if model.startswith(("claude-opus-5", "claude-fable-5", "claude-sonnet-5-5")):
            # model reddederse ayni istegi otomatik olarak uygun bir modele yonlendirir
            cevap = client.beta.messages.create(betas=["server-side-fallback-2026-07-01"],
                                                fallbacks="default", **istek)
        else:
            cevap = client.messages.create(**istek)
    except anthropic.AuthenticationError:
        _bir_kere_log("yetki", "API anahtari gecersiz, fotograf kontrolu yapilamiyor (ayar panelinden duzelt)")
        return None
    except anthropic.RateLimitError:
        log("  fotograf kontrolu: istek siniri doldu, bu ilan icin atlandi")
        return None
    except anthropic.APIStatusError as e:
        log(f"  fotograf kontrolu API hatasi {e.status_code}: {e.message}")
        return None
    except anthropic.APIConnectionError as e:
        log(f"  fotograf kontrolu: API'ye ulasilamadi ({e})")
        return None

    if cevap.stop_reason != "end_turn":
        log(f"  fotograf kontrolu tamamlanmadi ({cevap.stop_reason})")
        return None
    metin = next((b.text for b in cevap.content if b.type == "text"), "")
    try:
        sonuc = json.loads(metin)
    except json.JSONDecodeError:
        log("  fotograf kontrolu cevabi okunamadi")
        return None
    sonuc["foto_sayisi"] = len(fotolar)
    return sonuc


# ---------------------------------------------------------------- filtre

def degerlendir(ilan, ayar, db):
    """(gonder_mi, elenme_sebebi, artilar, uyarilar) dondurur."""
    metin = " ".join([ilan["baslik"], ilan.get("aciklama", ""), ilan.get("ozellikler", "")]).lower()

    if ilan["fiyat"] is None:
        return False, "fiyat yok", [], []
    if not (ayar["min_fiyat"] <= ilan["fiyat"] <= ayar["max_fiyat"]):
        return False, f"fiyat aralik disi ({ilan['fiyat']})", [], []

    yil = re.search(r"\b(19[5-9]\d|20[0-4]\d)\b", ilan["baslik"])
    yil = int(yil.group(1)) if yil else None
    if yil is None and ilan.get("yil_zorunlu"):
        return False, "baslikta yil yok (parca ya da motosiklet olabilir)", [], []
    if yil and yil < ayar["min_yil"]:
        return False, f"yil eski ({yil})", [], []
    if ilan.get("mil") and ilan["mil"] > ayar["max_mil"]:
        return False, f"mil fazla ({ilan['mil']:,})", [], []

    modeller = [m.lower() for m in ayar.get("aranan_modeller", [])]
    if modeller and not any(m in metin for m in modeller):
        return False, "aranan model degil", [], []

    kotu = kelime_var_mi(metin, ayar["elenecek_kelimeler"], olumsuzu_say=False)
    if kotu:
        return False, "elenen kelime: " + ", ".join(kotu), [], []

    artilar = kelime_var_mi(metin, ayar["artı_kelimeler"])
    uyarilar = []

    sari = kelime_var_mi(metin, ayar.get("sari_bayrak_kelimeler", []), olumsuzu_say=False)
    if sari:
        uyarilar.append("dikkat (pas olabilir, fotograflara bak): " + ", ".join(sari))

    curb = kelime_var_mi(metin, ayar["curbstoner_kelimeler"])
    if curb:
        uyarilar.append("curbstoner suphesi (kelime): " + ", ".join(curb))

    if ilan.get("cok_satisli"):
        uyarilar.append("satici eBay'de cok satis yapmis, bayi ya da curbstoner olabilir")

    kac = telefon_kac_ilanda(db, ilan.get("telefon"), ilan["id"])
    if kac >= 1:
        uyarilar.append(f"ayni telefon {kac} baska ilanda daha var - curbstoner olabilir")

    if not kelime_var_mi(metin, ["transmission", "trans", "engine", "motor", "shifts"]):
        uyarilar.append("motor/sanziman hakkinda bilgi yok - saticiya sor")

    return True, None, artilar, uyarilar


# ---------------------------------------------------------------- telegram

def telegram_gonder(ayar, mesaj):
    token = ayar.get("telegram_token", "")
    chat = str(ayar.get("telegram_chat_id", "")).strip()
    if not token or "BURAYA" in token or not chat:
        print("\n----- (Telegram ayarli degil, ekrana yaziyorum) -----\n" + mesaj + "\n")
        return
    try:
        r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                          data={"chat_id": chat, "text": mesaj, "disable_web_page_preview": False},
                          timeout=30)
        if not r.ok:
            log(f"Telegram hatasi: {r.status_code} {r.text[:200]}")
    except requests.RequestException as e:
        log(f"Telegram'a ulasilamadi: {e}")


def mesaj_hazirla(ilan, artilar, uyarilar):
    satirlar = [
        f"🚗 {ilan['baslik']}",
        f"💵 ${ilan['fiyat']:,}   📍 {ilan['konum'] or '-'}   ({ilan['kaynak']})",
    ]
    if ilan.get("mil"):
        satirlar.append(f"🛣️ {ilan['mil']:,} mil")
    if ilan.get("ozellikler"):
        satirlar.append(f"ℹ️ {ilan['ozellikler'][:300]}")
    if ilan.get("satici"):
        satirlar.append(f"👤 Satici: {ilan['satici']}")
    if artilar:
        satirlar.append("✅ " + ", ".join(artilar))
    for u in uyarilar:
        satirlar.append("⚠️ " + u)
    if ilan.get("aciklama"):
        satirlar.append("\n" + ilan["aciklama"][:500] + ("..." if len(ilan["aciklama"]) > 500 else ""))
    satirlar.append("\n" + ilan["link"])
    return "\n".join(satirlar)


# ---------------------------------------------------------------- ana dongu

def kaynaklar(ayar, db):
    """(ad, id oneki, arama fonksiyonu, detay fonksiyonu) listesi."""
    liste = []
    for bolge in ayar.get("craigslist_bolgeleri", []):
        liste.append((f"craigslist {bolge}", "cl-", lambda b=bolge: craigslist_ara(b, ayar), craigslist_detay))
    if ayar.get("offerup_aktif", True):
        liste.append(("offerup", "ou-", lambda: offerup_ara(ayar), offerup_detay))
    if ayar.get("ebay_aktif", True) and ayar.get("ebay_app_id") and ayar.get("ebay_cert_id"):
        import ebay
        liste.append(("ebay", "eb-", lambda: ebay.ebay_ara(ayar), None))
    if ayar.get("eposta_aktif") and ayar.get("eposta_adres"):
        import eposta
        # e-postadaki bilgi yeterli, ilan sayfasini acmiyoruz (Facebook giris istiyor)
        liste.append(("e-posta", "em-", lambda: eposta.eposta_ara(ayar, db, log), None))
    return liste


TUR_SAYACI = {"tur": 0, "yeni": 0, "gonderilen": 0, "hata": 0}


def durum_raporu(ayar, db):
    """Belirli araliklarla Telegram'a 'calisiyorum' ozeti atar, bot durursa sessizlikten anlarsin."""
    saat = ayar.get("durum_raporu_saat", 6)
    simdi = time.time()
    if not saat or simdi - TUR_SAYACI.get("son_rapor", simdi) < saat * 3600:
        TUR_SAYACI.setdefault("son_rapor", simdi)
        return
    toplam = db.execute("SELECT COUNT(*) FROM ilanlar").fetchone()[0]
    telegram_gonder(ayar, f"🟢 {'OfferUp (PC) botu' if PC_OFFERUP else 'Bot'} calisiyor. Son {saat} saatte {TUR_SAYACI['tur']} tur, "
                          f"{TUR_SAYACI['yeni']} yeni ilan, {TUR_SAYACI['gonderilen']} gonderildi, "
                          f"{TUR_SAYACI['hata']} hata. Veritabaninda {toplam} ilan var.")
    TUR_SAYACI.update(tur=0, yeni=0, gonderilen=0, hata=0, son_rapor=simdi)


def bir_tur(ayar, db, ilk_tur):
    yeni = gonderilen = 0
    for ad, onek, ara, detay in kaynaklar(ayar, db):
        try:
            ilanlar = ara()
        except Exception as e:   # bir kaynak hata verirse digerleri yine taransin
            log(f"{ad}: arama hatasi: {e}")
            continue
        log(f"{ad}: {len(ilanlar)} ilan bulundu")

        # bu kaynak ilk kez taraniyorsa mevcut ilanlari sessizce kaydet (yeni eklenen site telefonu bombalamasin)
        kaynak_ilk = ilk_tur or db.execute(
            "SELECT COUNT(*) FROM ilanlar WHERE id LIKE ?", (onek + "%",)).fetchone()[0] == 0
        kaynak_gonderilen = kaynak_atlanan = 0
        if kaynak_ilk and not ilk_tur and "--hepsi" not in sys.argv:
            log(f"{ad}: ilk kez taraniyor, mevcut ilanlar kaydediliyor, sonraki turdan itibaren yeniler gelecek")

        for ilan in ilanlar:
            if ilan_biliniyor_mu(db, ilan["id"]):
                son_gorulmeyi_guncelle(db, ilan["id"], ilan["fiyat"])
                continue
            yeni += 1

            # ilk calistirmada eski ilanlari sessizce kaydet, telefonu bombalamasin.
            # deneme modunda (--hepsi) en fazla DENEME_SINIRI mesaj gonder, gerisini sessizce kaydet.
            if (kaynak_ilk and "--hepsi" not in sys.argv) or \
                    ("--hepsi" in sys.argv and gonderilen >= DENEME_SINIRI):
                ilan_kaydet(db, ilan, False, "ilk tur - eski ilan")
                continue
            if kaynak_gonderilen >= TUR_GONDERIM_SINIRI:
                ilan_kaydet(db, ilan, False, "tur siniri asildi")
                kaynak_atlanan += 1
                continue

            # once ucuz kontrol (fiyat, yil, mil, baslik) - gecmezse ilan sayfasini hic acma
            on_gecti, on_sebep, _, _ = degerlendir(ilan, ayar, db)
            if not on_gecti:
                ilan_kaydet(db, ilan, False, on_sebep)
                log(f"  elendi: {ilan['baslik'][:50]} -> {on_sebep}")
                continue

            detay_okunamadi = False
            if detay and time.time() < DETAY_ENGEL.get(ad, 0):
                detay = None   # site engelledi, bir sure ilan sayfalarini acmiyoruz
                detay_okunamadi = True
                ilan.setdefault("aciklama", "")
            try:
                if detay:
                    detay(ilan)
                    time.sleep(2)   # siteyi yormamak icin
            except requests.RequestException as e:
                log(f"detay alinamadi: {ilan['link']} ({e})")
                ilan.setdefault("aciklama", "")
                detay_okunamadi = True
                kod = getattr(getattr(e, "response", None), "status_code", None)
                if kod in (403, 429):
                    DETAY_ENGEL[ad] = time.time() + DETAY_BEKLEME_DK * 60
                    log(f"{ad}: ilan sayfalari engellendi ({kod}), {DETAY_BEKLEME_DK} dakika sadece arama sonuclari kullanilacak")
                time.sleep(2)

            if ilan.get("kaldirilmis"):
                ilan_kaydet(db, ilan, False, "ilan kaldirilmis")
                log(f"  atlandi (ilan kaldirilmis): {ilan['baslik'][:50]}")
                continue

            gonder, sebep, artilar, uyarilar = degerlendir(ilan, ayar, db)
            if gonder and detay_okunamadi:
                uyarilar.append("ilan aciklamasi okunamadi, filtre sadece basliga bakti")
            if gonder:
                foto = foto_kontrol(ilan, ayar)
                if foto and foto.get("galeri_isareti"):
                    if foto.get("guven") == "yuksek" and ayar.get("foto_galeri_ele", True):
                        gonder, sebep = False, "fotografta galeri isareti: " + foto.get("aciklama", "")
                    else:
                        uyarilar.append(f"fotografta galeri isareti olabilir ({foto.get('guven')}): "
                                        + foto.get("aciklama", ""))
                elif foto:
                    artilar.append(f"fotograflarda galeri isareti yok ({foto['foto_sayisi']} foto)")
            ilan_kaydet(db, ilan, gonder, sebep)
            if gonder:
                telegram_gonder(ayar, mesaj_hazirla(ilan, artilar, uyarilar))
                gonderilen += 1
                kaynak_gonderilen += 1
            else:
                log(f"  elendi: {ilan['baslik'][:50]} -> {sebep}")
        if kaynak_atlanan:
            telegram_gonder(ayar, f"ℹ️ {ad}: bu turda cok fazla yeni ilan vardi, {TUR_GONDERIM_SINIRI} tanesini "
                                  f"gonderdim, {kaynak_atlanan} tanesini atladim (genelde filtre degisince olur).")
        db.commit()
        time.sleep(3)
    log(f"Tur bitti: {yeni} yeni ilan, {gonderilen} tanesi gonderildi")
    TUR_SAYACI["tur"] += 1
    TUR_SAYACI["son_tur"] = datetime.now()
    TUR_SAYACI["yeni"] += yeni
    TUR_SAYACI["gonderilen"] += gonderilen


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")   # Windows konsolunda emoji hatasi olmasin
    except Exception:
        pass
    ayar = ayarlari_oku()
    db = veritabani_ac()
    tek = "--tek" in sys.argv
    ilk_tur = db.execute("SELECT COUNT(*) FROM ilanlar").fetchone()[0] == 0 and "--hepsi" not in sys.argv

    if ilk_tur:
        log("Ilk calistirma: mevcut ilanlar kaydediliyor, sadece bundan sonra cikan YENI ilanlar gonderilecek.")
        log("(Mevcut ilanlari da filtreden gecirip gormek icin:  py bot.py --tek --hepsi)")

    if not tek and not PC_OFFERUP:   # komutlari sadece sunucudaki bot dinler, ikisi cakismasin
        import telegram_komut

        def durum():
            son = TUR_SAYACI.get("son_tur")
            return (f"🟢 Bot calisiyor. Son tur: {son:%H:%M}" if son else "🟢 Bot calisiyor, ilk tur suruyor.") + \
                   f"\nSon rapordan beri {TUR_SAYACI['tur']} tur, {TUR_SAYACI['gonderilen']} ilan gonderildi."
        telegram_komut.dinlemeye_basla(log, durum)

    telegram_gonder(ayar, "✅ OfferUp (ev bilgisayari) botu basladi." if PC_OFFERUP
                    else "✅ Araba botu basladi. Ayarlar icin /yardim yaz.")
    while True:
        try:
            ayar = ayarlari_oku()   # ayar panelinden yapilan degisiklikler her turda devreye girer
        except (OSError, json.JSONDecodeError) as e:
            log(f"config.json okunamadi, eski ayarlarla devam: {e}")
        try:
            bir_tur(ayar, db, ilk_tur)
        except Exception as e:  # dongu cokmesin
            log(f"Beklenmeyen hata: {e}")
            TUR_SAYACI["hata"] += 1
        durum_raporu(ayar, db)
        ilk_tur = False
        if tek:
            break
        dk = ayar.get("kontrol_araligi_dakika", 5)
        log(f"{dk} dakika bekleniyor... (durdurmak icin Ctrl+C)")
        time.sleep(dk * 60)


if __name__ == "__main__":
    main()
