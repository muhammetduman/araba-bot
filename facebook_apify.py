# -*- coding: utf-8 -*-
"""
Facebook Marketplace kaynagi: Muhammet'in kendi Apify hesabinda calisan Facebook Marketplace
actor'inin sonuclarini okur. Bot Facebook'a hic baglanmaz, sadece Apify'daki hazir veriyi ya da
bot klasorundeki 'facebook_json' klasorune konan JSON dosyalarini okur.

config.json:
  facebook_aktif   true/false
  apify_token      Apify > Settings > API & Integrations > Personal API token (panelden girilir)
  apify_actor      actor id (varsayilan U5DUNxhH3qKt5PnCf). Bot her turda bu actor'in
                   son BASARILI calismasinin veri setini okur. Actor'i Apify'da Schedule ile
                   duzenli calistirirsan ilanlar taze kalir.
"""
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

# satici adinda bu kelimeler varsa galeri/bayi say
BAYI_ADI = re.compile(r"motors?\b|\bauto(motive|s|plex)?\b|\bcars\b|\bsales\b|\bdealer|\bllc\b|\binc\b|wholesale", re.I)
MIL_DESENI = re.compile(r"([\d.,]+)\s*(k)?\s*miles?", re.I)

_onbellek = {"run": None, "ogeler": []}


def _apify_ogeleri(ayar, log):
    token = str(ayar.get("apify_token") or "").strip()
    if not token:
        return []
    actor = str(ayar.get("apify_actor") or VARSAYILAN_ACTOR).strip().replace("/", "~")
    basliklar = {"Authorization": f"Bearer {token}"}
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
    ilan = {
        "id": "fb-" + str(o["id"]),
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
