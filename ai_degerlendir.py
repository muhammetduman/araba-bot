# -*- coding: utf-8 -*-
"""
Yapay zeka degerlendirmesi: kelime filtresini gecen ilani Google Gemini (ucretsiz) ya da Claude okur
(baslik, aciklama, ozellikler, satici bilgisi ve fotograflar), flip icin degerli mi karar verir.
Sadece "gonder" dedikleri Telegram'a gider.
"""
import base64
import json
import time

import requests

TARAYICI = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
}

SISTEM = """You evaluate used-car listings for a buyer in Maine who flips cars for profit.

The buyer:
- Buys from private sellers within about 200 miles (Maine, New Hampshire, Massachusetts).
- Does DIY repairs: brakes, axles, hoses, suspension, sensors, general bolt-on work.
- Does NOT touch engine internals or transmissions. Any sign of engine or transmission trouble
  (slipping, hard shifts, knocking, overheating, head gasket, burning oil, check engine for misfire
  or transmission codes) makes the car a pass, unless the buyer's accepted problems list below includes it.
- Wants to avoid curbstoners (people flipping cars while posing as private owners) and dealers.
  This is a HARD rule: if the seller looks like a dealer or a curbstoner (dealer photos, several cars
  for sale, "just bought it", "selling for a friend", title not in seller's name, the bot's own warnings
  in bot_uyarilari say so), karar must be "ele" and puan at most 3, however good the car looks.
- Take the bot's own warnings (bot_uyarilari) seriously; do not score above the bot without a clear reason.
- Needs at least {kar} dollars net profit after purchase price, repairs, travel and fees,
  plus a {tampon} dollar buffer for surprises.

Judge from everything given: title, description, specs, seller info and photos.
Rust matters a lot in New England: frame or rocker rust is a pass, light surface rust is fine.
In photos also look for dealership signs, lots full of cars for sale, windshield price stickers,
dealer plate frames or logos.

Description quality matters (the buyer's own rule):
- No description at all: puan at most 4, and say in gerekce that there is no description.
- Very short description (under about 30 words, e.g. "runs good, call me"): lower puan by 2.
- Detailed, specific descriptions (maintenance done, known issues stated honestly, reason for selling)
  are a good sign of a real owner: raise puan.

Scoring guide for "puan" (follow it the same way every time, so the same listing always gets
the same score):
- Start at 6.
- +1 one owner or real reason for selling; +1 maintenance records or recent work listed;
  +1 detailed, honest description; +1 price clearly below market (room for the profit target).
- -1 price at or above market; -2 check engine light or vague "needs work"; -2 short description;
  -1 high miles for the year; -2 visible body damage or heavy surface rust.
- Caps: no description -> at most 4; dealer or curbstoner -> at most 3; engine/transmission
  problem, frame rust, salvage/rebuilt title -> at most 2.
- PROFIT FIRST (the buyer's rule: a nice car with no profit is worthless to him). After you estimate
  tahmini_net_kar: negative -> puan at most 2 and karar "ele"; under half of the profit target ->
  at most 4; under the profit target -> at most 5. A good car does not get a good score at a bad price.
- Clamp to 1-10. karar is "gonder" only when puan is 6 or more and no cap applied.

Market price (the buyer wants this for EVERY listing, also the ones you pass):
- piyasa_fiyati_alt / piyasa_fiyati_ust: realistic private-party price range in New England for this
  exact year, make, model (trim/engine if known) and mileage, in its CURRENT condition, with the visible
  or stated problems (rust, damage, warning lights, needed repairs) already taken into account.
- tahmini_satis_fiyati: what the buyer could realistically sell it for privately after doing the repairs.
- tahmini_tamir_maliyeti: DIY parts cost for the stated or visible problems (0 if none known).
- tahmini_net_kar: tahmini_satis_fiyati - asking price - tahmini_tamir_maliyeti (can be negative).
- piyasa_notu: one short Turkish sentence on how you got the price (year, miles, problems).
Use your general knowledge of private-party prices; be conservative, and say so in piyasa_notu when unsure. Be strict: send only listings
that are worth the buyer's time. Write "gerekce" in Turkish, two short sentences.
Write "saticiya_sorular" in English, ready to send to the seller, at most 3 questions."""

