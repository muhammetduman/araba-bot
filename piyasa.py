# -*- coding: utf-8 -*-
"""
Piyasa fiyati ve kar hesabi.
- Gemini: yil/marka/model/mil ve gorunen sorunlara gore piyasa araligi + tamir sonrasi satis fiyati verir.
- Bot: kendi veritabanindaki benzer ilanlarin (ayni marka+model, yil +-2) fiyatlarinin ortasini bulur.
Kar her zaman burada kodla hesaplanir: satis - alis fiyati - tamir.
"""
import re
import statistics
from datetime import datetime, timedelta

YIL = re.compile(r"\b(19[5-9]\d|20[0-4]\d)\b")
BOS_KELIME = {"the", "a", "for", "sale", "obo", "clean", "title", "low", "miles", "mile", "runs", "great",
              "good", "excellent", "condition", "used", "car", "4dr", "2dr", "sedan", "-", "–", "|"}
MARKA_DUZELT = {"chevy": "chevrolet", "vw": "volkswagen", "mercedes-benz": "mercedes", "benz": "mercedes"}


def arac_bilgisi(baslik):
    """'2012 Honda Civic LX 4dr' -> (2012, 'honda', 'civic'). Bulamazsa None'lar."""
    baslik = (baslik or "").lower()
    m = YIL.search(baslik)
    if not m:
        return None, None, None
    kelimeler = [k for k in re.split(r"[\s,/]+", baslik[m.end():]) if k and k not in BOS_KELIME]
    if len(kelimeler) < 2:
        return int(m.group(1)), None, None
    marka = MARKA_DUZELT.get(kelimeler[0], kelimeler[0])
    return int(m.group(1)), marka, kelimeler[1]


def benzer_ilan_fiyati(db, ilan, gun=90):
    """Botun gordugu benzer ilanlarin fiyat ortasi: (medyan, adet). En az 3 benzer yoksa (None, adet)."""
    yil, marka, model = arac_bilgisi(ilan.get("baslik"))
    if not (yil and marka and model) or db is None:
        return None, 0
    markalar = [marka] + [k for k, v in MARKA_DUZELT.items() if v == marka]
    kosul = " OR ".join("lower(baslik) LIKE ?" for _ in markalar)
    try:
        satirlar = db.execute(
            f"SELECT fiyat, baslik FROM ilanlar WHERE id<>? AND fiyat BETWEEN 500 AND 150000 AND ({kosul}) "
            f"AND lower(baslik) LIKE ? AND COALESCE(yil, 0) BETWEEN ? AND ? AND son_gorulme >= ?",
            [ilan.get("id") or ""] + [f"%{m}%" for m in markalar] + [f"%{model}%", yil - 2, yil + 2,
             (datetime.now() - timedelta(days=gun)).isoformat(timespec="seconds")]).fetchall()
    except Exception:
        return None, 0
    fiyatlar = []
    for fiyat, baslik in satirlar:
        y, mk, md = arac_bilgisi(baslik)
        if y and abs(y - yil) <= 2 and mk == marka and md == model:
            fiyatlar.append(fiyat)
    if len(fiyatlar) < 3:
        return None, len(fiyatlar)
    return int(round(statistics.median(fiyatlar), -1)), len(fiyatlar)


def hesapla(ilan, ai=None, db=None, ayar=None):
    """ilan['piyasa'] sozlugunu doldurur: piyasa (orta), kar ve mesaj satirlari."""
    ayar = ayar or {}
    fiyat = ilan.get("fiyat")
    bot_medyan, bot_adet = benzer_ilan_fiyati(db, ilan)
    alt = (ai or {}).get("piyasa_fiyati_alt") or 0
    ust = (ai or {}).get("piyasa_fiyati_ust") or 0
    if alt and ust and alt > ust:
        alt, ust = ust, alt
    ai_orta = (alt + ust) // 2 if alt and ust else (alt or ust or None)
    satis = (ai or {}).get("tahmini_satis_fiyati") or ai_orta or bot_medyan
    tamir = max(0, (ai or {}).get("tahmini_tamir_maliyeti") or 0)
    kar = satis - fiyat - tamir if (satis and fiyat) else None
    if ai is not None and kar is not None:
        ai["tahmini_net_kar"] = kar   # modelin kendi hesabina guvenme, kodla hesapla

    satirlar = []
    parcalar = []
    if alt and ust and alt != ust:
        parcalar.append(f"Gemini ${alt:,}-${ust:,}")
    elif ai_orta:
        parcalar.append(f"Gemini ~${ai_orta:,}")
    if bot_medyan:
        parcalar.append(f"bot: benzer {bot_adet} ilanin fiyat ortasi ${bot_medyan:,}")
    if parcalar:
        satirlar.append("💰 Piyasa: " + " · ".join(parcalar))
    elif ai is None:
        satirlar.append("💰 Piyasa: tahmin yok (yapay zeka kullanilamadi, benzer ilan az)")
    if (ai or {}).get("piyasa_notu"):
        satirlar.append("📝 " + ai["piyasa_notu"])
    if kar is not None:
        hedef = int(ayar.get("hedef_net_kar", 1000) or 0)
        isaret = "✅" if kar >= hedef else ("🟡" if kar > 0 else "❌")
        kar_yazi = f"{'-' if kar < 0 else ''}${abs(kar):,}"
        satirlar.append(f"🧮 Kar: satis ~${satis:,} - alis ${fiyat:,}" + (f" - tamir ~${tamir:,}" if tamir else "")
                        + f" = {kar_yazi} {isaret}" + (f" (hedef ${hedef:,})" if hedef else "")
                        + ("" if ai else " (sadece bot tahmini)"))
    ilan["piyasa"] = {"piyasa": ai_orta or bot_medyan, "kar": kar, "satirlar": satirlar}
    return ilan["piyasa"]


def kar_siniri(kar, hedef):
    """Kar dusukse puan en fazla kac olabilir (alicinin kurali: araba iyi ama kar yoksa puan da yok)."""
    if kar is None:
        return None
    if kar < 0:
        return 2
    if kar < hedef * 0.5:
        return 4
    if kar < hedef:
        return 5
    return None


def karla_sinirla(ilan, ayar):
    """Yapay zekanin piyasa tahminine gore kar hedefin altindaysa ortak puani dusurur.
    ilan['ortak'] ve (gerekirse) ilan['ai']['karar'] guncellenir; not satiri ilan['kar_notu']'na yazilir."""
    ai = ilan.get("ai")
    pz = ilan.get("piyasa") or {}
    if not ai or ilan.get("ortak") is None or pz.get("kar") is None:
        return ilan.get("ortak")
    hedef = int(ayar.get("hedef_net_kar", 1000) or 0)
    sinir = kar_siniri(pz["kar"], hedef)
    if sinir is not None and ilan["ortak"] > sinir:
        eski = ilan["ortak"]
        ilan["ortak"] = sinir
        kar = pz["kar"]
        ilan["kar_notu"] = (f"💸 Kar {'-' if kar < 0 else ''}${abs(kar):,}, hedef ${hedef:,} altinda: "
                            f"puan {eski} -> {sinir}")
        if kar < 0:
            ai["karar"] = "ele"
    return ilan["ortak"]
