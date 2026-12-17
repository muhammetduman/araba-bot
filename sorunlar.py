# -*- coding: utf-8 -*-
"""
Bilinen sorunlar listesi (panelden tik tik duzenlenir).
Her sorunun bir tamir maliyeti ve tavri var:
  "dus" (panelde tikli, "bu sorunu kabul ediyorum") -> ilan elenmez, maliyeti tamire eklenir,
        kar ve pazarlik (teklif) fiyati buna gore hesaplanir
  "ele" (tiksiz) -> gorulurse ilan elenir (motor, sanziman, cerceve pasi gibi)
  "kapali" -> hic bakilmaz
Bot ilan metninde kelimeleri arar, Gemini de ayni listeden gordugu sorunlari soyler.
Kullanici panelde ilan basina sorunlari kendisi de isaretleyebilir.
"""
import json
import re

VARSAYILAN_SORUNLAR = [
    {"ad": "Check engine isigi", "maliyet": 300, "tavir": "dus",
     "kelimeler": ["check engine", "cel on", "engine light"]},
    {"ad": "ABS / airbag isigi", "maliyet": 250, "tavir": "dus",
     "kelimeler": ["abs light", "airbag light", "srs light", "traction light"]},
    {"ad": "Fren", "maliyet": 200, "tavir": "dus",
     "kelimeler": ["needs brakes", "brakes need", "grinding", "brake line", "needs rotors"]},
    {"ad": "Lastik", "maliyet": 400, "tavir": "dus",
     "kelimeler": ["needs tires", "bald tires", "tires are bald", "tires need"]},
    {"ad": "Suspansiyon / rot", "maliyet": 300, "tavir": "dus",
     "kelimeler": ["ball joint", "tie rod", "control arm", "needs struts", "clunk", "wheel bearing"]},
    {"ad": "Aks / CV", "maliyet": 150, "tavir": "dus",
     "kelimeler": ["cv axle", "cv joint", "cv boot", "needs axle", "clicking when turning"]},
    {"ad": "Egzoz", "maliyet": 250, "tavir": "dus",
     "kelimeler": ["exhaust leak", "needs muffler", "loud exhaust", "catalytic", "cat converter"]},
    {"ad": "Klima", "maliyet": 300, "tavir": "dus",
     "kelimeler": ["ac doesn't", "ac does not", "a/c doesn't", "a/c does not", "ac needs", "needs recharge",
                   "ac not working", "a/c not working"]},
    {"ad": "Aku / sarj / mars", "maliyet": 200, "tavir": "dus",
     "kelimeler": ["dead battery", "needs battery", "bad alternator", "needs alternator", "needs starter",
                   "won't start", "wont start"]},
    {"ad": "Cam catlak", "maliyet": 250, "tavir": "dus",
     "kelimeler": ["cracked windshield", "windshield crack", "windshield is cracked"]},
    {"ad": "Kaporta hasari", "maliyet": 400, "tavir": "dus",
     "kelimeler": ["dents", "fender bender", "body damage", "minor damage", "scratches"]},
    {"ad": "Yuzey pasi", "maliyet": 200, "tavir": "dus",
     "kelimeler": ["surface rust", "some rust", "rust spots", "little rust"]},
    {"ad": "Muayene gecmez", "maliyet": 300, "tavir": "dus",
     "kelimeler": ["needs inspection", "won't pass inspection", "will not pass inspection", "no sticker",
                   "expired sticker", "failed inspection"]},
    {"ad": "Cerceve / rocker pasi", "maliyet": 0, "tavir": "ele",
     "kelimeler": ["frame rust", "rocker rust", "rusted frame", "rust hole", "rotted", "rotten frame"]},
    {"ad": "Sanziman sorunu", "maliyet": 0, "tavir": "ele",
     "kelimeler": ["transmission slip", "slipping", "hard shift", "trans issue", "transmission issue",
                   "transmission problem"]},
    {"ad": "Motor sorunu", "maliyet": 0, "tavir": "ele",
     "kelimeler": ["knocking", "rod knock", "head gasket", "burning oil", "overheating", "misfire", "blown engine"]},
]