SEMA = {
    "type": "object",
    "properties": {
        "karar": {"type": "string", "enum": ["gonder", "ele"]},
        "puan": {"type": "integer"},
        "tahmini_satis_fiyati": {"type": "integer"},
        "tahmini_tamir_maliyeti": {"type": "integer"},
        "tahmini_net_kar": {"type": "integer"},
        "piyasa_fiyati_alt": {"type": "integer"},
        "piyasa_fiyati_ust": {"type": "integer"},
        "piyasa_notu": {"type": "string"},
        "gorulen_sorunlar": {"type": "array", "items": {"type": "string"}},
        "motor_sanziman_riski": {"type": "string", "enum": ["dusuk", "orta", "yuksek", "bilinmiyor"]},
        "satici_tipi": {"type": "string", "enum": ["sahibinden", "curbstoner_suphesi", "bayi"]},
        "galeri_isareti_fotoda": {"type": "boolean"},
        "gerekce": {"type": "string"},
        "saticiya_sorular": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["karar", "puan", "tahmini_satis_fiyati", "tahmini_tamir_maliyeti", "tahmini_net_kar",
                 "piyasa_fiyati_alt", "piyasa_fiyati_ust", "piyasa_notu", "gorulen_sorunlar", "motor_sanziman_riski", "satici_tipi", "galeri_isareti_fotoda", "gerekce",
                 "saticiya_sorular"],
    "additionalProperties": False,
}

def _sistem(ayar):
    """Sistem metni + kullanicinin paneldeki kurallari."""
    metin = SISTEM.format(kar=ayar.get("hedef_net_kar", 1000), tampon=ayar.get("tamir_tamponu", 300))
    kurallar = [f"Price range: ${ayar.get('min_fiyat')} - ${ayar.get('max_fiyat')}. "
                f"Model year {ayar.get('min_yil')} or newer. At most {ayar.get('max_mil'):,} miles."
                if isinstance(ayar.get("max_mil"), int) else ""]
    if ayar.get("aranan_modeller"):
        kurallar.append("Only interested in: " + ", ".join(ayar["aranan_modeller"]) + ".")
    if ayar.get("elenecek_kelimeler"):
        kurallar.append("Pass (karar=ele) if the listing really has any of these problems (not when negated, "
                        "e.g. 'no rust' is fine): " + ", ".join(ayar["elenecek_kelimeler"][:60]) + ".")
    if ayar.get("sari_bayrak_kelimeler"):
        kurallar.append("Caution, lower puan a little but do not pass: " + ", ".join(ayar["sari_bayrak_kelimeler"][:30]) + ".")
    if ayar.get("artı_kelimeler"):
        kurallar.append("Good signs, raise puan: " + ", ".join(ayar["artı_kelimeler"][:30]) + ".")
    if ayar.get("curbstoner_kelimeler"):
        kurallar.append("Curbstoner signs: " + ", ".join(ayar["curbstoner_kelimeler"][:30]) + ".")
    import sorunlar
    kabul = [f"{x['ad']} (~${x.get('maliyet', 0)})" for x in sorunlar.liste(ayar) if x.get("tavir") == "dus"]
    red = [x["ad"] for x in sorunlar.liste(ayar) if x.get("tavir") == "ele"]
    if kabul:
        kurallar.append("Problems the buyer ACCEPTS and fixes himself (he wants these cars, they are his chance to "
                        "negotiate the price down): " + "; ".join(kabul) + ". Do NOT pass or lower puan just "
                        "because of these; put their cost into tahmini_tamir_maliyeti instead (the profit cap still applies, "
                        "but judge profit at a realistic negotiated price, about 15% below asking).")
    if red:
        kurallar.append("Problems the buyer does NOT accept (karar ele): " + ", ".join(red) + ".")
    if kabul or red:
        kurallar.append("gorulen_sorunlar: list the names (exactly as written above) of the problems from these two "
                        "lists that the listing or photos show. Empty list if none.")
    if str(ayar.get("ai_ek_kurallar", "")).strip():
        kurallar.append("Extra rules from the buyer (may be in Turkish, follow them):\n" + str(ayar["ai_ek_kurallar"]).strip()[:3000])
    return metin + "\n\nThe buyer's current filter settings:\n- " + "\n- ".join(k for k in kurallar if k)


_uyarildi = set()


def _bir_kere(log, anahtar, mesaj):
    if anahtar not in _uyarildi:
        _uyarildi.add(anahtar)
        log(mesaj)


def foto_indir(url):
    r = requests.get(url, headers=TARAYICI, timeout=30)
    r.raise_for_status()
    tip = r.headers.get("Content-Type", "").split(";")[0].strip().lower()
    if tip == "image/jpg":
        tip = "image/jpeg"
    if tip not in ("image/jpeg", "image/png", "image/webp", "image/gif") or len(r.content) > 4_500_000:
        return None
    return {"type": "image", "source": {"type": "base64", "media_type": tip,
                                        "data": base64.standard_b64encode(r.content).decode("ascii")}}


def aktif_mi(ayar):
    return bool(ayar.get("ai_aktif", ayar.get("foto_kontrol_aktif")))


def _bilgi_metni(ilan, uyarilar, foto_sayisi):
    bilgi = {
        "kaynak": ilan.get("kaynak"),
        "baslik": ilan.get("baslik"),
        "fiyat_dolar": ilan.get("fiyat"),
        "mil": ilan.get("mil"),
        "konum": ilan.get("konum"),
        "ozellikler": ilan.get("ozellikler"),
        "satici": ilan.get("satici"),
        "aciklama": (ilan.get("aciklama") or "")[:4000] or (
            "(NOT AVAILABLE: this site does not let the bot read descriptions. This is not the seller's fault, "
            "so do NOT apply the no-description rule. This is a pre-screen: judge only from title, price, miles, "
            "location and photos. If nothing looks wrong give 6-7. Give low scores only for visible problems: "
            "price far above or suspiciously below market, dealer or car-lot photos, body damage, heavy rust, "
            "salvage/parts hints in the title, miles too high for the price.)"
            if ilan.get("aciklama_erisilemez") else "(seller wrote no description)"),
        "bot_uyarilari": uyarilar,
        "foto_sayisi": foto_sayisi,
    }
    return ("Listing:\n" + json.dumps(bilgi, ensure_ascii=False, indent=1)
            + "\n\nShould the buyer look at this car?")


def _fotolari_al(ilan, ayar, log):
    fotolar = []
    for url in ilan.get("fotolar", [])[: max(0, int(ayar.get("foto_kontrol_sayisi", 4)))]:
        try:
            blok = foto_indir(url)
            if blok:
                fotolar.append(blok)
        except requests.RequestException as e:
            log(f"  foto indirilemedi: {url[:80]} ({e})")
    return fotolar


# ---------------------------------------------------------------- Google Gemini (ucretsiz katman)

GEMINI_MODELLERI = ["gemini-3.6-flash", "gemini-3.5-flash", "gemini-3.5-flash-lite"]
_gemini_bekle = [0.0]   # kota dolunca bu zamana kadar Gemini'ye hic sorma


_son_istek = [0.0]


def _gemini_istek(model, govde, anahtar):
    """Ucretsiz katmanin dakikalik sinirina takilmamak icin istekleri araliklar,
    kisa bir bekleme isterse bekleyip bir kez daha dener."""
    import re
    for deneme in range(2):
        bekle = _son_istek[0] + 7 - time.time()   # dakikada en fazla ~8 istek
        if bekle > 0:
            time.sleep(bekle)
        _son_istek[0] = time.time()
        r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                          headers={"x-goog-api-key": anahtar, "Content-Type": "application/json"},
                          json=govde, timeout=120)
        m = re.search(r'"retryDelay":\s*"(\d+)', r.text) if r.status_code == 429 else None
        if deneme == 0 and m and int(m.group(1)) <= 90:
            time.sleep(int(m.group(1)) + 1)
            continue
        return r
    return r


