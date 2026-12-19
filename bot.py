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

import json
import re
import sqlite3
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import requests
from bs4 import BeautifulSoup

import ai_degerlendir
import konum
import kural_puan
import piyasa
import sorunlar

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
        # filtreler sunucudan gelir (Telegram komutlari burada da gecerli olsun)
        import ayar_paylas
        ayar = ayar_paylas.sunucudan_al(ayar, log)
    ayar = konum.uygula(ayar)   # merkez zip + yaricap -> bolgeler, OfferUp sehri, eBay
    if PC_OFFERUP:
        # ev bilgisayarinda sadece OfferUp'a bakar; gerisini sunucu yapiyor
        ayar.update(craigslist_bolgeleri=[], eposta_aktif=False, ebay_aktif=False)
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
    for sutun, tip in (("aciklama", "TEXT"), ("puan", "INTEGER"), ("mil", "INTEGER"), ("yil", "INTEGER"),
                       ("foto", "TEXT"), ("ozet", "TEXT"), ("degerlendirme", "TEXT"), ("yorum", "TEXT"),
                       ("piyasa", "INTEGER"), ("kar", "INTEGER"), ("teklif", "INTEGER"),
                       ("telegram", "TEXT")):   # telegram: panelden Telegram'a gonderildigi zaman
        if sutun not in sutunlar:   # eski veritabanina yeni sutun ekle
            db.execute(f"ALTER TABLE ilanlar ADD COLUMN {sutun} {tip}")
    db.execute("CREATE TABLE IF NOT EXISTS meta (anahtar TEXT PRIMARY KEY, deger TEXT)")
    db.commit()
    return db


def ilan_biliniyor_mu(db, ilan_id):
    return db.execute("SELECT 1 FROM ilanlar WHERE id=?", (ilan_id,)).fetchone() is not None


def son_gorulmeyi_guncelle(db, ilan_id, fiyat, foto=None):
    db.execute("UPDATE ilanlar SET son_gorulme=?, fiyat=COALESCE(?, fiyat), foto=COALESCE(foto, ?) WHERE id=?",
               (datetime.now().isoformat(timespec="seconds"), fiyat, foto, ilan_id))


