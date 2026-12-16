# -*- coding: utf-8 -*-
"""
Yapay zeka degerlendirmesi: kelime filtresini gecen ilani Claude okur
(baslik, aciklama, ozellikler, satici bilgisi ve fotograflar), flip icin degerli mi karar verir.
Sadece "gonder" dedikleri Telegram'a gider.
"""
import base64
import json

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
  or transmission codes) makes the car a pass.
- Wants to avoid curbstoners (people flipping cars while posing as private owners) and dealers.
- Needs at least {kar} dollars net profit after purchase price, repairs, travel and fees,
  plus a {tampon} dollar buffer for surprises.

Judge from everything given: title, description, specs, seller info and photos.
Rust matters a lot in New England: frame or rocker rust is a pass, light surface rust is fine.
In photos also look for dealership signs, lots full of cars for sale, windshield price stickers,
dealer plate frames or logos.

Estimate resale value from your general knowledge of private-party prices for that year, make,
model and mileage in New England. Say so when you are unsure. Be strict: send only listings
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
        "motor_sanziman_riski": {"type": "string", "enum": ["dusuk", "orta", "yuksek", "bilinmiyor"]},
        "satici_tipi": {"type": "string", "enum": ["sahibinden", "curbstoner_suphesi", "bayi"]},
        "galeri_isareti_fotoda": {"type": "boolean"},
        "gerekce": {"type": "string"},
        "saticiya_sorular": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["karar", "puan", "tahmini_satis_fiyati", "tahmini_tamir_maliyeti", "tahmini_net_kar",
                 "motor_sanziman_riski", "satici_tipi", "galeri_isareti_fotoda", "gerekce",
                 "saticiya_sorular"],
    "additionalProperties": False,
}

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


def degerlendir(ilan, ayar, uyarilar, log):
    """Claude'un kararini sozluk olarak dondurur, yapilamazsa None (o zaman ilan kelime filtresine gore gider)."""
    if not aktif_mi(ayar):
        return None
    anahtar = str(ayar.get("anthropic_api_key", "")).strip()
    if not anahtar:
        _bir_kere(log, "anahtar", "yapay zeka degerlendirmesi acik ama API anahtari yok, atlaniyor")
        return None
    try:
        import anthropic
    except ImportError:
        _bir_kere(log, "paket", "yapay zeka icin 'anthropic' paketi kurulu degil: pip install anthropic")
        return None

    fotolar = []
    for url in ilan.get("fotolar", [])[: max(0, int(ayar.get("foto_kontrol_sayisi", 4)))]:
        try:
            blok = foto_indir(url)
            if blok:
                fotolar.append(blok)
        except requests.RequestException as e:
            log(f"  foto indirilemedi: {url[:80]} ({e})")

    bilgi = {
        "kaynak": ilan.get("kaynak"),
        "baslik": ilan.get("baslik"),
        "fiyat_dolar": ilan.get("fiyat"),
        "mil": ilan.get("mil"),
        "konum": ilan.get("konum"),
        "ozellikler": ilan.get("ozellikler"),
        "satici": ilan.get("satici"),
        "aciklama": (ilan.get("aciklama") or "")[:4000] or "(aciklama okunamadi)",
        "bot_uyarilari": uyarilar,
        "foto_sayisi": len(fotolar),
    }
    metin = ("Listing:\n" + json.dumps(bilgi, ensure_ascii=False, indent=1)
             + "\n\nShould the buyer look at this car?")

    client = anthropic.Anthropic(api_key=anahtar)
    model = ayar.get("claude_model") or "claude-opus-5-5"
    istek = dict(
        model=model,
        max_tokens=4000,
        system=SISTEM.format(kar=ayar.get("hedef_net_kar", 1000), tampon=ayar.get("tamir_tamponu", 300)),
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
    sonuc["foto_sayisi"] = len(fotolar)
    return sonuc


def mesaj_ekleri(sonuc):
    """Telegram mesajina eklenecek satirlar."""
    satirlar = [
        f"🤖 Puan {sonuc['puan']}/10 · tahmini satis ${sonuc['tahmini_satis_fiyati']:,} · "
        f"tamir ${sonuc['tahmini_tamir_maliyeti']:,} · net kar ~${sonuc['tahmini_net_kar']:,}",
        f"🔧 Motor/sanziman riski: {sonuc['motor_sanziman_riski']} · satici: {sonuc['satici_tipi']}"
        + (f" · {sonuc['foto_sayisi']} foto incelendi" if sonuc.get("foto_sayisi") else ""),
        f"💬 {sonuc['gerekce']}",
    ]
    if sonuc.get("saticiya_sorular"):
        satirlar.append("❓ Saticiya sor:\n" + "\n".join(f"- {s}" for s in sonuc["saticiya_sorular"][:3]))
    return satirlar
