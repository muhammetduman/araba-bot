# -*- coding: utf-8 -*-
"""Yapay zeka degerlendirmesini ornek bir ilanla dener ve sonucu ekrana yazar.
Kullanim (sunucuda):  .venv/bin/python ai_test.py"""
import json
import sys

import ai_degerlendir
import panel

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

ayar = panel.oku()
ayar["ai_aktif"] = True   # sadece bu deneme icin, ayarlari degistirmez
saglayici = ayar.get("ai_saglayici", "gemini")
anahtar = ayar.get("gemini_api_key" if saglayici == "gemini" else "anthropic_api_key", "")
print(f"Saglayici: {saglayici}, anahtar: {'kayitli' if str(anahtar).strip() else 'YOK (panelden gir)'}")
print(f"Yapay zeka panelde: {'ACIK' if ai_degerlendir.aktif_mi(panel.oku()) else 'KAPALI (panelden ac)'}")

ilan = {
    "kaynak": "deneme",
    "baslik": "2009 Toyota Corolla LE",
    "fiyat": 3200,
    "mil": 168000,
    "konum": "Portland, ME",
    "aciklama": "One owner, runs and drives great, shifts smooth. Some surface rust on rear wheel wells, "
                "frame solid. New brakes last year. Check engine light on (O2 sensor). Clean title in hand.",
    "fotolar": [],
}
print("Ornek ilan gonderiliyor...")
sonuc = ai_degerlendir.degerlendir(ilan, ayar, [], lambda m: print("LOG:", m))
if sonuc:
    print("\nCALISIYOR. Cevap:")
    print(json.dumps(sonuc, ensure_ascii=False, indent=1))
else:
    print("\nCevap alinamadi, yukaridaki LOG satirina bak.")
