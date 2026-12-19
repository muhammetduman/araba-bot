# -*- coding: utf-8 -*-
"""
Merkez zip kodu + yaricap: hangi Craigslist bolgelerine bakilacagini ve
OfferUp / eBay aramalarinin merkezini buradan hesaplar.
"""
import math
import re

import requests

# Craigslist bolgeleri: (kisaltma, gorunen ad, enlem, boylam, bolgenin kabaca yaricapi mil)
BOLGELER = [
    ("maine", "Maine", 44.30, -69.60, 150),
    ("nh", "New Hampshire", 43.40, -71.60, 70),
    ("vermont", "Vermont", 44.10, -72.70, 80),
    ("boston", "Boston", 42.36, -71.06, 35),
    ("worcester", "Worcester", 42.26, -71.80, 30),
    ("westernmass", "Western Mass", 42.30, -72.60, 40),
    ("southcoast", "South Coast MA", 41.64, -70.93, 25),
    ("capecod", "Cape Cod", 41.70, -70.30, 35),
    ("providence", "Rhode Island", 41.70, -71.50, 30),
    ("hartford", "Hartford", 41.76, -72.67, 30),
    ("newhaven", "New Haven", 41.31, -72.92, 25),
    ("newlondon", "Eastern CT", 41.45, -72.10, 25),
    ("nwct", "Northwest CT", 41.80, -73.20, 25),
    ("albany", "Albany NY", 42.65, -73.76, 40),
    ("plattsburgh", "Plattsburgh NY", 44.70, -73.45, 40),
    ("hudsonvalley", "Hudson Valley NY", 41.70, -73.92, 35),
    ("newyork", "New York City", 40.71, -74.00, 25),
    ("longisland", "Long Island", 40.79, -73.13, 40),
]


def mesafe_mil(lat1, lon1, lat2, lon2):
    r = 3958.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def bolgeleri_sec(lat, lon, yaricap):
    """Yaricapin degdigi Craigslist bolgeleri (bolgenin kendi buyuklugu de hesaba katilir)."""
    return [k for k, _, blat, blon, byar in BOLGELER if mesafe_mil(lat, lon, blat, blon) <= yaricap + byar]


def zip_bul(zip_kodu):
    """ABD zip kodunun yerini bulur: (enlem, boylam, 'Portland, ME', 'portland-me') ya da hata."""
    zip_kodu = str(zip_kodu).strip()[:5]
    if not (len(zip_kodu) == 5 and zip_kodu.isdigit()):
        raise ValueError("Zip kodu 5 rakam olmali (ornek: 04101)")
    try:
        r = requests.get(f"https://api.zippopotam.us/us/{zip_kodu}", timeout=15)
    except requests.RequestException:
        raise ValueError("Zip kodunu kontrol edemedim (internet sorunu). Biraz sonra tekrar kaydet.")
    if r.status_code == 404:
        raise ValueError(f"{zip_kodu} diye bir zip kodu bulunamadi")
    r.raise_for_status()
    yer = r.json()["places"][0]
    sehir, eyalet = yer["place name"], yer["state abbreviation"]
    slug = "-".join("".join(c if c.isalnum() else " " for c in f"{sehir} {eyalet}".lower()).split())
    return float(yer["latitude"]), float(yer["longitude"]), f"{sehir}, {eyalet}", slug


def uygula(ayar):
    """Merkez ayarlarini kaynaklara yayar (her turda cagrilir, config.json'a yazmaz)."""
    if not ayar.get("merkez_zip") or ayar.get("merkez_lat") is None:
        return ayar
    yaricap = int(ayar.get("merkez_yaricap_mil", 200))
    if ayar.get("otomatik_bolge", True):
        ayar["craigslist_bolgeleri"] = bolgeleri_sec(ayar["merkez_lat"], ayar["merkez_lon"], yaricap)
    ayar["craigslist_posta"] = ayar["merkez_zip"]
    ayar["craigslist_mesafe"] = yaricap
    ayar.setdefault("offerup_sehir_yedek", ayar.get("offerup_sehir") or "portland-me")
    ayar["offerup_sehir"] = ayar.get("merkez_slug") or ayar.get("offerup_sehir")
    ayar["offerup_yaricap_mil"] = yaricap
    ayar["ebay_posta_kodu"] = ayar["merkez_zip"]
    ayar["ebay_yaricap_mil"] = yaricap
    return ayar