def ilan_kaydet(db, ilan, gonderildi, sebep):
    simdi = datetime.now().isoformat(timespec="seconds")
    eski = db.execute("SELECT ilk_gorulme FROM ilanlar WHERE id=?", (ilan["id"],)).fetchone()
    puan, ozet, degerlendirme = None, None, None
    if ilan.get("ai"):
        puan, ozet, degerlendirme = ilan.get("ortak") or ilan["ai"].get("puan"), ilan["ai"].get("gerekce"), "yapay zeka + bot"
    elif ilan.get("kural"):
        p, arti, eksi = ilan["kural"]
        puan, degerlendirme = p, "kural"
        ozet = "; ".join(x for x in (", ".join(arti[:4]) and "+ " + ", ".join(arti[:4]),
                                     ", ".join(eksi[:4]) and "- " + ", ".join(eksi[:4])) if x)
    yil = re.search(r"\b(19[5-9]\d|20[0-4]\d)\b", ilan.get("baslik") or "")
    db.execute("""INSERT OR REPLACE INTO ilanlar
        (id, kaynak, baslik, fiyat, konum, link, telefon, ilk_gorulme, son_gorulme, gonderildi, elenme_sebebi,
         aciklama, puan, mil, yil, foto, ozet, degerlendirme, yorum, piyasa, kar, teklif)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (ilan["id"], ilan["kaynak"], ilan["baslik"], ilan["fiyat"], ilan["konum"],
         ilan["link"], ilan.get("telefon"), eski[0] if eski else simdi, simdi, int(gonderildi), sebep,
         ((ilan.get("aciklama") or "") + " || " + (ilan.get("ozellikler") or "")).strip(" |"),
         puan, ilan.get("mil"), int(yil.group(1)) if yil else None,
         (ilan.get("fotolar") or [None])[0], ozet, degerlendirme, ilan.get("yorum"),
         (ilan.get("piyasa") or {}).get("piyasa"), (ilan.get("piyasa") or {}).get("kar"),
         (ilan.get("piyasa") or {}).get("teklif")))
    db.commit()


def meta_oku(db, anahtar):
    r = db.execute("SELECT deger FROM meta WHERE anahtar=?", (anahtar,)).fetchone()
    return r[0] if r else None


def meta_yaz(db, anahtar, deger):
    db.execute("INSERT OR REPLACE INTO meta (anahtar, deger) VALUES (?,?)", (anahtar, str(deger)))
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
    if ayar.get("craigslist_posta"):   # sadece merkeze yaricap icindeki ilanlar
        params["postal"] = ayar["craigslist_posta"]
        params["search_distance"] = ayar.get("craigslist_mesafe", 200)
    yol = "cto" if ayar.get("sadece_sahibinden") else "cta"   # cto = sahibinden
    url = f"https://{bolge}.craigslist.org/search/{yol}"

    cevap = requests.get(url, params=params, headers=TARAYICI, timeout=30)
    log(f"{bolge}: HTTP {cevap.status_code}, sayfa {len(cevap.text)} karakter -> {cevap.url}")
    cevap.raise_for_status()
    sayfa = BeautifulSoup(cevap.text, "html.parser")

    # arama sayfasindaki yapilandirilmis veride her ilanin kucuk fotograflari var (panelde gostermek icin)
    ld_fotolar, ld_sira = {}, []
    ld = sayfa.find("script", id="ld_searchpage_results")
    if ld and ld.string:
        try:
            for oge in json.loads(ld.string).get("itemListElement", []):
                urun = oge.get("item") or {}
                resim = urun.get("image") or []
                resim = [resim] if isinstance(resim, str) else resim
                ld_sira.append((urun.get("name", "").strip(), resim))
                ld_fotolar.setdefault(urun.get("name", "").strip(), resim)
        except (ValueError, AttributeError):
            pass

    ilanlar = []
    for sira, li in enumerate(sayfa.select("li.cl-static-search-result")):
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
            "kaynak": "Craigslist" if ayar.get("craigslist_posta") else f"Craigslist ({bolge})",
            "baslik": (baslik_el.get_text(strip=True) if baslik_el else li.get("title", "")).strip(),
            "fiyat": fiyat_sayi(fiyat_el.get_text() if fiyat_el else ""),
            "konum": konum_el.get_text(strip=True) if konum_el else "",
            "link": link,
        })
        baslik = ilanlar[-1]["baslik"]
        if sira < len(ld_sira) and ld_sira[sira][0] == baslik:
            ilanlar[-1]["fotolar"] = list(ld_sira[sira][1])
        elif baslik in ld_fotolar:
            ilanlar[-1]["fotolar"] = list(ld_fotolar[baslik])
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
        # OfferUp sadece belirli mesafeleri kabul ediyor: istenene en yakin olani sec (220 -> 200, 1500 degil)
        "DISTANCE": min((5, 25, 30, 80, 100, 200, 1500),
                        key=lambda d: (abs(d - int(ayar.get("offerup_yaricap_mil", 200))), -d)),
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
    yedek = ayar.get("offerup_sehir_yedek")
    if cevap.status_code == 404 and yedek and yedek != sehir:
        # kucuk kasabalarin OfferUp sayfasi olmayabilir, eski sehirle dene
        log(f"offerup: '{sehir}' sayfasi yok, '{yedek}' ile deniyorum")
        cevap = requests.get(f"https://offerup.com/c/cars-and-trucks/in/{yedek}", params=params,
                             headers=TARAYICI, timeout=30)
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
            "fotolar": offerup_fotolari(l, ""),   # ilan sayfasi engellenirse arama sonucundaki foto kalir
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
    ilan["fotolar"] = offerup_fotolari(l, cevap.text) or ilan.get("fotolar", [])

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
    if not adresler and ilan_json:
        tum = adresleri_topla(ilan_json)
        if tum:
            adresler = [max(tum, key=_foto_boyutu)]
    if not adresler:
        adresler = re.findall(r'https://images\.offerup\.com/[^"\'\s\\]+?\.(?:jpe?g|webp|png)', html)
    return list(dict.fromkeys(adresler))


def _foto_boyutu(url):
    m = re.search(r"/(\d+)x(\d+)/", url)
    return int(m.group(1)) * int(m.group(2)) if m else 0


# ---------------------------------------------------------------- filtre

def model_gecer_mi(model, metin):
    """'cr-v' -> 'crv', 'CR V', 'cr-v'; 'rx 350' -> 'rx350'; 'fit' 'benefit' icinde sayilmaz."""
    harfler = re.sub(r"[^a-z0-9&]", "", model.lower())
    if not harfler:
        return False
    desen = r"[\s\-/.]?".join(re.escape(h) for h in harfler)
    return re.search(r"(?<![a-z0-9])" + desen + r"(?![a-z0-9])", metin) is not None


def degerlendir(ilan, ayar, db):
    """(gonder_mi, elenme_sebebi, artilar, uyarilar) dondurur."""
    metin = " ".join([ilan["baslik"], ilan.get("aciklama", ""), ilan.get("ozellikler", "")]).lower()

    kanada = konum.kanada_mi(ilan)
    if kanada:
        return False, f"Kanada ilani, sadece ABD ({kanada})", [], []
    if ilan["fiyat"] is None and not ilan.get("fiyat_yok_olabilir"):
        return False, "fiyat yok", [], []
    if ilan["fiyat"] is not None and not (ayar["min_fiyat"] <= ilan["fiyat"] <= ayar["max_fiyat"]):
        return False, f"fiyat aralik disi ({ilan['fiyat']})", [], []

    yil = re.search(r"\b(19[5-9]\d|20[0-4]\d)\b", ilan["baslik"])
    yil = int(yil.group(1)) if yil else None
    if yil is None and ilan.get("yil_zorunlu"):
        return False, "baslikta yil yok (parca ya da motosiklet olabilir)", [], []
    if yil and yil < ayar["min_yil"]:
        return False, f"yil eski ({yil})", [], []
    if ilan.get("mil") and ilan["mil"] > ayar["max_mil"]:
        return False, f"mil fazla ({ilan['mil']:,})", [], []
    if ilan.get("dealer") and ayar.get("sadece_sahibinden", True):
        return False, "galeri/bayi: " + ilan["dealer"], [], []
    yaricap = int(ayar.get("merkez_yaricap_mil") or 200)
    if ilan.get("mesafe") is not None and ilan["mesafe"] > yaricap:
        return False, f"uzak ({ilan['mesafe']} mil > {yaricap})", [], []

    modeller = [m.lower() for m in ayar.get("aranan_modeller", [])]
    if modeller and not any(model_gecer_mi(m, metin) for m in modeller):
        return False, "aranan model degil", [], []

    # bayiler fiyati genelde 95/98/99 ile bitirir (4995, 2998, 3999). Sahibinden satan cogu kisi yuvarlak yazar.
    if ayar.get("dealer_fiyat_ele", True) and ilan["fiyat"] and ilan["fiyat"] >= 1000 \
            and ilan["fiyat"] % 100 in (95, 98, 99):
        return False, f"bayi tipi fiyat ({ilan['fiyat']})", [], []

    # panelde tikledigin (kabul ettigin) sorunlar: ilan elenmez, tamir maliyeti kar hesabina girer
    ilan["sorunlar"] = sorunlar.metinde_bul(metin, ayar)
    _, kabul_etmedigin = sorunlar.ayir(ilan["sorunlar"], ayar)
    if kabul_etmedigin:
        return False, "kabul etmedigin sorun: " + ", ".join(kabul_etmedigin), [], []
    metin = sorunlar.kabul_edilenleri_sil(metin, ayar)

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

def ilan_telegrama_gitsin_mi(ayar):
    """Uygun ilanlar kendiliginden Telegram'a gitsin mi? Varsayilan: hayir, sadece panelden 'Telegram'a gonder'."""
    return bool(ayar.get("telegram_ilan_gonder", False))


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
        f"💵 {'$' + format(ilan['fiyat'], ',') if ilan['fiyat'] is not None else 'fiyat yazmiyor (ihale olabilir)'}   📍 {ilan['konum'] or '-'}   ({ilan['kaynak']})",
    ]
    satirlar.extend(yorum_satirlari(ilan, artilar, uyarilar))
    if ilan.get("aciklama"):
        satirlar.append("\n" + ilan["aciklama"][:500] + ("..." if len(ilan["aciklama"]) > 500 else ""))
    satirlar.append("\n" + ilan["link"])
    return "\n".join(satirlar)


def yorum_satirlari(ilan, artilar, uyarilar):
    """Telegram mesajindaki degerlendirme kismi (panelde de ilanin altinda gosterilir)."""
    satirlar = []
    if ilan.get("mil"):
        satirlar.append(f"🛣️ {ilan['mil']:,} mil")
    if ilan.get("ozellikler"):
        satirlar.append(f"ℹ️ {ilan['ozellikler'][:300]}")
    if ilan.get("satici"):
        satirlar.append(f"👤 Satici: {ilan['satici']}")
    if ilan.get("ai") and ilan.get("ortak") is not None:
        k = ilan.get("kural")
        satirlar.append(f"⭐ Ortak puan {ilan['ortak']}/10  (yapay zeka {ilan['ai']['puan']}"
                        + (f", bot {k[0]}" if k and not ilan.get("aciklama_erisilemez") else "") + ")"
                        + ("  ⚖️ puanlar cok farkli, ilana kendin bak" if ilan.get("fark_buyuk") else ""))
    if ilan.get("piyasa"):
        satirlar.extend(ilan["piyasa"]["satirlar"])
    if ilan.get("kar_notu"):
        satirlar.append(ilan["kar_notu"])
    if ilan.get("ai"):
        satirlar.extend(ai_degerlendir.mesaj_ekleri(ilan["ai"]))
        if ilan.get("kural") and not ilan.get("aciklama_erisilemez"):
            _, arti, eksi = ilan["kural"]
            if arti:
                satirlar.append("📊 Bot 👍 " + ", ".join(arti))
            if eksi:
                satirlar.append("📊 Bot 👎 " + ", ".join(eksi))
    elif ilan.get("kural"):
        puan, arti, eksi = ilan["kural"]
        satirlar.append(f"📊 Puan {puan}/10"
                        + ("" if (ilan.get("aciklama") or "").strip() else " (aciklama yok, sadece basliga gore)"))
        if arti:
            satirlar.append("👍 " + ", ".join(arti))
        if eksi:
            satirlar.append("👎 " + ", ".join(eksi))
    if artilar:
        satirlar.append("✅ " + ", ".join(artilar))
    for u in uyarilar:
        satirlar.append("⚠️ " + u)
    return satirlar


# ---------------------------------------------------------------- ana dongu

def kaynaklar(ayar, db):
    """(ad, id oneki, arama fonksiyonu, detay fonksiyonu) listesi."""
    liste = []
    bolgeler = ayar.get("craigslist_bolgeleri", []) if ayar.get("craigslist_aktif", True) else []
    if bolgeler and ayar.get("craigslist_posta"):
        # zip + yaricap verilince Craigslist butun bolgeleri tek aramada tariyor, her bolgeyi ayri cekmeye gerek yok
        bolgeler = [bolgeler[0]]
    for bolge in bolgeler:
        liste.append((f"craigslist {bolge}", "cl-", lambda b=bolge: craigslist_ara(b, ayar), craigslist_detay))
    # OfferUp sunucuyu engelliyor; varsayilan olarak sadece ev bilgisayarinda taranir
    if ayar.get("offerup_aktif", True) and (PC_OFFERUP or not ayar.get("offerup_sadece_pc", True)):
        liste.append(("offerup", "ou-", lambda: offerup_ara(ayar), offerup_detay))
    if ayar.get("ebay_aktif", True) and ayar.get("ebay_app_id") and ayar.get("ebay_cert_id"):
        import ebay
        liste.append(("ebay", "eb-", lambda: ebay.ebay_ara(ayar), None))
    if not PC_OFFERUP:
        import sayfa_izle
        for sy in sayfa_izle.sayfalar(ayar):
            if ayar.get(sy.get("grup", "sayfa") + "_aktif", True):
                liste.append((sy["ad"].lower(), "pg-",
                              lambda sy=sy: sayfa_izle.sayfa_ilanlari(sy["ad"], sy["url"]), None))
    if ayar.get("facebook_aktif", True) and not PC_OFFERUP:
        import facebook_apify
        if str(ayar.get("apify_token") or "").strip() or facebook_apify.JSON_KLASORU.is_dir():
            # Apify'daki hazir veri okunur, Facebook'a baglanilmaz; aciklama yok, baslik + alt bilgiyle degerlendirilir
            liste.append(("facebook", "fb-", lambda: facebook_apify.facebook_ara(ayar, log), None))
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
                          f"{TUR_SAYACI['yeni']} yeni ilan, {TUR_SAYACI['gonderilen']} uygun (panelde), "
                          f"{TUR_SAYACI['hata']} hata. Veritabaninda {toplam} ilan var.")
    TUR_SAYACI.update(tur=0, yeni=0, gonderilen=0, hata=0, son_rapor=simdi)


def kanada_ilanlarini_ele(db):
    """Daha once uygun sayilmis Kanada ilanlarini panelde 'Elenenler'e tasir (her turda, ucuz)."""
    degisen = 0
    for id_, konum_yazi, link in db.execute(
            "SELECT id, konum, link FROM ilanlar WHERE gonderildi=1").fetchall():
        kanada = konum.kanada_mi({"konum": konum_yazi, "link": link})
        if kanada:
            db.execute("UPDATE ilanlar SET gonderildi=0, elenme_sebebi=? WHERE id=?",
                       (f"Kanada ilani, sadece ABD ({kanada})", id_))
            degisen += 1
    if degisen:
        db.commit()
        log(f"{degisen} Kanada ilani uygunlardan cikarildi")


def kar_kuralini_uygula(ayar, db):
    """Kar dusukse puan da dusuk olsun: daha once kari hesaplanmis ilanlara Gemini'ye sormadan uygular.
    Hedef kar degisince tekrar calisir."""
    hedef = int(ayar.get("hedef_net_kar", 1000) or 0)
    if meta_oku(db, "kar_kurali_hedef") == str(hedef):
        return
    min_puan = int(ayar.get("ai_min_puan", 6))
    degisen = 0
    for id_, puan, kar, yorum, gonderildi in db.execute(
            "SELECT id, puan, kar, yorum, gonderildi FROM ilanlar WHERE kar IS NOT NULL AND puan IS NOT NULL "
            "AND (degerlendirme LIKE '%yapay zeka%')").fetchall():
        sinir = piyasa.kar_siniri(kar, hedef)
        if sinir is None or puan <= sinir:
            continue
        notu = f"💸 Kar {'-' if kar < 0 else ''}${abs(kar):,}, hedef ${hedef:,} altinda: puan {puan} -> {sinir}"
        yorum = "\n".join(x for x in (yorum or "").splitlines() if not x.startswith("💸"))
        satirlar = [re.sub(r"Ortak puan \d+/10", f"Ortak puan {sinir}/10", x) for x in yorum.splitlines()]
        yer = next((i + 1 for i, x in enumerate(satirlar) if x.startswith("🧮")), 0)
        satirlar.insert(yer, notu)
        if gonderildi and sinir < min_puan:
            db.execute("UPDATE ilanlar SET puan=?, yorum=?, gonderildi=0, elenme_sebebi=? WHERE id=?",
                       (sinir, "\n".join(satirlar), f"kar dusuk ({sinir}/10): " + notu.lstrip("💸 "), id_))
        else:
            db.execute("UPDATE ilanlar SET puan=?, yorum=? WHERE id=?", (sinir, "\n".join(satirlar), id_))
        degisen += 1
    meta_yaz(db, "kar_kurali_hedef", str(hedef))
    db.commit()
    if degisen:
        log(f"kar kurali: {degisen} ilanin puani kar dusuk oldugu icin indirildi")


def ai_eksiklerini_tamamla(ayar, db, en_fazla=6):
    """Yapay zeka puani olmayan (kota dolmustu, ya da yapay zeka kapaliyken bulunan) ilanlari
    her turda birkac tane Gemini'ye sorar; ortak puani ve yorumu panelde gunceller. Telegram'a yazmaz."""
    if not ai_degerlendir.aktif_mi(ayar):
        return
    satirlar = db.execute(
        "SELECT id, kaynak, baslik, fiyat, konum, link, mil, foto, aciklama, yorum, gonderildi, elenme_sebebi FROM ilanlar "
        "WHERE (gonderildi=1 OR elenme_sebebi LIKE 'puan dusuk%' OR elenme_sebebi LIKE 'ortak puan dusuk%' "
        "OR elenme_sebebi LIKE 'yapay zeka eledi%' OR elenme_sebebi LIKE 'kar dusuk%') "
        "AND (COALESCE(degerlendirme,'') NOT LIKE '%yapay zeka%' OR (piyasa IS NULL AND kar IS NULL)) "
        "AND COALESCE(degerlendirme,'') NOT LIKE 'elle%' "
        "AND son_gorulme >= ? ORDER BY gonderildi DESC, son_gorulme DESC LIMIT ?",
        ((datetime.now() - timedelta(days=14)).isoformat(timespec="seconds"), en_fazla)).fetchall()
    for (id_, kaynak, baslik, fiyat, konum_yazi, link, mil, foto, aciklama, yorum, gonderildi, sebep_eski) in satirlar:
        aciklama = (aciklama or "").split(" || ")[0].strip()
        uyarilar = [x.lstrip("⚠️ ").strip() for x in (yorum or "").splitlines() if x.startswith("⚠️")]
        ilan = {"id": id_, "kaynak": kaynak, "baslik": baslik, "fiyat": fiyat, "konum": konum_yazi, "link": link,
                "mil": mil, "aciklama": aciklama, "fotolar": [foto] if foto else [],
                "aciklama_erisilemez": not aciklama and id_.startswith(("ou-", "fb-"))}
        kp, arti, eksi = kural_puan.puanla(ilan, uyarilar, ayar)
        ilan["kural"] = (kp, arti, eksi)
        ai = ai_degerlendir.degerlendir(ilan, ayar, uyarilar, log)
        if not ai:
            return   # kota dolu ya da hata: sonraki turda devam
        ilan["ai"] = ai
        ilan["ortak"], ilan["fark_buyuk"] = kural_puan.birlestir(ai["puan"], kp, ilan["aciklama_erisilemez"])
        pz = piyasa.hesapla(ilan, ai, db, ayar)
        piyasa.karla_sinirla(ilan, ayar)
        uygun = not (ai["karar"] != "gonder" and ai["puan"] <= 3) and ilan["ortak"] >= int(ayar.get("ai_min_puan", 6))
        if uygun:
            sebep = None
        elif ilan.get("kar_notu"):
            sebep = f"kar dusuk ({ilan['ortak']}/10): " + ilan["kar_notu"].lstrip("💸 ")
        else:
            sebep = f"ortak puan dusuk ({ilan['ortak']}/10, yapay zeka {ai['puan']}, bot {kp}): {ai['gerekce']}"
        ilan["yorum"] = "\n".join(yorum_satirlari(ilan, [], uyarilar))
        db.execute("UPDATE ilanlar SET puan=?, ozet=?, yorum=?, degerlendirme='yapay zeka + bot', gonderildi=?, "
                   "elenme_sebebi=?, piyasa=?, kar=?, teklif=? WHERE id=?",
                   (ilan["ortak"], ai.get("gerekce"), ilan["yorum"], int(uygun), sebep, pz["piyasa"] or 0, pz["kar"],
                    pz.get("teklif"), id_))
        db.commit()
        log(f"  yapay zeka sonradan puanladi: {baslik[:45]} -> ortak {ilan['ortak']}/10")


def yeniden_tarama_istendi_mi(ayar, db):
    """Panelden ya da /yeniden ile 'bastan tara' istendiyse True (her istek bir kez calisir)."""
    istek = str(ayar.get("yeniden_tara_iste") or "")
    son = meta_oku(db, "yeniden_tara_yapilan")
    if son is None:   # bu veritabani ilk kez goruyor: eski istegi calistirma, sadece kaydet
        meta_yaz(db, "yeniden_tara_yapilan", istek)
        return False
    return bool(istek) and istek != son


def bir_tur(ayar, db, ilk_tur):
    yeni = gonderilen = 0
    yeniden = yeniden_tarama_istendi_mi(ayar, db)
    uygunlar = []
    bakilan = 0
    if yeniden:
        log("BASTAN TARAMA: bulunan butun ilanlar yeni kurallara gore yeniden degerlendirilecek (Telegram'a tek tek gonderilmez)")
        telegram_gonder(ayar, ("🔄 OfferUp (ev bilgisayari): " if PC_OFFERUP else "🔄 ") +
                        "Bastan tarama basladi. Bulunan butun ilanlar yeni kurallara gore yeniden degerlendiriliyor. "
                        "Bitince kisa ozet gonderecegim, ilanlar panelde 'Ilanlar' sekmesinde olacak.")
    for ad, onek, ara, detay in kaynaklar(ayar, db):
        try:
            ilanlar = ara()
        except Exception as e:   # bir kaynak hata verirse digerleri yine taransin
            log(f"{ad}: arama hatasi: {e}")
            continue
        log(f"{ad}: {len(ilanlar)} ilan bulundu")

        # bu kaynak ilk kez taraniyorsa mevcut ilanlari sessizce kaydet (yeni eklenen site telefonu bombalamasin)
        # Facebook verisini Muhammet kendisi Apify'da cekiyor: ilk seferde de degerlendirilsin (tur siniri yine gecerli)
        kaynak_ilk = ilk_tur or onek != "fb-" and db.execute(
            "SELECT COUNT(*) FROM ilanlar WHERE id LIKE ?", (onek + "%",)).fetchone()[0] == 0
        kaynak_gonderilen = kaynak_atlanan = 0
        if kaynak_ilk and not ilk_tur and "--hepsi" not in sys.argv:
            log(f"{ad}: ilk kez taraniyor, mevcut ilanlar kaydediliyor, sonraki turdan itibaren yeniler gelecek")

        for ilan in ilanlar:
            if ilan_biliniyor_mu(db, ilan["id"]) and not yeniden:
                son_gorulmeyi_guncelle(db, ilan["id"], ilan["fiyat"], (ilan.get("fotolar") or [None])[0])
                continue
            if yeniden:
                bakilan += 1
            else:
                yeni += 1

            # ilk calistirmada eski ilanlari sessizce kaydet, telefonu bombalamasin.
            # deneme modunda (--hepsi) en fazla DENEME_SINIRI mesaj gonder, gerisini sessizce kaydet.
            if (kaynak_ilk and "--hepsi" not in sys.argv and not yeniden) or \
                    ("--hepsi" in sys.argv and gonderilen >= DENEME_SINIRI):
                ilan_kaydet(db, ilan, False, "ilk tur - eski ilan")
                continue
            if kaynak_gonderilen >= TUR_GONDERIM_SINIRI and not yeniden:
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

            if not (ilan.get("aciklama") or "").strip() and (detay_okunamadi or not detay):
                ilan["aciklama_erisilemez"] = True   # aciklama yok ama satici yuzunden degil (site okutmuyor)
            gonder, sebep, artilar, uyarilar = degerlendir(ilan, ayar, db)
            if gonder and detay_okunamadi:
                uyarilar.append("ilan aciklamasi okunamadi, filtre sadece basliga bakti")
            if gonder:
                # hem botun kural puani hem (aciksa) yapay zeka puani hesaplanir, ikisinden ortak puan cikar
                puan, arti, eksi = kural_puan.puanla(ilan, uyarilar, ayar)
                ilan["kural"] = (puan, arti, eksi)
                ai = ai_degerlendir.degerlendir(ilan, ayar, uyarilar, log)
                aciklama_var = bool((ilan.get("aciklama") or "").strip())
                piyasa.hesapla(ilan, ai, db, ayar)   # piyasa fiyati + kar (Gemini + botun benzer ilanlari)
                if ai:
                    ilan["ai"] = ai
                    ortak, fark = kural_puan.birlestir(ai["puan"], puan, ilan.get("aciklama_erisilemez"))
                    ilan["ortak"], ilan["fark_buyuk"] = ortak, fark
                    ortak = piyasa.karla_sinirla(ilan, ayar)   # kar yoksa puan da yok
                    min_puan = int(ayar.get("ai_min_puan", 6))
                    if ai["karar"] != "gonder" and ai["puan"] <= 3:
                        gonder, sebep = False, f"yapay zeka eledi ({ai['puan']}/10): {ai['gerekce']}"
                    elif ilan.get("kar_notu") and ortak < min_puan:
                        gonder, sebep = False, f"kar dusuk ({ortak}/10): " + ilan["kar_notu"].lstrip("💸 ")
                    elif ortak < min_puan:
                        gonder, sebep = False, (f"ortak puan dusuk ({ortak}/10, yapay zeka {ai['puan']}, "
                                                f"bot {puan}): {ai['gerekce']}")
                    elif ai.get("galeri_isareti_fotoda"):
                        uyarilar.append("fotografta galeri/bayi isareti olabilir")
                elif aciklama_var and puan < int(ayar.get("kural_min_puan", 5)):
                    gonder, sebep = False, f"puan dusuk ({puan}/10): " + ", ".join(eksi)
            ilan["yorum"] = "\n".join(yorum_satirlari(ilan, artilar, uyarilar))
            ilan_kaydet(db, ilan, gonder, sebep)
            if gonder and yeniden:
                uygunlar.append(ilan)   # bastan taramada tek tek gonderme, sonda ozet
            elif gonder and ilan_telegrama_gitsin_mi(ayar):
                telegram_gonder(ayar, mesaj_hazirla(ilan, artilar, uyarilar))
                gonderilen += 1
                kaynak_gonderilen += 1
            elif gonder:
                log(f"  uygun (panelde): {ilan['baslik'][:50]}")
                gonderilen += 1
                kaynak_gonderilen += 1
            else:
                log(f"  elendi: {ilan['baslik'][:50]} -> {sebep}")
        if kaynak_atlanan and ilan_telegrama_gitsin_mi(ayar):
            telegram_gonder(ayar, f"ℹ️ {ad}: bu turda cok fazla yeni ilan vardi, {TUR_GONDERIM_SINIRI} tanesini "
                                  f"gonderdim, {kaynak_atlanan} tanesini atladim (genelde filtre degisince olur).")
        db.commit()
        time.sleep(3)
    if yeniden:
        meta_yaz(db, "yeniden_tara_yapilan", ayar.get("yeniden_tara_iste"))
        def _puan(i):
            return i.get("ortak") or (i.get("ai") or {}).get("puan") or (i.get("kural") or (0,))[0] or 0
        uygunlar.sort(key=lambda i: (-_puan(i), i.get("fiyat") or 0))
        satirlar = [f"✅ {'OfferUp (ev bilgisayari) ' if PC_OFFERUP else ''}bastan tarama bitti: "
                    f"{bakilan} ilana bakildi, {len(uygunlar)} tanesi yeni kurallara uyuyor."]
        if uygunlar and ilan_telegrama_gitsin_mi(ayar):
            satirlar.append("\nEn iyileri:")
            for i in uygunlar[:8]:
                satirlar.append(f"• {_puan(i)}/10 · {i['baslik'][:45]} · "
                                f"{'$' + format(i['fiyat'], ',') if i.get('fiyat') else 'fiyat yok'}"
                                + (f" · kar ~${(i.get('piyasa') or {})['kar']:,}" if (i.get('piyasa') or {}).get('kar') is not None else "")
                                + f"\n  {i['link']}")
        satirlar.append("\nHepsini siralayip gormek icin panelde 'Ilanlar' sekmesine bak (/panel).")
        telegram_gonder(ayar, "\n".join(satirlar))
    log(f"Tur bitti: {yeni} yeni ilan, {gonderilen} tanesi uygun" + (f", bastan taramada {bakilan} ilan" if yeniden else ""))
    TUR_SAYACI["tur"] += 1
    TUR_SAYACI["son_tur"] = datetime.now()
    TUR_SAYACI["yeni"] += yeni
    TUR_SAYACI["gonderilen"] += gonderilen


def bekle(ayar, saniye):
    """Bir sonraki tura kadar bekler; Telegram'dan /tara gelirse hemen doner."""
    import telegram_komut
    if not PC_OFFERUP:
        if telegram_komut.TARA.wait(saniye):
            telegram_komut.TARA.clear()
            log("/tara istegi geldi, hemen taraniyor")
        return
    # bilgisayarda: sunucudaki /tara sayacini 30 saniyede bir kontrol et
    import ayar_paylas
    son = ayar.get("_tara")
    bitis = time.time() + saniye
    while time.time() < bitis:
        time.sleep(min(30, max(1, bitis - time.time())))
        gelen = ayar_paylas.sunucudan_al(dict(ayar), log)
        yeni = gelen.get("_tara")
        if son is not None and yeni is not None and yeni != son:
            log("sunucudan /tara istegi geldi, hemen taraniyor")
            return
        if gelen.get("yeniden_tara_iste") and gelen.get("yeniden_tara_iste") != ayar.get("yeniden_tara_iste"):
            log("sunucudan bastan tarama istegi geldi")
            return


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
                   f"\nSon rapordan beri {TUR_SAYACI['tur']} tur, {TUR_SAYACI['gonderilen']} uygun ilan (panelde)."
        telegram_komut.dinlemeye_basla(log, durum)
        if ayar.get("ayar_paylas", True):
            import ayar_paylas
            ayar_paylas.sunucuyu_baslat(ayarlari_oku, log, VERITABANI)
        import panel
        panel.sunucuda_baslat(log)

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
        try:
            kanada_ilanlarini_ele(db)
            kar_kuralini_uygula(ayar, db)
            ai_eksiklerini_tamamla(ayar, db)
        except Exception as e:
            log(f"yapay zeka tamamlama hatasi: {e}")
        if PC_OFFERUP:
            import ayar_paylas
            ayar_paylas.ilanlari_sunucuya_gonder(ayar, db, log)
        ilk_tur = False
        if tek:
            break
        dk = ayar.get("kontrol_araligi_dakika", 5)
        log(f"{dk} dakika bekleniyor... (durdurmak icin Ctrl+C)")
        bekle(ayar, dk * 60)


if __name__ == "__main__":
    main()
