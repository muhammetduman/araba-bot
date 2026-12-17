# -*- coding: utf-8 -*-
"""
E-posta kaynagi: Facebook Marketplace, AutoTempest ve Cars.com'un kayitli arama
bildirim e-postalarini Gmail'den okur ve ilanlara cevirir.
Hicbir siteye giris yapmaz ya da siteyi taramaz, sadece sana gelen e-postalari okur.
"""
import email
import hashlib
import imaplib
import re
from datetime import datetime, timedelta
from email.header import decode_header, make_header
from pathlib import Path
from urllib.parse import unquote

from bs4 import BeautifulSoup

KLASOR = Path(__file__).resolve().parent

# gonderen adresinde gecen parca -> kaynak adi
GONDERENLER = {
    "facebookmail.com": "Facebook (e-posta)",
    "autotempest.com": "AutoTempest (e-posta)",
    "cars.com": "Cars.com (e-posta)",
    "offerup.com": "OfferUp (e-posta)",
}

# ilan linki tanima: (desen, id oneki). Desen ham ve unquote edilmis URL'de aranir.
LINK_DESENLERI = [
    (re.compile(r"marketplace/item/(\d+)"), "fb"),
    (re.compile(r"cars\.com/vehicledetail/([\w-]+)"), "cars"),
    (re.compile(r"offerup\.com/item/detail/([\w-]+)"), "ou"),
    (re.compile(r"autotempest\.com/(?:details|listing|redirect|r)/([\w-]+)"), "at"),
]

FIYAT = re.compile(r"\$\s?(\d{1,3}(?:,\d{3})+|\d{3,6})(?!\d)")
YIL = re.compile(r"\b(19[89]\d|20[0-4]\d)\b")
MIL = re.compile(r"(\d{1,3}(?:,\d{3})+|\d{2,3}k|\d{4,6})\s*(?:mi\b|miles)", re.I)


def _baslik_coz(ham):
    try:
        return str(make_header(decode_header(ham or "")))
    except Exception:
        return ham or ""


def _govde_html(mesaj):
    html = metin = ""
    for parca in mesaj.walk():
        tip = parca.get_content_type()
        if tip not in ("text/html", "text/plain") or parca.get_filename():
            continue
        veri = parca.get_payload(decode=True) or b""
        yazi = veri.decode(parca.get_content_charset() or "utf-8", errors="replace")
        if tip == "text/html" and not html:
            html = yazi
        elif tip == "text/plain" and not metin:
            metin = yazi
    return html, metin


def _link_kimligi(href):
    acik = unquote(unquote(href))
    for desen, onek in LINK_DESENLERI:
        m = desen.search(acik)
        if m:
            return f"{onek}-{m.group(1)}"
    return None


def _kapsayici(a):
    """Linkin ait oldugu ilan kutusunu bulur: icinde fiyat gecen en kucuk ust eleman."""
    el = a
    for _ in range(8):
        if el.parent is None:
            break
        el = el.parent
        yazi = el.get_text(" ", strip=True)
        if FIYAT.search(yazi) and len(yazi) < 600:
            return el
    return a


def _sayi(yazi):
    yazi = yazi.lower().replace(",", "")
    return int(float(yazi[:-1]) * 1000) if yazi.endswith("k") else int(yazi)