# ---------------------------------------------------------------- sadece ABD

# Kanada'daki Craigslist siteleri (200 mil yaricap Quebec / New Brunswick'e tasabiliyor)
KANADA_CRAIGSLIST = {
    "montreal", "sherbrooke", "quebec", "troisrivieres", "saguenay", "ottawa", "cornwall", "kingston",
    "belleville", "peterborough", "toronto", "hamilton", "niagara", "barrie", "newbrunswick", "halifax",
    "pei", "newfoundland", "sudbury", "thunderbay", "soo", "londonon", "windsor", "kitchener", "guelph",
    "brantford", "chatham", "sarnia", "owensound", "territories", "winnipeg", "regina", "saskatoon",
    "calgary", "edmonton", "vancouver", "victoria", "kelowna", "kamloops", "nanaimo", "abbotsford",
    "princegeorge", "cariboo", "comoxvalley", "cranbrook", "skeena", "sunshine", "whistler", "yellowknife",
    "whitehorse", "lethbridge", "medicinehat", "reddeer", "ftmcmurray", "peace", "kootenays", "moosejaw",
    "brandon", "princealbert",
}
# "Sherbrooke, QC", "Moncton, NB", "Saint John, New Brunswick" (eyalet virgulden sonra gelir)
KANADA_EYALET = re.compile(
    r",\s*(QC|NB|NS|PE|PEI|NL|ON|MB|SK|AB|BC|YT|NT|NU|quebec|qu[eé]bec|new brunswick|nouveau-brunswick|"
    r"nova scotia|ontario|prince edward island|newfoundland(?: and labrador)?|manitoba|saskatchewan|alberta|"
    r"british columbia)\.?\s*(?:,|$)", re.I)
# sinira yakin, ABD'de ayni adli yeri olmayan sehirler (Craigslist konumu genelde eyaletsiz yazilir)
KANADA_SEHIR = re.compile(
    r"\b(canada|montr[eé]al|sherbrooke|fredericton|moncton|edmundston|grand-sault|lac-m[eé]gantic|magog|"
    r"coaticook|drummondville|trois-rivi[eè]res|gatineau|charlottetown|miramichi|rivi[eè]re-du-loup|"
    r"thetford mines|victoriaville|saint-hyacinthe|saint-jean-sur-richelieu|cowansville|stanstead|"
    r"saint-georges|quebec city|qu[eé]bec city|ville de qu[eé]bec)\b", re.I)


def kanada_mi(ilan):
    """Ilan Kanada'daysa sebebini, ABD'deyse None dondurur. Butun kaynaklar icin ortak."""
    if ilan.get("ulke") and str(ilan["ulke"]).upper() not in ("US", "USA", "UNITED STATES"):
        return f"ulke {ilan['ulke']}"
    m = re.match(r"https?://([a-z0-9-]+)\.craigslist\.(org|ca)/", str(ilan.get("link") or "").lower())
    if m and (m.group(2) == "ca" or m.group(1) in KANADA_CRAIGSLIST):
        return f"Craigslist {m.group(1)}"
    konum_yazi = re.sub(r"\s*\((?:~?\d+ mil|mesafe bilinmiyor)\)\s*$", "", str(ilan.get("konum") or "")).strip()
    for yazi in (konum_yazi, str(ilan.get("konum_tam") or "")):   # konum_tam: Facebook'un tam yer adi
        if yazi and (KANADA_EYALET.search(yazi) or KANADA_SEHIR.search(yazi)):
            return yazi
    return None
