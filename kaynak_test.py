# -*- coding: utf-8 -*-
"""Yeni ilan kaynaklarinin sunucudan acilip acilmadigini ve robots.txt kurallarini kontrol eder."""
import urllib.robotparser

import requests

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
SITELER = {
    "Uncle Henry's": ["https://www.unclehenrys.com/", "https://www.unclehenrys.com/category/cars"],
    "GovDeals": ["https://www.govdeals.com/", "https://www.govdeals.com/en/search?kWord=car&state=ME"],
    "Public Surplus": ["https://www.publicsurplus.com/", "https://www.publicsurplus.com/sms/browse/cataucs?catid=4"],
    "Municibid": ["https://municibid.com/", "https://municibid.com/Browse/C160881/Vehicles"],
    "GovPlanet": ["https://www.govplanet.com/", "https://www.govplanet.com/for-sale/Automobiles"],
    "Coast CCU": ["https://coastccu.org/", "https://coastccu.org/hot-deals/"],
    "Acadia FCU": ["https://acadiafcu.org/", "https://acadiafcu.org/services/acadia-classifieds"],
}
for ad, adresler in SITELER.items():
    rp = urllib.robotparser.RobotFileParser()
    try:
        r = requests.get(adresler[0].rstrip("/") + "/robots.txt", headers={"User-Agent": UA}, timeout=20)
        rp.parse(r.text.splitlines() if r.ok else [])
    except requests.RequestException:
        rp.parse([])
    satir = [ad + ":"]
    for u in adresler:
        try:
            k = requests.get(u, headers={"User-Agent": UA}, timeout=20).status_code
        except requests.RequestException as e:
            k = type(e).__name__
        izin = "izin var" if rp.can_fetch("*", u) else "robots YASAK"
        satir.append(f"{u.split('/', 3)[-1] or '/'} -> {k}, {izin}")
    print("  ".join(satir))