def ilanlari_cikar(html, kaynak):
    sayfa = BeautifulSoup(html, "html.parser")
    ilanlar = {}
    for a in sayfa.find_all("a", href=True):
        kimlik = _link_kimligi(a["href"])
        if not kimlik:
            continue
        kutu = _kapsayici(a)
        yazi = re.sub(r"\s+", " ", kutu.get_text(" ", strip=True))
        onceki = ilanlar.get(kimlik)
        if onceki and len(onceki["_yazi"]) >= len(yazi):
            continue
        fiyat = FIYAT.search(yazi)
        # baslik: yil ile baslayan parca, yoksa linkin kendi yazisi
        yil = YIL.search(yazi)
        if yil:
            baslik = yazi[yil.start():]
            baslik = FIYAT.split(baslik)[0] if FIYAT.search(baslik) else baslik
            baslik = baslik[:90].strip(" -·|")
        else:
            baslik = a.get_text(" ", strip=True)[:90] or yazi[:90]
        mil = MIL.search(yazi)
        fotolar = [img["src"] for img in kutu.find_all("img", src=True)
                   if img["src"].startswith("https://") and not img["src"].endswith(".gif")]
        # Facebook ilani Apify'dan da gelebilir: ayni id ile kaydet ki ayni ilan iki kez gelmesin
        ilanlar[kimlik] = {
            "id": kimlik if kimlik.startswith("fb-") else "em-" + kimlik,
            "kaynak": kaynak,
            "baslik": baslik,
            "fiyat": int(fiyat.group(1).replace(",", "")) if fiyat else None,
            "konum": "",
            "link": (f"https://www.facebook.com/marketplace/item/{kimlik[3:]}" if kimlik.startswith("fb-")
                     else a["href"]),
            "mil": _sayi(mil.group(1)) if mil else None,
            "aciklama": yazi,
            "ozellikler": "",
            "fotolar": fotolar,
            "_yazi": yazi,
        }
    for i in ilanlar.values():
        i.pop("_yazi", None)
    return list(ilanlar.values())


def eposta_ara(ayar, db, log):
    adres = str(ayar.get("eposta_adres", "")).strip()
    sifre = str(ayar.get("eposta_uygulama_sifresi", "")).replace(" ", "").strip()
    if not adres or not sifre:
        return []

    db.execute("CREATE TABLE IF NOT EXISTS eposta_islenen (mesaj_id TEXT PRIMARY KEY, tarih TEXT)")
    imap = imaplib.IMAP4_SSL("imap.gmail.com", 993, timeout=60)
    try:
        imap.login(adres, sifre)
    except imaplib.IMAP4.error as e:
        raise ConnectionError(f"Gmail girisi basarisiz (uygulama sifresini kontrol et): {e}")
    try:
        imap.select("INBOX", readonly=True)   # okundu isaretini degistirme
        tarih = (datetime.now() - timedelta(days=2)).strftime("%d-%b-%Y")
        ilanlar = []
        for parca, kaynak in GONDERENLER.items():
            durum, veri = imap.search(None, "SINCE", tarih, "FROM", parca)
            if durum != "OK":
                continue
            for num in veri[0].split()[-50:]:
                durum, ham = imap.fetch(num, "(BODY.PEEK[])")
                if durum != "OK" or not ham or not isinstance(ham[0], tuple):
                    continue
                mesaj = email.message_from_bytes(ham[0][1])
                mid = mesaj.get("Message-ID") or hashlib.sha1(ham[0][1][:2000]).hexdigest()
                if db.execute("SELECT 1 FROM eposta_islenen WHERE mesaj_id=?", (mid,)).fetchone():
                    continue
                konu = _baslik_coz(mesaj.get("Subject"))
                html, duz = _govde_html(mesaj)
                bulunan = ilanlari_cikar(html, kaynak) if html else []
                if not bulunan:
                    # bicimi ogrenmek icin ornek sakla (her kaynaktan bir tane)
                    ornek = KLASOR / f"debug_eposta_{kaynak.split()[0].lower()}.html"
                    if not ornek.exists():
                        ornek.write_text(html or duz, encoding="utf-8")
                    log(f"e-posta: '{konu[:60]}' icinde ilan linki bulunamadi, ornek kaydedildi")
                else:
                    log(f"e-posta: '{konu[:60]}' -> {len(bulunan)} ilan")
                ilanlar.extend(bulunan)
                db.execute("INSERT OR IGNORE INTO eposta_islenen VALUES (?, ?)",
                           (mid, datetime.now().isoformat(timespec="seconds")))
        db.commit()
        return ilanlar
    finally:
        try:
            imap.logout()
        except Exception:
            pass