def _gemini_sema(o):
    """Gemini'nin kabul etmeyebilecegi alanlari semadan cikar."""
    if isinstance(o, dict):
        return {k: _gemini_sema(v) for k, v in o.items() if k != "additionalProperties"}
    if isinstance(o, list):
        return [_gemini_sema(v) for v in o]
    return o


def gemini_degerlendir(ilan, ayar, uyarilar, log):
    anahtar = str(ayar.get("gemini_api_key", "")).strip()
    if not anahtar:
        _bir_kere(log, "gemini_anahtar", "yapay zeka acik ama Gemini API anahtari yok, ucretsiz puanlama kullaniliyor")
        return None
    if time.time() < _gemini_bekle[0]:
        return None   # kota dolu, ucretsiz kural puani devrede

    fotolar = _fotolari_al(ilan, ayar, log)
    parcalar = [{"inline_data": {"mime_type": f["source"]["media_type"], "data": f["source"]["data"]}}
                for f in fotolar]
    parcalar.append({"text": _bilgi_metni(ilan, uyarilar, len(fotolar))})
    govde = {
        "system_instruction": {"parts": [{"text": _sistem(ayar)}]},
        "contents": [{"role": "user", "parts": parcalar}],
        "generationConfig": {"responseMimeType": "application/json", "responseJsonSchema": _gemini_sema(SEMA)},
    }
    secilen = str(ayar.get("gemini_model", "")).strip()
    modeller = ([secilen] if secilen else []) + [m for m in GEMINI_MODELLERI if m != secilen]
    for model in modeller:
        try:
            r = _gemini_istek(model, govde, anahtar)
        except requests.RequestException as e:
            log(f"  Gemini'ye ulasilamadi ({e})")
            return None
        if r.status_code == 404:
            continue   # bu model yok ya da kapatilmis, siradakini dene
        if r.status_code == 429:
            log(f"  Gemini ucretsiz kotasi doldu ({model}), 1 saat ucretsiz puanlama kullanilacak")
            _gemini_bekle[0] = time.time() + 3600
            return None
        if r.status_code in (400, 401, 403) and "API_KEY" in r.text.upper().replace(" ", "_"):
            _bir_kere(log, "gemini_yetki", "Gemini API anahtari gecersiz, panelden kontrol et")
            return None
        if not r.ok:
            log(f"  Gemini hatasi {r.status_code} ({model}): {r.text[:200]}")
            return None
        try:
            aday = r.json()["candidates"][0]
            yazi = "".join(p.get("text", "") for p in aday["content"]["parts"])
            sonuc = json.loads(yazi)
            sonuc["puan"] = int(sonuc["puan"])
            if sonuc["karar"] not in ("gonder", "ele") or not sonuc.get("gerekce"):
                raise ValueError
        except (KeyError, IndexError, ValueError, TypeError):
            log(f"  Gemini cevabi okunamadi ({model})")
            return None
        sonuc = kurallari_uygula(_duzelt(sonuc), uyarilar)
        sonuc["foto_sayisi"] = len(fotolar)
        sonuc["model"] = model
        return sonuc
    _bir_kere(log, "gemini_model", "Gemini modellerinden hicbiri bulunamadi, panelden model adini kontrol et")
    return None


