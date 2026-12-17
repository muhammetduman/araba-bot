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
    # kabul ettigin sorunlar: botun metinde buldugu + Gemini'nin gordugu
    import sorunlar
    if "sorunlar" not in ilan:
        ilan["sorunlar"] = sorunlar.metinde_bul(" ".join([ilan.get("baslik") or "", ilan.get("aciklama") or ""]), ayar)
    adlar = list(dict.fromkeys(list(ilan.get("sorunlar") or []) + list((ai or {}).get("gorulen_sorunlar") or [])))
    sorun_tamir, dus = sorunlar.tamir_toplami(adlar, ayar)
    tamir = max(0, (ai or {}).get("tahmini_tamir_maliyeti") or 0, sorun_tamir)
    if ai is not None:
        ai["tahmini_tamir_maliyeti"] = tamir
    kar = satis - fiyat - tamir if (satis and fiyat) else None
    hedef = int(ayar.get("hedef_net_kar", 1000) or 0)
    teklif = satis - tamir - hedef if satis else None   # hedef kar kalsin diye verilebilecek en yuksek fiyat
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
    if dus:
        satirlar.append("🔧 Sorunlar: " + ", ".join(f"{a} (~${m:,})" for a, m in dus))
    if kar is not None:
        isaret = "✅" if kar >= hedef else ("🟡" if kar > 0 else "❌")
        kar_yazi = f"{'-' if kar < 0 else ''}${abs(kar):,}"
        satirlar.append(f"🧮 Kar: satis ~${satis:,} - alis ${fiyat:,}" + (f" - tamir ~${tamir:,}" if tamir else "")
                        + f" = {kar_yazi} {isaret}" + (f" (hedef ${hedef:,})" if hedef else "")
                        + ("" if ai else " (sadece bot tahmini)"))
    if teklif is not None and fiyat and teklif < fiyat:
        if teklif > 0:
            satirlar.append(f"🤝 Pazarlik: en fazla ${teklif:,} teklif et (ilan fiyatindan ${fiyat - teklif:,} asagi)")
        else:
            satirlar.append("🤝 Pazarlik: bu fiyattan hedef kar cikmaz")
    elif teklif is not None and fiyat and dus:
        satirlar.append(f"🤝 Pazarlik: ${teklif:,}'a kadar odesen bile hedef kar kalir")
    ilan["piyasa"] = {"piyasa": ai_orta or bot_medyan, "kar": kar, "teklif": teklif, "sorunlar": [a for a, _ in dus],
                      "satirlar": satirlar}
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
    kar = pz["kar"]
    if pz.get("sorunlar") and ilan.get("fiyat"):
        # kabul ettigin sorunu olan arabada fiyat kirilir: pazarlik payini kara say
        kar += ilan["fiyat"] * int(ayar.get("sorun_pazarlik_yuzde", 15)) // 100
    sinir = kar_siniri(kar, hedef)
    if sinir is not None and ilan["ortak"] > sinir:
        eski = ilan["ortak"]
        ilan["ortak"] = sinir
        kar = pz["kar"]
        ilan["kar_notu"] = (f"💸 Kar {'-' if kar < 0 else ''}${abs(kar):,}, hedef ${hedef:,} altinda"
                            + (" (pazarlik payi sayildi)" if pz.get("sorunlar") else "") + f": puan {eski} -> {sinir}")
        if sinir <= 2:
            ai["karar"] = "ele"
    return ilan["ortak"]
