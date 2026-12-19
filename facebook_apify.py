# -*- coding: utf-8 -*-
"""
Facebook Marketplace kaynagi: Muhammet'in kendi Apify hesabinda calisan Facebook Marketplace
actor'inin sonuclarini okur. Bot Facebook'a hic baglanmaz, sadece Apify'daki hazir veriyi ya da
bot klasorundeki 'facebook_json' klasorune konan JSON dosyalarini okur.

config.json:
  facebook_aktif   true/false
  apify_token      Apify > Settings > API & Integrations > Personal API token (panelden girilir)
  apify_actor      actor id (varsayilan U5DUNxhH3qKt5PnCf). Bot her turda bu actor'in
                   son BASARILI calismasinin veri setini okur.
  facebook_arama_dakika  kac dakikada bir bot actor'i panel kriterleriyle kendisi baslatsin
                   (0 = baslatma, sadece Apify'daki son calismayi oku)
  facebook_ilan_sayisi   her aramada en fazla kac ilan (Apify ilan basina ~0,6 cent aliyor;
                   ucretsiz surum ayda 5 dolar: gunde 1 arama x 25 ilan ~ ayda 4,7 dolar)
  facebook_konum   Facebook'un sehir id'si ya da adi (arama merkezi)
  facebook_detay   ilan aciklamasini da cek (ilan basina ek ucret)
"""
from datetime import datetime, timezone
from urllib.parse import urlencode
import json
import re
from pathlib import Path

import requests

import konum

KLASOR = Path(__file__).resolve().parent
JSON_KLASORU = KLASOR / "facebook_json"
SEHIR_ONBELLEK = KLASOR / "sehir_konum.json"
APIFY = "https://api.apify.com/v2"
VARSAYILAN_ACTOR = "U5DUNxhH3qKt5PnCf"
PORTLAND = (43.6591, -70.2568)
VARSAYILAN_KONUM = "103121573060967"   # Muhammet'in Apify'daki kendi aramasindaki konum

# satici adinda bu kelimeler varsa galeri/bayi say
BAYI_ADI = re.compile(r"motors?\b|\bauto(motive|s|plex)?\b|\bcars\b|\bsales\b|\bdealer|\bllc\b|\binc\b|wholesale", re.I)
MIL_DESENI = re.compile(r"([\d.,]+)\s*(k)?\s*miles?", re.I)

_onbellek = {"run": None, "ogeler": []}


def arama_linki(ayar):
    """Paneldeki kriterlerden Facebook Marketplace arama linki (actor'a verilir)."""
    p = {
        "minPrice": ayar.get("min_fiyat", 1000),
        "maxPrice": ayar.get("max_fiyat", 3500),
        "minYear": ayar.get("min_yil", 2003),
        "maxMileage": ayar.get("max_mil", 200000),
        "sortBy": "creation_time_descend",   # once en yeni ilanlar
        "topLevelVehicleType": "car_truck",
        "exact": "false",
    }
    yaricap = int(ayar.get("merkez_yaricap_mil") or 200)
    p["radius"] = round(yaricap * 1.609)   # Facebook yaricapi km istiyor
    konum = str(ayar.get("facebook_konum") or VARSAYILAN_KONUM).strip()
    return f"https://www.facebook.com/marketplace/{konum}/vehicles?{urlencode(p)}"


def actor_girdisi(ayar):
    return {
        "startUrls": [{"url": arama_linki(ayar)}],
        "resultsLimit": max(1, int(ayar.get("facebook_ilan_sayisi") or 25)),
        "includeListingDetails": bool(ayar.get("facebook_detay", False)),
    }


