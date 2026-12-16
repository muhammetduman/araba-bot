# -*- coding: utf-8 -*-
"""
Genel sayfa izleyici: Uncle Henry's, kamu ihale siteleri ve kredi birligi ilan sayfalari gibi
yerleri tarar. Sayfadaki, yazisinda model yili gecen linkleri ilan sayar.
Her site icin ozel kod gerekmez; robots.txt izin vermiyorsa o sayfaya hic bakmaz.

Tek basina calistirinca (kesif):  .venv/bin/python sayfa_izle.py
her sayfada ne buldugunu ekrana yazar.
"""
import hashlib
import re
import sys
import urllib.robotparser
from urllib.parse import parse_qs, urljoin, urlsplit

import requests
from bs4 import BeautifulSoup

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

# ayar dosyasinda "izlenen_sayfalar" yoksa bunlar kullanilir
VARSAYILAN_SAYFALAR = [
    {"ad": "Uncle Henry's", "grup": "unclehenrys", "url": "https://www.unclehenrys.com/category/cars"},
    {"ad": "GovDeals", "grup": "ihale", "url": "https://www.govdeals.com/en/search?kWord=car&state=ME"},
    {"ad": "Public Surplus", "grup": "ihale", "url": "https://www.publicsurplus.com/sms/browse/cataucs?catid=4"},
    {"ad": "Municibid", "grup": "ihale", "url": "https://municibid.com/Browse/C160881/Vehicles"},
    {"ad": "Coast CCU", "grup": "kredibirligi", "url": "https://coastccu.org/hot-deals/"},
    {"ad": "Acadia FCU", "grup": "kredibirligi", "url": "https://acadiafcu.org/services/acadia-classifieds"},
]

YIL = re.compile(r"\b(19[89]\d|20[0-4]\d)\b")

# ihale sitelerinde kar kuregi, jenerator, motosiklet gibi seyler de var; sadece binek arac/pikap al
MARKALAR = re.compile(r"\b(toyota|honda|ford|chevrolet|chevy|nissan|subaru|hyundai|kia|mazda|volkswagen|vw|"
                      r"jeep|dodge|ram|gmc|buick|chrysler|mitsubishi|lexus|acura|infiniti|volvo|bmw|audi|"
                      r"mercedes|cadillac|lincoln|mini|saturn|pontiac|mercury|scion|tesla|saab|suzuki|"
                      r"genesis|fiat|land rover|porsche|isuzu)\b", re.I)
ARAC_DEGIL = re.compile(r"\b(plow|mower|generator|trailer|tandem|dump|motorcycle|atv|utv|snowmobile|boat|"
                        r"bus|ambulance|fire truck|emergency vehicle|forklift|tractor|excavator|loader|"
                        r"sweeper|backhoe|skid steer|police interceptor|parts only|engine only|"
                        r"f-?[4-7]50|e-?350|e-?450|box truck|cutaway)\b", re.I)


def arac_mi(baslik):
    return bool(MARKALAR.search(baslik)) and not ARAC_DEGIL.search(baslik)


def _yonlendirmeyi_ac(link):
    """'speed-bump/?url=...' gibi dis link uyarisi sayfalarini asil adrese cevirir."""
    q = parse_qs(urlsplit(link).query)
    for anahtar in ("url", "u", "target", "redirect"):
        if q.get(anahtar, [""])[0].startswith("http"):
            return q[anahtar][0]
    return link
FIYAT = re.compile(r"\$\s?(\d{1,3}(?:,\d{3})+|\d{3,6})(?!\d)")
_robots = {}


def robots_izin(url):
    kok = "{0.scheme}://{0.netloc}".format(urlsplit(url))
    if kok not in _robots:
        rp = urllib.robotparser.RobotFileParser()
        try:
            r = requests.get(kok + "/robots.txt", headers={"User-Agent": UA}, timeout=20)
            rp.parse(r.text.splitlines() if r.ok else [])
        except requests.RequestException:
            rp.parse([])
        _robots[kok] = rp
    return _robots[kok].can_fetch("*", url)


