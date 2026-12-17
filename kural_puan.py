# -*- coding: utf-8 -*-
"""
Ucretsiz puanlama: yapay zeka olmadan, ilan aciklamasini kurallarla okuyup 1-10 arasi puan verir.
Yapay zeka kadar akilli degil (baglami ve fotograflari anlamaz) ama bedava ve aninda calisir.
"""
import re
from datetime import datetime

# (desen, puan, aciklama). Desenler kucuk harfli metinde aranir.
ARTI = [
    (r"\b(one|1|single) owner\b", 1.5, "tek sahip"),
    (r"\b(service|maintenance) (records|history)\b|\breceipts\b", 1.5, "bakim kayitlari var"),
    (r"\b(new|newer|recent(ly)?( replaced)?) (tires|brakes|battery|exhaust|struts|rotors)\b", 0.5, "yeni parcalar"),
    (r"\btiming belt (done|replaced|changed)\b|\bnew timing belt\b", 1, "triger degismis"),
    (r"\bgarage kept\b|\bgaraged\b", 0.5, "garajda durmus"),
    (r"\b(inspected|new (inspection )?sticker|fresh (inspection|sticker)|passes inspection)\b", 1, "muayenesi yeni"),
    (r"\bhighway miles\b", 0.5, "otoyol kilometresi"),
    (r"\b(oil changed? (every|regularly)|regular oil changes)\b", 0.5, "duzenli yag degisimi"),
    (r"\b(shifts? (smooth|great|perfect)|transmission (is )?(good|great|perfect|smooth))\b", 1, "sanziman iyi"),
    (r"\b(engine|motor) (runs )?(strong|great|perfect|good)\b|\bruns (great|perfect|excellent|strong)\b", 1, "motor iyi"),
    (r"\b(no|zero) (check engine|cel|warning) lights?\b|\bno lights on\b", 0.5, "ikaz lambasi yok"),
    (r"\b(my|our) (daughter|son|wife|husband|mom|mother|dad|father|grandma|grandmother|kid)\b"
     r"|\bbought (a )?new car\b|\bmoving\b|\bno longer need\b|\bupgraded\b", 1, "satis sebebi anlatilmis (gercek sahip isareti)"),
    (r"\b(rust ?free|no rust|minimal rust|undercoated|fluid film|oil sprayed|southern car)\b", 1, "pas yok/korunmus"),
]

EKSI = [
    (r"\bas[- ]is\b", -1, "'as is' satiliyor"),
    (r"\bneeds? (some )?work\b|\bneeds? (tlc|love)\b", -1, "is istiyor"),
    (r"\bcheck engine( light)?( is)? on\b|\bcel on\b|\bengine light on\b", -2, "motor ikaz lambasi yanik"),
    (r"\b(surface|minor|some|light) rust\b", -1, "pas var (hafif)"),
    (r"\b(exhaust leak|loud exhaust|needs exhaust)\b", -0.5, "egzoz sorunu"),
    (r"\b(won'?t|will not|didn'?t) pass inspection\b|\bneeds (an )?inspection\b|\bno sticker\b", -1.5, "muayeneden gecmiyor"),
    (r"\b(no|zero) (lowballers|low ?ballers)\b|\bfirm\b|\bnot in a rush\b", -0.5, "pazarliga kapali"),
    (r"\b(text|call) (only|me)\b|\bserious (buyers|inquiries) only\b", -0.3, "hazir kalip ifade"),
    (r"\bclean title in hand\b|\btitle in hand\b", -0.5, "curbstoner kalibi"),
    (r"\b(abs|airbag|srs|traction) light\b", -0.5, "ikaz lambasi"),
    (r"\b(leak(s|ing)?) (oil|coolant)\b|\boil leak\b|\bcoolant leak\b", -1, "kacak var"),
]


def puanla(ilan, uyarilar, ayar=None):
    """(puan, artilar, eksiler) dondurur. Puan 1-10.
    Panelde kabul ettigin sorunlar (tikli) puani dusurmez; onlarin maliyeti kar hesabina girer."""
    metin = " ".join([ilan.get("baslik") or "", ilan.get("aciklama") or "", ilan.get("ozellikler") or ""]).lower()
    if ayar is not None:
        import sorunlar
        metin = sorunlar.kabul_edilenleri_sil(metin, ayar)
    puan = 5.0
    artilar, eksiler = [], []
    for desen, deger, ad in ARTI:
        if re.search(desen, metin):
            puan += deger
            artilar.append(ad)
    for desen, deger, ad in EKSI:
        if re.search(desen, metin):
            puan += deger
            eksiler.append(ad)

    aciklama = (ilan.get("aciklama") or "").strip()
    if not aciklama:
        eksiler.append("aciklama okunamadi")
    elif len(aciklama) < 80:
        puan -= 1
        eksiler.append("aciklama cok kisa")
    elif len(aciklama) > 400:
        puan += 0.5
        artilar.append("detayli aciklama")

    # yila gore kilometre
    yil = re.search(r"\b(19[89]\d|20[0-4]\d)\b", ilan.get("baslik", ""))
    mil = ilan.get("mil")
    if not mil:
        m = re.search(r"(\d{2,3})[,.]?(\d{3})\s*(?:miles|mi\b)|(\d{2,3})\s*k\s*(?:miles|mi\b)?", metin)
        if m:
            mil = int(m.group(1) + m.group(2)) if m.group(1) else int(m.group(3)) * 1000
    if yil and mil:
        yas = max(1, datetime.now().year - int(yil.group(1)))
        yillik = mil / yas
        if yillik < 9000:
            puan += 1
            artilar.append(f"yilda ~{yillik/1000:.0f}k mil (az)")
        elif yillik > 16000:
            puan -= 0.5
            eksiler.append(f"yilda ~{yillik/1000:.0f}k mil (cok)")
    if mil and mil > 180000:
        puan -= 1
        eksiler.append("180k mil ustu")

    # botun kendi uyarilari
    for u in uyarilar:
        if "curbstoner" in u:
            puan -= 1.5
        elif "motor/sanziman hakkinda bilgi yok" in u:
            puan -= 0.5
        elif "bayi" in u or "cok satis" in u:
            puan -= 1

    return max(1, min(10, round(puan))), artilar, eksiler


def birlestir(ai_puan, kural, aciklama_erisilemez=False):
    """Yapay zeka puani ile botun kural puanini tek 'ortak' puana cevirir.
    (ortak, fark_buyuk_mu) dondurur. Aciklama okunamadiysa kural puani anlamsiz, sadece yapay zeka sayilir."""
    if ai_puan is None:
        return (kural, False) if kural is not None else (None, False)
    if kural is None or aciklama_erisilemez:
        return ai_puan, False
    ortak = round((ai_puan + kural) / 2)
    # kesin kurallar (bayi/curbstoner/motor) yapay zekada 3 ve altina iner; ortalama bunu yukari cekmesin
    if ai_puan <= 3:
        ortak = min(ortak, ai_puan)
    return max(1, min(10, ortak)), abs(ai_puan - kural) >= 3