OLUMSUZ = ("no ", "zero ", "free of ", "without ", "not ", "never ", "doesn't have ", "does not have ",
           "nothing ", "no signs of ", "no sign of ", "0 ")


def liste(ayar):
    """Paneldeki sorun listesi (yoksa varsayilan)."""
    s = ayar.get("sorunlar")
    if not isinstance(s, list) or not s:
        return [dict(x) for x in VARSAYILAN_SORUNLAR]
    return s


def temizle(gelen):
    """Panelden gelen listeyi dogrular."""
    if isinstance(gelen, str):
        gelen = json.loads(gelen or "[]")
    temiz, adlar = [], set()
    for x in gelen if isinstance(gelen, list) else []:
        if not isinstance(x, dict):
            continue
        ad = str(x.get("ad", "")).strip()[:60]
        if not ad or ad.lower() in adlar:
            continue
        adlar.add(ad.lower())
        try:
            maliyet = max(0, min(20000, int(str(x.get("maliyet", 0)).replace(",", "").replace("$", "").strip() or 0)))
        except ValueError:
            raise ValueError(f"'{ad}' icin maliyet sayi olmali")
        kel = x.get("kelimeler", [])
        if isinstance(kel, str):
            kel = kel.replace("\n", ",").split(",")
        kel = list(dict.fromkeys(k.strip().lower() for k in kel if str(k).strip()))[:30]
        tavir = x.get("tavir") if x.get("tavir") in ("dus", "ele", "kapali") else "dus"
        temiz.append({"ad": ad, "maliyet": maliyet, "tavir": tavir, "kelimeler": kel})
    return temiz


def metinde_bul(metin, ayar):
    """Ilan metninde gecen sorunlarin adlari ('no rust', 'never overheats' gibi olumsuzlar sayilmaz)."""
    metin = (metin or "").lower()
    bulunan = []
    for s in liste(ayar):
        if s.get("tavir") == "kapali":
            continue
        for k in s.get("kelimeler", []):
            desen = re.compile(r"(?<![a-z])" + re.escape(k.lower()) + r"(?![a-z])")
            m = next((m for m in desen.finditer(metin)
                      if not metin[max(0, m.start() - 20):m.start()].endswith(OLUMSUZ)
                      and not re.match(r"[\s-]*free", metin[m.end():m.end() + 6])), None)
            if m:
                bulunan.append(s["ad"])
                break
    return bulunan


def ayir(adlar, ayar):
    """Ad listesini (dus_listesi [(ad, maliyet)], ele_listesi [ad]) olarak ayirir; listede olmayanlari atar."""
    tablo = {s["ad"].lower(): s for s in liste(ayar) if s.get("tavir") != "kapali"}
    dus, ele = [], []
    for ad in dict.fromkeys(a.strip() for a in adlar or [] if str(a).strip()):
        s = tablo.get(ad.lower())
        if not s:
            continue
        if s["tavir"] == "ele":
            ele.append(s["ad"])
        else:
            dus.append((s["ad"], int(s.get("maliyet") or 0)))
    return dus, ele


def gemini_metni(ayar):
    """Gemini'ye verilen sorun listesi."""
    return ", ".join(s["ad"] for s in liste(ayar) if s.get("tavir") != "kapali")


def kabul_edilenleri_sil(metin, ayar):
    """Kabul ettigin sorunlarin kelimelerini metinden cikarir; boylece 'surface rust' yazan ilan
    'rust' eleme kelimesine takilmaz, kural puani da bu sorunlar icin dusmez."""
    metin = (metin or "").lower()
    for s in liste(ayar):
        if s.get("tavir") == "dus":
            for k in s.get("kelimeler", []):
                metin = re.sub(r"(?<![a-z])" + re.escape(k.lower()) + r"(?![a-z])", " ", metin)
    return metin


def tamir_toplami(adlar, ayar):
    dus, _ = ayir(adlar, ayar)
    return sum(m for _, m in dus), dus
