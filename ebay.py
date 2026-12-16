# -*- coding: utf-8 -*-
"""
eBay Motors kaynagi: eBay'in resmi Browse API'si ile araba ilanlarini arar.
Anahtar icin developer.ebay.com'da ucretsiz gelistirici hesabi acilir (App ID + Cert ID).
"""
import base64
import time

import requests

TOKEN_URL = "https://api.ebay.com/identity/v1/oauth2/token"
ARAMA_URL = "https://api.ebay.com/buy/browse/v1/item_summary/search"
ARABA_KATEGORISI = "6001"   # eBay Motors > Cars & Trucks

_token = {"deger": None, "bitis": 0}


def _token_al(ayar):
    if _token["deger"] and time.time() < _token["bitis"] - 60:
        return _token["deger"]
    kimlik = f"{ayar['ebay_app_id'].strip()}:{ayar['ebay_cert_id'].strip()}"
    r = requests.post(TOKEN_URL, timeout=30,
                      headers={"Authorization": "Basic " + base64.b64encode(kimlik.encode()).decode(),
                               "Content-Type": "application/x-www-form-urlencoded"},
                      data={"grant_type": "client_credentials",
                            "scope": "https://api.ebay.com/oauth/api_scope"})
    r.raise_for_status()
    veri = r.json()
    _token.update(deger=veri["access_token"], bitis=time.time() + int(veri.get("expires_in", 7200)))
    return _token["deger"]


def ebay_ara(ayar):
    filtre = ",".join([
        f"price:[{ayar['min_fiyat']}..{ayar['max_fiyat']}]",
        "priceCurrency:USD",
        "deliveryOptions:{SELLER_ARRANGED_LOCAL_PICKUP}",
        "pickupCountry:US",
        f"pickupPostalCode:{ayar.get('ebay_posta_kodu', '04101')}",
        f"pickupRadius:{ayar.get('ebay_yaricap_mil', 200)}",
        "pickupRadiusUnit:mi",
    ])
    r = requests.get(ARAMA_URL, timeout=30,
                     headers={"Authorization": "Bearer " + _token_al(ayar),
                              "X-EBAY-C-MARKETPLACE-ID": "EBAY_US"},
                     params={"category_ids": ARABA_KATEGORISI, "filter": filtre,
                             "sort": "newlyListed", "limit": 50, "fieldgroups": "EXTENDED"})
    r.raise_for_status()
    ilanlar = []
    for o in r.json().get("itemSummaries", []):
        yer = o.get("itemLocation") or {}
        satici = o.get("seller") or {}
        fotolar = [(o.get("image") or {}).get("imageUrl")] + \
                  [i.get("imageUrl") for i in o.get("additionalImages", [])]
        puan = satici.get("feedbackScore")
        ilanlar.append({
            "id": "eb-" + o["itemId"],
            "kaynak": "eBay Motors",
            "baslik": o.get("title", ""),
            "fiyat": int(float((o.get("price") or {}).get("value", 0))) or None,
            "konum": ", ".join(x for x in (yer.get("city"), yer.get("stateOrProvince"), yer.get("postalCode")) if x),
            "link": o.get("itemWebUrl", ""),
            "yil_zorunlu": True,
            "aciklama": o.get("shortDescription", "") or "",
            "ozellikler": " | ".join(x for x in (o.get("condition"),
                                                 ", ".join(o.get("buyingOptions", []))) if x),
            "satici": f"{satici.get('username')}, puan {puan} (%{satici.get('feedbackPercentage')})",
            "telefon": f"eb-satici-{satici.get('username')}",   # ayni saticinin baska araba ilani -> curbstoner uyarisi
            "fotolar": [f for f in fotolar if f],
            "cok_satisli": isinstance(puan, int) and puan >= 200,
        })
    return ilanlar