def sayfa_ilanlari(ad, url):
    if not robots_izin(url):
        raise PermissionError(f"{ad}: robots.txt bu sayfaya izin vermiyor, atlaniyor")
    cevap = requests.get(url, headers={"User-Agent": UA}, timeout=30)
    cevap.raise_for_status()
    sayfa = BeautifulSoup(cevap.text, "html.parser")
    for gereksiz in sayfa(["script", "style", "nav", "header", "footer"]):
        gereksiz.decompose()

    ilanlar = {}
    for a in sayfa.find_all("a", href=True):
        yazi = re.sub(r"\s+", " ", a.get_text(" ", strip=True))
        if not YIL.search(yazi) or len(yazi) < 8 or len(yazi) > 160 or not arac_mi(yazi):
            continue
        link = _yonlendirmeyi_ac(urljoin(url, a["href"]).split("#")[0])
        if link.rstrip("/") == url.rstrip("/"):
            continue
        # fiyat: linkin icinde ya da yakinindaki kutuda
        kutu = a
        for _ in range(4):
            ust = kutu.parent
            if ust is None or len(ust.get_text(" ", strip=True)) > 500:
                break
            # baska bir ilanin linkini de iceriyorsa bu kutu ortak, daha yukari cikma
            if sum(1 for x in ust.find_all("a") if YIL.search(x.get_text(" ", strip=True))) > 1:
                break
            kutu = ust
        kutu_yazi = re.sub(r"\s+", " ", kutu.get_text(" ", strip=True))
        fiyat = FIYAT.search(kutu_yazi)
        img = kutu.find("img", src=True)
        kimlik = hashlib.sha1(link.encode()).hexdigest()[:16]
        ilanlar[kimlik] = {
            "id": "pg-" + kimlik,
            "kaynak": ad,
            "baslik": yazi[:120],
            "fiyat": int(fiyat.group(1).replace(",", "")) if fiyat else None,
            "fiyat_yok_olabilir": True,   # ihalelerde fiyat genelde yazmaz, fiyat filtresi atlanir
            "konum": "",
            "link": link,
            "aciklama": kutu_yazi[:1000],
            "ozellikler": "",
            "fotolar": [urljoin(url, img["src"])] if img and not img["src"].startswith("data:") else [],
        }

    # kredi birligi gibi linksiz sayfalar: yil gecen satirlari tek tek ilan say, link sayfanin kendisi
    if not ilanlar:
        for satir in sayfa.get_text("\n", strip=True).splitlines():
            satir = satir.strip()
            if YIL.search(satir) and 10 <= len(satir) <= 200 and arac_mi(satir):
                kimlik = hashlib.sha1((url + satir).encode()).hexdigest()[:16]
                fiyat = FIYAT.search(satir)
                ilanlar[kimlik] = {
                    "id": "pg-" + kimlik, "kaynak": ad, "baslik": satir[:120],
                    "fiyat": int(fiyat.group(1).replace(",", "")) if fiyat else None,
                    "fiyat_yok_olabilir": True, "konum": "", "link": url,
                    "aciklama": satir, "ozellikler": "", "fotolar": [],
                }
    return list(ilanlar.values())


def sayfalar(ayar):
    return ayar.get("izlenen_sayfalar") or VARSAYILAN_SAYFALAR


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    for s in VARSAYILAN_SAYFALAR:
        try:
            bulunan = sayfa_ilanlari(s["ad"], s["url"])
        except Exception as e:
            print(f"{s['ad']}: HATA {e}")
            continue
        print(f"{s['ad']}: {len(bulunan)} ilan"
              + ("  (sayfa ilanlari muhtemelen JavaScript ile yukluyor, bot goremiyor)" if not bulunan else ""))
        for i in bulunan[:4]:
            print(f"   - {i['baslik'][:70]} | {i['fiyat']} | {i['link'][:70]}")
