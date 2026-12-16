# -*- coding: utf-8 -*-
"""Sunucuda config.json'u soru sorarak doldurur. Bos birakilan alan eski degerinde kalir."""
import json
from pathlib import Path

KLASOR = Path(__file__).resolve().parent
dosya = KLASOR / "config.json"
ayar = json.loads((dosya if dosya.exists() else KLASOR / "config.example.json").read_text(encoding="utf-8-sig"))

sorular = [
    ("telegram_token", "Telegram token (bilgisayarindaki config.json'da 'telegram_token' satiri)"),
    ("telegram_chat_id", "Telegram chat id (ayni dosyada 'telegram_chat_id' satiri)"),
    ("anthropic_api_key", "Anthropic API anahtari (yoksa Enter'a bas, sonra Telegram'dan /foto ile acarsin)"),
]
for alan, soru in sorular:
    mevcut = str(ayar.get(alan, "")).strip()
    var = mevcut and "BURAYA" not in mevcut
    while True:
        cevap = input(f"{soru}{' [kayitli, degistirmek istemiyorsan Enter]' if var else ''}: ").strip().strip('"')
        if alan == "telegram_chat_id" and cevap and not cevap.lstrip("-").isdigit():
            print("  Chat id sadece rakamdan olusur (ornek: 123456789). Token'i degil chat id'yi yapistir.")
            continue
        if alan == "telegram_token" and cevap and ":" not in cevap:
            print("  Token'in ortasinda ':' isareti olmali (ornek: 123456:ABC...). Tekrar dene.")
            continue
        break
    if cevap:
        ayar[alan] = cevap
if str(ayar.get("anthropic_api_key", "")).strip():
    ayar["foto_kontrol_aktif"] = True

if input("Gmail'den ilan e-postalarini (Facebook, AutoTempest, Cars.com) okuyayim mi? (e/h) [h]: ").strip().lower() in ("e", "evet", "y"):
    adres = input("Gmail adresi: ").strip()
    sifre = input("Gmail uygulama sifresi (16 harf, bosluklu olabilir): ").strip().replace(" ", "")
    if adres and len(sifre) == 16:
        ayar.update(eposta_aktif=True, eposta_adres=adres, eposta_uygulama_sifresi=sifre)
    else:
        print("  Adres ya da sifre eksik/yanlis gorunuyor, e-posta kismi atlandi.")

if input("eBay Motors'u da arayayim mi? (e/h) [h]: ").strip().lower() in ("e", "evet", "y"):
    app = input("eBay App ID (Client ID): ").strip()
    cert = input("eBay Cert ID (Client Secret): ").strip()
    kod = input("Arama merkezi posta kodu [04101]: ").strip() or "04101"
    if app and cert:
        ayar.update(ebay_aktif=True, ebay_app_id=app, ebay_cert_id=cert, ebay_posta_kodu=kod)

dosya.write_text(json.dumps(ayar, ensure_ascii=False, indent=2), encoding="utf-8")
print("config.json kaydedildi.")