def degerlendir(ilan, ayar, uyarilar, log):
    """Yapay zekanin kararini sozluk olarak dondurur, yapilamazsa None (o zaman ucretsiz kural puani kullanilir)."""
    if not aktif_mi(ayar):
        return None
    if ayar.get("ai_saglayici", "gemini") == "gemini":
        return gemini_degerlendir(ilan, ayar, uyarilar, log)
    anahtar = str(ayar.get("anthropic_api_key", "")).strip()
    if not anahtar:
        _bir_kere(log, "anahtar", "yapay zeka degerlendirmesi acik ama API anahtari yok, atlaniyor")
        return None
    try:
        import anthropic
    except ImportError:
        _bir_kere(log, "paket", "yapay zeka icin 'anthropic' paketi kurulu degil: pip install anthropic")
        return None

    fotolar = _fotolari_al(ilan, ayar, log)
    metin = _bilgi_metni(ilan, uyarilar, len(fotolar))

    client = anthropic.Anthropic(api_key=anahtar)
    model = ayar.get("claude_model") or "claude-opus-5-5"
    istek = dict(
        model=model,
        max_tokens=4000,
        system=_sistem(ayar),
        output_config={"effort": ayar.get("ai_effort", "low"), "format": {"type": "json_schema", "schema": SEMA}},
        messages=[{"role": "user", "content": fotolar + [{"type": "text", "text": metin}]}],
    )
    try:
        if model.startswith(("claude-opus-5", "claude-fable-5", "claude-sonnet-5-5")):
            # model reddederse istegi otomatik olarak uygun bir modele yonlendirir
            cevap = client.beta.messages.create(betas=["server-side-fallback-2026-07-01"],
                                                fallbacks="default", **istek)
        else:
            cevap = client.messages.create(**istek)
    except anthropic.AuthenticationError:
        _bir_kere(log, "yetki", "API anahtari gecersiz, yapay zeka degerlendirmesi yapilamiyor")
        return None
    except anthropic.RateLimitError:
        log("  yapay zeka: istek siniri doldu, bu ilan kelime filtresine gore gidiyor")
        return None
    except anthropic.APIStatusError as e:
        log(f"  yapay zeka API hatasi {e.status_code}: {e.message}")
        return None
    except anthropic.APIConnectionError as e:
        log(f"  yapay zeka: API'ye ulasilamadi ({e})")
        return None

    if cevap.stop_reason != "end_turn":
        log(f"  yapay zeka cevabi tamamlanmadi ({cevap.stop_reason})")
        return None
    yazi = next((b.text for b in cevap.content if b.type == "text"), "")
    try:
        sonuc = json.loads(yazi)
    except json.JSONDecodeError:
        log("  yapay zeka cevabi okunamadi")
        return None
    sonuc = kurallari_uygula(_duzelt(sonuc), uyarilar)
    sonuc["foto_sayisi"] = len(fotolar)
    return sonuc