def _gerekirse_baslat(ayar, actor, basliklar, log):
    """Son arama facebook_arama_dakika'dan eskiyse actor'i panel kriterleriyle baslatir.
    Sonucu beklemez: calisma bitince sonraki turlarda okunur."""
    aralik = int(ayar.get("facebook_arama_dakika", 1440) or 0)
    if aralik <= 0:
        return
    r = requests.get(f"{APIFY}/acts/{actor}/runs/last", headers=basliklar, timeout=30)
    if r.status_code == 200:
        son = r.json()["data"]
        if son.get("status") in ("READY", "RUNNING"):
            return   # zaten calisiyor
        try:
            baslama = datetime.fromisoformat(str(son.get("startedAt")).replace("Z", "+00:00"))
            gecen = (datetime.now(timezone.utc) - baslama).total_seconds()
        except ValueError:
            gecen = aralik * 60
        if gecen < aralik * 60:
            return
    elif r.status_code != 404:
        r.raise_for_status()
    girdi = actor_girdisi(ayar)
    b = requests.post(f"{APIFY}/acts/{actor}/runs", json=girdi, headers=basliklar, timeout=30)
    b.raise_for_status()
    log(f"facebook: Apify aramasi baslatildi ({girdi['resultsLimit']} ilan): {girdi['startUrls'][0]['url']}")


def _apify_ogeleri(ayar, log):
    token = str(ayar.get("apify_token") or "").strip()
    if not token:
        return []
    actor = str(ayar.get("apify_actor") or VARSAYILAN_ACTOR).strip().replace("/", "~")
    basliklar = {"Authorization": f"Bearer {token}"}
    try:
        _gerekirse_baslat(ayar, actor, basliklar, log)
    except requests.RequestException as e:
        log(f"facebook: Apify aramasi baslatilamadi ({e})")
    r = requests.get(f"{APIFY}/acts/{actor}/runs/last", params={"status": "SUCCEEDED"},
                     headers=basliklar, timeout=30)
    if r.status_code == 401:
        raise RuntimeError("Apify token gecersiz (panelde yeniden gir)")
    if r.status_code == 404:
        raise RuntimeError(f"Apify'da '{actor}' actor'inin basarili calismasi yok")
    r.raise_for_status()
    run = r.json()["data"]
    if run["id"] == _onbellek["run"]:
        return _onbellek["ogeler"]   # yeni calisma yok, ayni veri (bilinen ilanlarin son gorulmesi guncellenir)
    d = requests.get(f"{APIFY}/datasets/{run['defaultDatasetId']}/items",
                     params={"clean": "true", "format": "json"}, headers=basliklar, timeout=60)
    d.raise_for_status()
    ogeler = d.json()
    log(f"facebook: Apify calismasi {run['id']} ({run.get('finishedAt', '')[:16]}), {len(ogeler)} kayit")
    _onbellek.update(run=run["id"], ogeler=ogeler)
    return ogeler