def mesaj_ekleri(sonuc):
    """Telegram mesajina eklenecek satirlar (piyasa fiyati ve kar satirlari piyasa.py'de)."""
    ilk = [f"🤖 Yapay zeka puani {sonuc['puan']}/10"]
    satirlar = [
        " · ".join(ilk),
        f"🔧 Motor/sanziman riski: {sonuc['motor_sanziman_riski']} · satici: {sonuc['satici_tipi']}"
        + (f" · {sonuc['foto_sayisi']} foto incelendi" if sonuc.get("foto_sayisi") else ""),
        f"💬 {sonuc['gerekce']}",
    ]
    if sonuc.get("saticiya_sorular"):
        satirlar.append("❓ Saticiya sor:\n" + "\n".join(f"- {s}" for s in sonuc["saticiya_sorular"][:3]))
    return satirlar


# ---------------------------------------------------------------- link ile elle puanlama (panelde "Puanla")

def _duzelt(sonuc):
    """Modelin cevabindaki sayilari/alanlari guvenli hale getirir ("$1,500" -> 1500, null -> 0)."""
    import re
    for k in ("tahmini_satis_fiyati", "tahmini_tamir_maliyeti", "tahmini_net_kar",
              "piyasa_fiyati_alt", "piyasa_fiyati_ust"):
        v = sonuc.get(k)
        if isinstance(v, (int, float)):
            sonuc[k] = int(v)
        else:
            m = re.search(r"-?\d[\d,]*", str(v or ""))
            sonuc[k] = int(m.group(0).replace(",", "")) if m else 0
    m = re.search(r"\d+", str(sonuc.get("puan", "")))
    sonuc["puan"] = max(1, min(10, int(m.group(0)))) if m else 5
    for k, v in (("karar", "gonder"), ("motor_sanziman_riski", "bilinmiyor"), ("satici_tipi", "sahibinden"),
                 ("gerekce", ""), ("piyasa_notu", "")):
        sonuc[k] = str(sonuc.get(k) or v)
    if not isinstance(sonuc.get("gorulen_sorunlar"), list):
        sonuc["gorulen_sorunlar"] = []
    if not isinstance(sonuc.get("saticiya_sorular"), list):
        sonuc["saticiya_sorular"] = [str(sonuc["saticiya_sorular"])] if sonuc.get("saticiya_sorular") else []
    g = sonuc.get("galeri_isareti_fotoda")
    sonuc["galeri_isareti_fotoda"] = g if isinstance(g, bool) else str(g).strip().lower() in ("true", "yes", "evet", "1")
    return sonuc


def kurallari_uygula(sonuc, uyarilar):
    """Modelin kararina kesin kurallari uygular: bayi/curbstoner ise puan en fazla 3, karar 'ele'."""
    metin = " ".join(uyarilar or []).lower()
    sebep = None
    if sonuc.get("satici_tipi") == "bayi" or sonuc.get("galeri_isareti_fotoda"):
        sebep = "bayi/galeri isareti"
    elif sonuc.get("satici_tipi") == "curbstoner_suphesi":
        sebep = "curbstoner suphesi"
    elif "curbstoner" in metin or "bayi" in metin or "galeri" in metin:
        sebep = "botun uyarisi: " + next(u for u in uyarilar if any(k in u.lower() for k in ("curbstoner", "bayi", "galeri")))
    if sebep and (sonuc.get("puan", 0) > 3 or sonuc.get("karar") != "ele"):
        sonuc["puan"] = min(int(sonuc.get("puan", 3)), 3)
        sonuc["karar"] = "ele"
        sonuc["gerekce"] = f"Kural: {sebep}, puan en fazla 3. " + str(sonuc.get("gerekce", ""))
    return sonuc


def _metinden_json(yazi):
    """Model cevabindaki JSON'u ayiklar (```json ... ``` icinde de olabilir)."""
    yazi = yazi.strip()
    if yazi.startswith("```"):
        yazi = yazi.strip("`")
        yazi = yazi[yazi.find("{"):]
    bas, son = yazi.find("{"), yazi.rfind("}")
    if bas < 0 or son < bas:
        raise ValueError("cevapta JSON yok")
    return json.loads(yazi[bas:son + 1])


def _url_durumlari(aday):
    meta = aday.get("urlContextMetadata") or aday.get("url_context_metadata") or {}
    liste = meta.get("urlMetadata") or meta.get("url_metadata") or []
    return [str(m.get("urlRetrievalStatus") or m.get("url_retrieval_status") or "") for m in liste]


def gemini_link_ile(ilan, ayar, log, uyarilar=None):
    """Kullanici panelde 'Puanla'ya basinca: ilan linkini Gemini'nin kendi URL okuma araciyla okutur.
    (sonuc, None) ya da (None, sebep) dondurur. Sayfa okunamazsa sebep 'okunamadi' olur."""
    anahtar = str(ayar.get("gemini_api_key", "")).strip()
    if not anahtar:
        return None, "Gemini API anahtari yok (panelde Yapay zeka bolumunden gir)"
    bilinen = {k: ilan.get(k) for k in ("baslik", "fiyat", "mil", "konum", "kaynak")}
    bilinen["bot_uyarilari"] = uyarilar or []
    istem = (f"Open and read this used-car listing page: {ilan['link']}\n"
             f"What the search results already showed: {json.dumps(bilinen, ensure_ascii=False)}\n\n"
             "Evaluate it as described. Reply with ONLY a JSON object with these keys: "
             "karar (\"gonder\" or \"ele\"), puan (1-10 integer), tahmini_satis_fiyati, tahmini_tamir_maliyeti, "
             "tahmini_net_kar, piyasa_fiyati_alt, piyasa_fiyati_ust (integers, dollars), "
             "piyasa_notu (Turkish, one sentence), gorulen_sorunlar (list of problem names from the lists), motor_sanziman_riski (dusuk/orta/yuksek/bilinmiyor), "
             "satici_tipi (sahibinden/curbstoner_suphesi/bayi), galeri_isareti_fotoda (boolean), "
             "gerekce (Turkish, two short sentences), saticiya_sorular (English, max 3), "
             "sayfa_okundu (true only if you actually read the seller's description on the page), "
             "aciklama (the seller's description text as written, max 1500 characters, empty if not read).")
    govde = {
        "system_instruction": {"parts": [{"text": _sistem(ayar)}]},
        "contents": [{"role": "user", "parts": [{"text": istem}]}],
        "tools": [{"url_context": {}}],
    }
    secilen = str(ayar.get("gemini_model", "")).strip()
    for model in ([secilen] if secilen else []) + [m for m in GEMINI_MODELLERI if m != secilen]:
        try:
            r = _gemini_istek(model, govde, anahtar)
        except requests.RequestException as e:
            return None, f"Gemini'ye ulasilamadi ({e})"
        if r.status_code == 404:
            continue
        if r.status_code == 429:
            return None, "Gemini ucretsiz kotasi dolu, biraz sonra tekrar dene ya da aciklamayi yapistir"
        if not r.ok:
            log(f"  Gemini link hatasi {r.status_code} ({model}): {r.text[:300]}")
            return None, f"Gemini hatasi ({r.status_code})"
        try:
            aday = r.json()["candidates"][0]
            yazi = "".join(p.get("text", "") for p in aday.get("content", {}).get("parts", []))
            durumlar = _url_durumlari(aday)
            sonuc = _duzelt(_metinden_json(yazi))
        except (KeyError, IndexError, ValueError, TypeError):
            return None, "okunamadi"
        basarili = any("SUCCESS" in d.upper() for d in durumlar)
        if not sonuc.get("sayfa_okundu") or (durumlar and not basarili):
            log(f"  Gemini sayfayi okuyamadi: {durumlar}")
            return None, "okunamadi"
        for k, v in (("karar", "gonder"), ("tahmini_satis_fiyati", 0), ("tahmini_tamir_maliyeti", 0),
                     ("tahmini_net_kar", 0), ("motor_sanziman_riski", "bilinmiyor"), ("satici_tipi", "sahibinden"),
                     ("galeri_isareti_fotoda", False), ("saticiya_sorular", []), ("gerekce", "")):
            sonuc.setdefault(k, v)
        sonuc["model"] = model
        return kurallari_uygula(sonuc, uyarilar), None
    return None, "Gemini modeli bulunamadi"