def _json_ogeleri(log):
    ogeler = []
    if not JSON_KLASORU.is_dir():
        return ogeler
    for dosya in sorted(JSON_KLASORU.glob("*.json")):
        try:
            veri = json.loads(dosya.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as e:
            log(f"facebook: {dosya.name} okunamadi ({e})")
            continue
        if isinstance(veri, dict):
            veri = veri.get("items") or veri.get("data") or [veri]
        ogeler.extend(o for o in veri if isinstance(o, dict))
    return ogeler


def _sehir_konumu(sehir, eyalet, onbellek):
    """'New Bedford', 'MA' -> (enlem, boylam) ya da None. Sonuc dosyada saklanir, ayni sehir tekrar sorulmaz."""
    sehir = re.sub(r"^(mt|ft|st)\.?\s", lambda m: {"mt": "Mount ", "ft": "Fort ", "st": "Saint "}[m.group(1).lower()],
                   sehir.strip(), flags=re.I)
    anahtar = f"{sehir}, {eyalet}".lower()
    if anahtar in onbellek:
        return onbellek[anahtar]
    yer = None
    try:
        r = requests.get(f"https://api.zippopotam.us/us/{eyalet.lower()}/{sehir.lower()}", timeout=15)
        if r.status_code == 200:
            p = r.json()["places"]
            yer = [sum(float(x["latitude"]) for x in p) / len(p), sum(float(x["longitude"]) for x in p) / len(p)]
        elif r.status_code != 404:
            return None   # gecici hata: kaydetme, sonra tekrar dene
    except (requests.RequestException, ValueError, KeyError, ZeroDivisionError):
        return None
    onbellek[anahtar] = yer
    return yer


def _mil(alt_basliklar):
    for a in alt_basliklar:
        m = MIL_DESENI.search(a)
        if m:
            sayi = float(m.group(1).replace(",", ""))
            return int(sayi * 1000) if m.group(2) else int(sayi)
    return None


def ilana_cevir(o):
    """Apify kaydini botun ilan sozlugune cevirir. Satilmis/hatali kayitta None."""
    if not o.get("id") or o.get("error") or o.get("is_sold") or o.get("is_pending") or o.get("is_hidden"):
        return None
    try:
        fiyat = int(float((o.get("listing_price") or {}).get("amount")))
    except (TypeError, ValueError):
        fiyat = None
    alt = [s.get("subtitle", "") for s in o.get("custom_sub_titles_with_rendering_flags") or [] if isinstance(s, dict)]
    yer = (o.get("location") or {}).get("reverse_geocode") or {}
    satici = o.get("marketplace_listing_seller") or {}
    foto = (o.get("primary_listing_photo") or {}).get("photo_image_url")
    aciklama = o.get("description") or o.get("redacted_description") or ""
    if isinstance(aciklama, dict):
        aciklama = aciklama.get("text") or ""
    ilan = {
        "id": "fb-" + str(o["id"]),
        "aciklama": str(aciklama).strip(),
        "kaynak": "Facebook",
        "baslik": re.sub(r"\s*·\s*", " ", o.get("marketplace_listing_title") or o.get("custom_title") or "").strip(),
        "fiyat": fiyat,
        "konum": ", ".join(x for x in (yer.get("city"), yer.get("state")) if x),
        "link": o.get("listingUrl") or f"https://www.facebook.com/marketplace/item/{o['id']}",
        "mil": _mil(alt),
        "yil_zorunlu": True,
        "fotolar": [foto] if foto else [],
        "ozellikler": " | ".join(x for x in (p.strip() for a in alt for p in a.split("·"))
                                 if x and not MIL_DESENI.search(x)),
        "satici": satici.get("name") or "",
        "_sehir": (yer.get("city"), yer.get("state")),
    }
    # Kanada ilani: ulke ya da para birimi ABD degilse (bot.degerlendir eler)
    ulke = yer.get("country") or yer.get("country_code") or (o.get("location") or {}).get("country")
    para = str((o.get("listing_price") or {}).get("currency") or "").upper()
    ilan["konum_tam"] = ((yer.get("city_page") or {}).get("display_name") or "")   # "Sherbrooke, Quebec"
    if ulke:
        ilan["ulke"] = ulke
    elif para and para != "USD":
        ilan["ulke"] = f"para birimi {para}"
    if satici.get("id"):
        ilan["telefon"] = f"fb-satici-{satici['id']}"   # ayni satici cok ilan -> curbstoner kontrolu
    if any("dealership" in a.lower() for a in alt):
        ilan["dealer"] = "Facebook 'Dealership' etiketi"
    elif BAYI_ADI.search(ilan["satici"]):
        ilan["dealer"] = f"satici adi bayi gibi ({ilan['satici']})"
    return ilan


def facebook_ara(ayar, log):
    ogeler = _json_ogeleri(log) + _apify_ogeleri(ayar, log)
    merkez = (ayar.get("merkez_lat"), ayar.get("merkez_lon"))
    if merkez[0] is None:
        merkez = PORTLAND
    try:
        onbellek = json.loads(SEHIR_ONBELLEK.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        onbellek = {}
    ilanlar, goruldu = [], set()
    for o in ogeler:
        ilan = ilana_cevir(o)
        if not ilan or ilan["id"] in goruldu:
            continue
        goruldu.add(ilan["id"])
        sehir, eyalet = ilan.pop("_sehir")
        if sehir and eyalet:
            yer = _sehir_konumu(sehir, eyalet, onbellek)
            if yer:
                ilan["mesafe"] = round(konum.mesafe_mil(merkez[0], merkez[1], yer[0], yer[1]))
                ilan["konum"] += f" (~{ilan['mesafe']} mil)"
            else:
                ilan["konum"] += " (mesafe bilinmiyor)"
        ilanlar.append(ilan)
    try:
        SEHIR_ONBELLEK.write_text(json.dumps(onbellek, ensure_ascii=False, indent=0), encoding="utf-8")
    except OSError:
        pass
    return ilanlar
