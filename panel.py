# -*- coding: utf-8 -*-
"""
Ayar paneli: filtreleri tarayicidan (bilgisayar ya da telefon) degistirmek icin.

Sunucuda: bot calisirken panel de calisir. Telegram'a /panel yazinca bot sana tek kullanimlik
bir giris linki gonderir. Linke dokununca panel acilir ve o cihazda 30 gun girisli kalir.
Panel internete sadece HTTPS ile (Caddy uzerinden) acilir, kendisi sadece sunucunun icinden dinler.

Bilgisayarda: 5_ayarlar_paneli.bat sunucudaki paneli tarayicida acar.
Sunucu yoksa (config.json'da sunucu_adresi yoksa) eskisi gibi bu bilgisayarda yerel panel acar.

Kaydettigin ayarlari bot bir sonraki turda kendiliginden kullanir.
Telegram token, chat id ve sifrelere panel dokunmaz.
"""
import hashlib
import json
import secrets
import sys
import threading
import time
import webbrowser
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

KLASOR = Path(__file__).resolve().parent
AYAR_DOSYASI = KLASOR / "config.json"
OTURUM_DOSYASI = KLASOR / "panel_oturumlar.json"
PORT = 8765

GIRIS_LINKI_OMRU = 10 * 60          # Telegram'daki link 10 dakika gecerli, tek kullanimlik
OTURUM_OMRU = 30 * 24 * 3600        # girdikten sonra o cihazda 30 gun acik kalir
CEREZ = "panel_oturum"

# Panelin degistirebilecegi alanlar ve tipleri. Token, chat id ve sifreler burada YOK, bilerek.
ALANLAR = {
    "min_fiyat": int, "max_fiyat": int, "min_yil": int, "max_mil": int,
    "kontrol_araligi_dakika": int, "durum_raporu_saat": int,
    "sadece_sahibinden": bool, "sadece_temiz_title": bool, "dealer_fiyat_ele": bool,
    "craigslist_bolgeleri": list,
    "craigslist_aktif": bool, "offerup_aktif": bool, "offerup_sehir": str, "offerup_yaricap_mil": int,
    "unclehenrys_aktif": bool, "ihale_aktif": bool, "kredibirligi_aktif": bool,
    "eposta_aktif": bool, "ebay_aktif": bool,
    "aranan_modeller": list,
    "elenecek_kelimeler": list, "sari_bayrak_kelimeler": list,
    "artı_kelimeler": list, "curbstoner_kelimeler": list,
    "ai_aktif": bool, "ai_min_puan": int, "kural_min_puan": int, "hedef_net_kar": int, "tamir_tamponu": int,
    "foto_kontrol_sayisi": int, "claude_model": str,
}

VARSAYILAN = {
    "craigslist_aktif": True, "offerup_aktif": True, "offerup_sehir": "portland-me", "offerup_yaricap_mil": 200,
    "unclehenrys_aktif": False, "ihale_aktif": False, "kredibirligi_aktif": False,
    "eposta_aktif": False, "ebay_aktif": False, "dealer_fiyat_ele": True,
    "sari_bayrak_kelimeler": [], "aranan_modeller": [],
    "ai_aktif": False, "ai_min_puan": 6, "kural_min_puan": 5, "hedef_net_kar": 1000, "tamir_tamponu": 300,
    "foto_kontrol_sayisi": 4, "claude_model": "claude-opus-5-5", "durum_raporu_saat": 6,
}

_kilit = threading.Lock()


def oku():
    with open(AYAR_DOSYASI, encoding="utf-8-sig") as f:
        ayar = json.load(f)
    for k, v in VARSAYILAN.items():
        ayar.setdefault(k, v)
    return ayar


def yaz(ayar):
    with _kilit:
        gecici = AYAR_DOSYASI.with_suffix(".json.tmp")
        gecici.write_text(json.dumps(ayar, ensure_ascii=False, indent=2), encoding="utf-8")
        gecici.replace(AYAR_DOSYASI)   # yarim yazilmis dosya kalmasin


def gelen_ayari_uygula(gelen):
    ayar = oku()
    hatalar = []
    for k, tip in ALANLAR.items():
        if k not in gelen:
            continue
        v = gelen[k]
        try:
            if tip is int:
                v = int(str(v).replace(",", "").strip())
            elif tip is bool:
                v = v if isinstance(v, bool) else str(v).lower() in ("1", "true", "evet", "on")
            elif tip is list:
                if isinstance(v, str):
                    v = [s.strip() for s in v.replace(",", "\n").splitlines()]
                v = [s for s in (str(x).strip() for x in v) if s]
                v = list(dict.fromkeys(v))
            else:
                v = str(v).strip()
        except ValueError:
            hatalar.append(f"{k} sayi olmali")
            continue
        ayar[k] = v
    # API anahtari: sadece yeni bir sey yazildiysa degistir, bos birakildiysa eskisi kalsin
    anahtar = str(gelen.get("anthropic_api_key", "")).strip()
    if anahtar:
        ayar["anthropic_api_key"] = anahtar
    if gelen.get("anthropic_api_key_sil"):
        ayar["anthropic_api_key"] = ""
    if ayar["min_fiyat"] > ayar["max_fiyat"]:
        hatalar.append("En dusuk fiyat en yuksekten buyuk olamaz")
    if ayar["kontrol_araligi_dakika"] < 2:
        hatalar.append("Kontrol araligi en az 2 dakika olmali (siteleri yormayalim)")
    for k in ("kural_min_puan", "ai_min_puan"):
        if not 1 <= ayar.get(k, 5) <= 10:
            hatalar.append("Puan 1 ile 10 arasinda olmali")
            break
    return ayar, hatalar


def disari_ver(ayar):
    """Tarayiciya gidecek ayarlar: token, sifreler ve API anahtari gizli."""
    d = {k: ayar.get(k) for k in ALANLAR}
    d["api_key_var"] = bool(str(ayar.get("anthropic_api_key", "")).strip())
    d["eposta_ayarli"] = bool(str(ayar.get("eposta_uygulama_sifresi", "")).strip())
    d["ebay_ayarli"] = bool(str(ayar.get("ebay_app_id", "")).strip())
    return d


# ---------------------------------------------------------------- giris (sadece sunucuda)

_giris_linkleri = {}   # sha256(token) -> son gecerlilik zamani (bellekte, tek kullanimlik)


def _ozet_al(s):
    return hashlib.sha256(s.encode()).hexdigest()


def _oturumlar():
    try:
        return json.loads(OTURUM_DOSYASI.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _oturumlari_yaz(d):
    simdi = time.time()
    d = {k: v for k, v in d.items() if v > simdi}
    gecici = OTURUM_DOSYASI.with_suffix(".tmp")
    gecici.write_text(json.dumps(d), encoding="utf-8")
    gecici.replace(OTURUM_DOSYASI)


def panel_adresi(ayar):
    adres = str(ayar.get("panel_adres", "")).strip().rstrip("/")
    if adres:
        return adres
    ip = str(ayar.get("sunucu_adresi", "")).strip()
    return f"https://{ip.replace('.', '-')}.sslip.io" if ip else ""


def giris_linki_uret(ayar):
    """Telegram /panel komutu icin tek kullanimlik giris linki. Panel kurulu degilse None."""
    adres = str(ayar.get("panel_adres", "")).strip().rstrip("/")
    if not adres:
        return None
    token = secrets.token_urlsafe(32)
    simdi = time.time()
    for k in [k for k, v in _giris_linkleri.items() if v < simdi]:
        del _giris_linkleri[k]
    _giris_linkleri[_ozet_al(token)] = simdi + GIRIS_LINKI_OMRU
    return f"{adres}/giris?t={token}"


def tum_oturumlari_kapat():
    _oturumlari_yaz({})


SAYFA = r"""<!DOCTYPE html>
<html lang="tr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Araba botu ayarlari</title>
<style>
  :root { --bg:#f6f7f9; --kart:#fff; --yazi:#1d2330; --soluk:#667085; --cizgi:#e3e6eb; --ana:#1f6feb; --ana-acik:#e8f0fe; --iyi:#1a7f37; --kotu:#cf222e; }
  @media (prefers-color-scheme: dark) { :root { --bg:#0f1218; --kart:#171b23; --yazi:#e6e9ef; --soluk:#98a2b3; --cizgi:#2a303c; --ana:#4c8dff; --ana-acik:#1c2a44; --iyi:#3fb950; --kotu:#f85149; } }
  * { box-sizing:border-box; }
  body { margin:0; font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif; background:var(--bg); color:var(--yazi); }
  main { max-width:860px; margin:0 auto; padding:20px 14px 120px; }
  h1 { font-size:22px; margin:0 0 4px; }
  .alt { color:var(--soluk); margin:0 0 18px; }
  section { background:var(--kart); border:1px solid var(--cizgi); border-radius:10px; padding:16px; margin-bottom:14px; }
  h2 { font-size:16px; margin:0 0 12px; }
  .izgara { display:grid; grid-template-columns:repeat(auto-fill,minmax(140px,1fr)); gap:12px; }
  label { display:block; font-size:13px; color:var(--soluk); margin-bottom:4px; }
  input[type=number], input[type=text], input[type=password], input[type=search], textarea {
    width:100%; padding:9px 10px; border:1px solid var(--cizgi); border-radius:6px; background:var(--bg); color:var(--yazi); font:inherit; font-size:16px; }
  textarea { min-height:110px; resize:vertical; }
  .tik { display:flex; align-items:center; gap:10px; margin:8px 0; color:var(--yazi); font-size:15px; }
  .tik input { width:20px; height:20px; flex:none; }
  .tik small { color:var(--soluk); }
  .not { font-size:13px; color:var(--soluk); margin:6px 0 0; }
  .bolgeler { display:flex; flex-wrap:wrap; gap:0 18px; }
  .secili { display:flex; flex-wrap:wrap; gap:6px; min-height:34px; padding:6px; border:1px dashed var(--cizgi); border-radius:8px; margin-bottom:10px; }
  .secili .bos { color:var(--soluk); font-size:14px; padding:3px 4px; }
  .cip { display:inline-flex; align-items:center; gap:6px; padding:4px 10px; border-radius:999px; border:1px solid var(--cizgi); background:var(--bg); font-size:14px; cursor:pointer; user-select:none; }
  .cip.on { background:var(--ana); border-color:var(--ana); color:#fff; }
  .secili .cip { background:var(--ana-acik); border-color:var(--ana); color:var(--yazi); }
  .secili .cip b { font-weight:400; opacity:.7; }
  .marka { border-top:1px solid var(--cizgi); padding:8px 0; }
  .marka-bas { display:flex; align-items:center; gap:10px; cursor:pointer; }
  .marka-bas .ok { margin-left:auto; color:var(--soluk); font-size:13px; }
  .modeller { display:none; flex-wrap:wrap; gap:6px; padding:8px 0 4px; }
  .marka.acik .modeller { display:flex; }
  .ekle { display:flex; gap:8px; margin-top:10px; }
  .ekle input { flex:1; }
  .alt-cubuk { position:fixed; left:0; right:0; bottom:0; background:var(--kart); border-top:1px solid var(--cizgi); padding:10px 14px; }
  .alt-cubuk div { max-width:860px; margin:0 auto; display:flex; align-items:center; gap:12px; }
  button { background:var(--ana); color:#fff; border:0; border-radius:8px; padding:10px 20px; font:600 15px system-ui,sans-serif; cursor:pointer; }
  button.ikincil { background:transparent; color:var(--ana); border:1px solid var(--cizgi); font-weight:500; }
  #durum { font-size:14px; }
  .iyi { color:var(--iyi); } .kotu { color:var(--kotu); }
  #cikis { margin-left:auto; }
</style></head>
<body><main>
<h1>Araba botu ayarlari</h1>
<p class="alt">Kaydettigin ayarlar botun bir sonraki turunda devreye girer.</p>

<section><h2>Marka ve model</h2>
  <p class="not" style="margin-top:0">Secili olanlar asagida. Hic secim yoksa butun markalar gelir. Markanin kutusunu isaretlersen o markanin her modeli gelir, sadece bazi modellerini istiyorsan markaya dokunup modelleri sec.</p>
  <div class="secili" id="secili"></div>
  <input type="search" id="ara" placeholder="Marka ya da model ara (ornek: corolla)">
  <div id="katalog" style="margin-top:8px"></div>
  <div class="ekle"><input type="text" id="ozel" placeholder="Listede yoksa yaz (ornek: crown victoria)"><button class="ikincil" id="ozel_ekle" type="button">Ekle</button></div>
  <p class="not"><a href="#" id="hepsini_temizle">Secimi temizle (butun markalar gelsin)</a></p>
</section>

<section><h2>Fiyat, yil, mil</h2>
  <div class="izgara">
    <div><label>En dusuk fiyat ($)</label><input type="number" inputmode="numeric" id="min_fiyat"></div>
    <div><label>En yuksek fiyat ($)</label><input type="number" inputmode="numeric" id="max_fiyat"></div>
    <div><label>En eski model yili</label><input type="number" inputmode="numeric" id="min_yil"></div>
    <div><label>En fazla mil</label><input type="number" inputmode="numeric" id="max_mil"></div>
  </div>
  <label class="tik"><input type="checkbox" id="sadece_sahibinden"> Sadece sahibinden</label>
  <label class="tik"><input type="checkbox" id="sadece_temiz_title"> Sadece temiz title <small>(Craigslist)</small></label>
  <label class="tik"><input type="checkbox" id="dealer_fiyat_ele"> Bayi tipi fiyatlari ele <small>(4995, 2999 gibi)</small></label>
</section>

<section><h2>Kaynaklar</h2>
  <label class="tik"><input type="checkbox" id="craigslist_aktif"> Craigslist</label>
  <div class="bolgeler" id="bolgeler"></div>
  <input type="text" id="ek_bolge" placeholder="Ek Craigslist bolgeleri, virgulle (ornek: albany)">
  <div style="height:10px"></div>
  <label class="tik"><input type="checkbox" id="offerup_aktif"> OfferUp <small>(ev bilgisayarinda calisir)</small></label>
  <div class="izgara">
    <div><label>OfferUp merkez sehir</label><input type="text" id="offerup_sehir"></div>
    <div><label>OfferUp yaricap (mil)</label><input type="number" inputmode="numeric" id="offerup_yaricap_mil"></div>
  </div>
  <label class="tik"><input type="checkbox" id="unclehenrys_aktif"> Uncle Henry's</label>
  <label class="tik"><input type="checkbox" id="ihale_aktif"> Devlet ihaleleri <small>(Public Surplus, Municibid, GovDeals)</small></label>
  <label class="tik"><input type="checkbox" id="kredibirligi_aktif"> Kredi birligi ilanlari <small>(Coast CCU, Acadia)</small></label>
  <label class="tik"><input type="checkbox" id="eposta_aktif"> E-posta uyarilari <small id="eposta_not"></small></label>
  <label class="tik"><input type="checkbox" id="ebay_aktif"> eBay Motors <small id="ebay_not"></small></label>
</section>

<section><h2>Puanlama ve zamanlama</h2>
  <div class="izgara">
    <div><label>En az puan (1-10)</label><input type="number" inputmode="numeric" id="kural_min_puan" min="1" max="10"></div>
    <div><label>Kac dakikada bir baksin</label><input type="number" inputmode="numeric" id="kontrol_araligi_dakika" min="2"></div>
    <div><label>"Calisiyorum" mesaji (saat, 0 = kapali)</label><input type="number" inputmode="numeric" id="durum_raporu_saat" min="0"></div>
  </div>
  <p class="not">Bot aciklamayi okuyup 1-10 puan verir. Bu puanin altindakiler gelmez. Aciklamasi okunamayan ilanlar (OfferUp) puana takilmaz.</p>
</section>

<section><h2>Kelimeler</h2>
  <p class="not" style="margin-top:0">Her satira bir tane yaz. Ilan basliginda ve aciklamasinda aranir. "no rust", "rust free" gibi olumsuz kullanimlar eleme sebebi sayilmaz.</p>
  <div class="izgara" style="grid-template-columns:repeat(auto-fill,minmax(240px,1fr))">
    <div><label>Gorurse direkt elesin</label><textarea id="elenecek_kelimeler"></textarea></div>
    <div><label>Elemesin ama uyarsin</label><textarea id="sari_bayrak_kelimeler"></textarea></div>
    <div><label>Arti puan</label><textarea id="artı_kelimeler"></textarea></div>
    <div><label>Curbstoner suphesi</label><textarea id="curbstoner_kelimeler"></textarea></div>
  </div>
</section>

<section><h2>Yapay zeka degerlendirmesi (API kredisi ister)</h2>
  <label class="tik"><input type="checkbox" id="ai_aktif"> Ilani yapay zeka okusun, sadece begendiklerini gondersin</label>
  <div class="izgara">
    <div><label>En az puan (1-10)</label><input type="number" inputmode="numeric" id="ai_min_puan" min="1" max="10"></div>
    <div><label>Hedef net kar ($)</label><input type="number" inputmode="numeric" id="hedef_net_kar"></div>
    <div><label>Tamir tamponu ($)</label><input type="number" inputmode="numeric" id="tamir_tamponu"></div>
    <div><label>Ilan basina fotograf</label><input type="number" inputmode="numeric" id="foto_kontrol_sayisi" min="1" max="8"></div>
    <div><label>Claude modeli</label><input type="text" id="claude_model"></div>
  </div>
  <label style="margin-top:12px">Anthropic API anahtari</label><input type="password" id="anthropic_api_key" autocomplete="off">
  <p class="not" id="api_durum"></p>
</section>
</main>

<div class="alt-cubuk"><div><button id="kaydet">Kaydet</button><span id="durum"></span><button class="ikincil" id="cikis" type="button" hidden>Cikis</button></div></div>

<script>
const KATALOG = {
  "Toyota": ["Corolla","Camry","Prius","RAV4","Sienna","Matrix","Highlander","Tacoma","Avalon","Yaris","Solara","4Runner","Tundra","Venza"],
  "Honda": ["Civic","Accord","CR-V","Fit","Odyssey","Element","Pilot","Insight","HR-V"],
  "Nissan": ["Altima","Sentra","Versa","Maxima","Rogue","Murano","Frontier","Xterra","Pathfinder","Cube","Leaf"],
  "Hyundai": ["Elantra","Sonata","Accent","Santa Fe","Tucson","Azera"],
  "Kia": ["Forte","Optima","Soul","Rio","Sorento","Sportage","Sedona"],
  "Mazda": ["Mazda3","Mazda6","CX-5","CX-7","Tribute","Protege","MX-5"],
  "Subaru": ["Forester","Outback","Impreza","Legacy","Crosstrek"],
  "Ford": ["Focus","Fusion","Escape","Ranger","Taurus","Crown Victoria","F-150","Explorer","Edge","Five Hundred"],
  "Chevrolet": ["Malibu","Impala","Cruze","Cobalt","Equinox","Silverado","S-10","Trailblazer","Sonic","Aveo","HHR","Colorado"],
  "Buick": ["LeSabre","Century","LaCrosse","Lucerne","Park Avenue","Regal"],
  "Mercury": ["Grand Marquis","Sable","Mariner","Milan"],
  "Lexus": ["ES 300","ES 330","ES 350","RX 300","RX 330","RX 350","IS 250","GS 300"],
  "Acura": ["TSX","TL","MDX","RDX","RSX"],
  "Jeep": ["Cherokee","Grand Cherokee","Liberty","Wrangler","Patriot","Compass"],
  "Dodge": ["Grand Caravan","Caravan","Dakota","Avenger","Charger","Journey"],
  "Chrysler": ["Town & Country","Pacifica","300","Sebring","PT Cruiser"],
  "Volkswagen": ["Jetta","Golf","Passat","Beetle","Tiguan"],
  "Scion": ["xB","xA","tC","xD"],
  "Pontiac": ["Vibe","G6","Grand Prix","Montana"],
  "Mitsubishi": ["Lancer","Outlander","Galant","Eclipse"],
  "Saturn": ["Ion","Vue","Aura"],
  "GMC": ["Sierra","Canyon","Envoy","Acadia"],
  "Volvo": ["S60","S40","V70","XC70","XC90"],
  "BMW": ["3 Series","5 Series","X3","X5"],
  "Mercedes-Benz": ["C-Class","E-Class"],
  "Infiniti": ["G35","G37","FX35","I35"],
  "Cadillac": ["DeVille","DTS","CTS","SRX"],
  "Lincoln": ["Town Car","MKZ"]
};
// markalarin ilanlarda gecen diger yazilislari (hepsi ayni anda listeye eklenir)
const TAKMA = {"chevrolet":["chevy"], "volkswagen":["vw"], "mercedes-benz":["mercedes"]};

const BOLGELER = [["maine","Maine"],["nh","New Hampshire"],["boston","Boston"],["worcester","Worcester"],
  ["vermont","Vermont"],["westernmass","Western Mass"],["southcoast","South Coast MA"],["capecod","Cape Cod"],
  ["providence","Rhode Island"],["hartford","Hartford"],["newhaven","New Haven"],["newlondon","Eastern CT"]];
const SAYI = ["min_fiyat","max_fiyat","min_yil","max_mil","kontrol_araligi_dakika","offerup_yaricap_mil","foto_kontrol_sayisi","durum_raporu_saat","ai_min_puan","hedef_net_kar","tamir_tamponu","kural_min_puan"];
const TIK = ["sadece_sahibinden","sadece_temiz_title","dealer_fiyat_ele","craigslist_aktif","offerup_aktif","unclehenrys_aktif","ihale_aktif","kredibirligi_aktif","eposta_aktif","ebay_aktif","ai_aktif"];
const LISTE = ["elenecek_kelimeler","sari_bayrak_kelimeler","artı_kelimeler","curbstoner_kelimeler"];
const YAZI = ["offerup_sehir","claude_model"];
const $ = id => document.getElementById(id);
const kucuk = s => s.toLowerCase();
let secim = [];   // aranan_modeller, kucuk harf

function markaSecili(m) { return secim.includes(kucuk(m)); }
function modelSecili(md) { return secim.includes(kucuk(md)); }
function ekle(...k) { k.map(kucuk).forEach(x => { if (!secim.includes(x)) secim.push(x); }); ciz(); }
function cikar(...k) { const s = new Set(k.map(kucuk)); secim = secim.filter(x => !s.has(x)); ciz(); }
function markaDegistir(m) {
  const takma = TAKMA[kucuk(m)] || [];
  if (markaSecili(m)) cikar(m, ...takma);
  else { cikar(...KATALOG[m]); ekle(m, ...takma); }   // marka secilince modelleri ayrica gerekmez
}
function modelDegistir(m, md) {
  if (modelSecili(md)) return cikar(md);
  if (markaSecili(m)) cikar(m, ...(TAKMA[kucuk(m)] || []));   // markanin tamami yerine sadece bu model
  ekle(md);
}

function ciz() {
  const kutu = $("secili"); kutu.innerHTML = "";
  if (!secim.length) kutu.innerHTML = '<span class="bos">Hic secim yok: butun markalar gelir</span>';
  secim.forEach(x => {
    const c = document.createElement("span"); c.className = "cip";
    c.innerHTML = `${x.replace(/</g,"&lt;")} <b>✕</b>`;
    c.onclick = () => cikar(x); kutu.appendChild(c);
  });
  const q = kucuk($("ara").value.trim());
  const kat = $("katalog"); const acik = new Set([...kat.querySelectorAll(".marka.acik")].map(e => e.dataset.m));
  kat.innerHTML = "";
  Object.entries(KATALOG).forEach(([m, modeller]) => {
    const uyan = q ? modeller.filter(md => kucuk(md).includes(q)) : modeller;
    if (q && !kucuk(m).includes(q) && !uyan.length) return;
    const d = document.createElement("div"); d.className = "marka"; d.dataset.m = m;
    if (acik.has(m) || (q && uyan.length)) d.classList.add("acik");
    const kac = modeller.filter(modelSecili).length;
    d.innerHTML = `<div class="marka-bas"><input type="checkbox" ${markaSecili(m) ? "checked" : ""} aria-label="${m} tum modeller">
      <span>${m}</span><span class="ok">${markaSecili(m) ? "tum modeller" : kac ? kac + " model" : ""} ▾</span></div><div class="modeller"></div>`;
    d.querySelector("input").onclick = e => { e.stopPropagation(); markaDegistir(m); };
    d.querySelector(".marka-bas").onclick = () => d.classList.toggle("acik");
    const md = d.querySelector(".modeller");
    (q && !kucuk(m).includes(q) ? uyan : modeller).forEach(x => {
      const c = document.createElement("span"); c.className = "cip" + (modelSecili(x) ? " on" : ""); c.textContent = x;
      c.onclick = () => modelDegistir(m, x); md.appendChild(c);
    });
    kat.appendChild(d);
  });
}
$("ara").oninput = ciz;
$("ozel_ekle").onclick = () => { const v = $("ozel").value.trim(); if (v) { ekle(v); $("ozel").value = ""; } };
$("ozel").onkeydown = e => { if (e.key === "Enter") { e.preventDefault(); $("ozel_ekle").click(); } };
$("hepsini_temizle").onclick = e => { e.preventDefault(); secim = []; ciz(); };

async function yukle() {
  const r = await fetch("ayarlar");
  if (r.status === 401) { location.href = "giris"; return; }
  const a = await r.json();
  SAYI.forEach(k => $(k).value = a[k] ?? "");
  TIK.forEach(k => $(k).checked = !!a[k]);
  LISTE.forEach(k => $(k).value = (a[k] || []).join("\n"));
  YAZI.forEach(k => $(k).value = a[k] ?? "");
  secim = (a.aranan_modeller || []).map(kucuk); ciz();
  const secili = new Set(a.craigslist_bolgeleri || []);
  const kutu = $("bolgeler"); kutu.innerHTML = "";
  BOLGELER.forEach(([k, ad]) => {
    const l = document.createElement("label"); l.className = "tik";
    l.innerHTML = `<input type="checkbox" value="${k}"> ${ad}`;
    l.firstChild.checked = secili.has(k); secili.delete(k); kutu.appendChild(l);
  });
  $("ek_bolge").value = [...secili].join(", ");
  $("anthropic_api_key").value = "";
  $("anthropic_api_key").placeholder = a.api_key_var ? "Kayitli (degistirmek icin yenisini yapistir)" : "sk-ant-...";
  $("api_durum").textContent = a.api_key_var ? "API anahtari kayitli." : "API anahtari yok, yapay zeka degerlendirmesi calismaz.";
  $("eposta_not").textContent = a.eposta_ayarli ? "" : "(Gmail sifresi girilmemis, calismaz)";
  $("ebay_not").textContent = a.ebay_ayarli ? "" : "(eBay anahtari girilmemis, calismaz)";
  $("cikis").hidden = !a.uzak;
}

$("kaydet").onclick = async () => {
  const g = {};
  SAYI.forEach(k => g[k] = $(k).value);
  TIK.forEach(k => g[k] = $(k).checked);
  LISTE.forEach(k => g[k] = $(k).value);
  YAZI.forEach(k => g[k] = $(k).value);
  g.aranan_modeller = secim;
  g.craigslist_bolgeleri = [...document.querySelectorAll("#bolgeler input:checked")].map(i => i.value)
    .concat($("ek_bolge").value.split(",").map(s => s.trim().toLowerCase()).filter(Boolean));
  g.anthropic_api_key = $("anthropic_api_key").value;
  const d = $("durum"); d.className = ""; d.textContent = "Kaydediliyor...";
  try {
    const cevap = await fetch("kaydet", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(g)});
    if (cevap.status === 401) { d.className = "kotu"; d.textContent = "Oturum bitmis. Telegram'a /panel yaz, gelen linke dokun."; return; }
    const r = await cevap.json();
    if (r.ok) { d.className = "iyi"; d.textContent = "Kaydedildi. Bir sonraki turda devreye girer."; yukle(); }
    else { d.className = "kotu"; d.textContent = r.hatalar.join(". "); }
  } catch (e) { d.className = "kotu"; d.textContent = "Panele ulasilamadi. Internetini ya da botu kontrol et."; }
};
$("cikis").onclick = async () => { await fetch("cikis", {method:"POST"}); location.href = "giris"; };
yukle();
</script></body></html>"""

GIRIS_SAYFASI = """<!DOCTYPE html><html lang="tr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Araba botu</title>
<style>body{font:16px/1.5 system-ui,sans-serif;max-width:480px;margin:60px auto;padding:0 18px;color:#1d2330}
@media (prefers-color-scheme: dark){body{background:#0f1218;color:#e6e9ef}}</style></head>
<body><h1 style="font-size:22px">Araba botu paneli</h1><p>{mesaj}</p></body></html>"""


class Isleyici(BaseHTTPRequestHandler):
    uzak = False          # sunucuda True: her istek giris ister
    izinli_koken = ()     # kaydet isteginin gelebilecegi adresler

    def _gonder(self, kod, govde, tip="application/json; charset=utf-8", basliklar=()):
        veri = govde.encode("utf-8")
        self.send_response(kod)
        self.send_header("Content-Type", tip)
        self.send_header("Content-Length", str(len(veri)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        # "no-referrer" tarayicinin Origin basligini "null" yapiyor, giris reddediliyordu
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in basliklar:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(veri)

    def _giris_sayfasi(self, kod, mesaj, basliklar=()):
        self._gonder(kod, GIRIS_SAYFASI.replace("{mesaj}", mesaj), "text/html; charset=utf-8", basliklar)

    def _oturum_gecerli(self):
        if not self.uzak:
            return True
        c = SimpleCookie(self.headers.get("Cookie", ""))
        if CEREZ not in c:
            return False
        bitis = _oturumlar().get(_ozet_al(c[CEREZ].value))
        return bool(bitis and bitis > time.time())

    def do_GET(self):
        yol = urlparse(self.path)
        if yol.path == "/giris":
            # link onizleme botlari linki acinca token harcanmasin diye giris bir dugmeyle (POST) yapilir
            token = parse_qs(yol.query).get("t", [""])[0]
            if not self.uzak:
                return self._gonder(302, "", basliklar=[("Location", "/")])
            if not token:
                return self._giris_sayfasi(200, "Girmek icin Telegram'da bota <b>/panel</b> yaz ve gelen linke dokun.")
            guvenli = "".join(ch for ch in token if ch.isalnum() or ch in "-_")
            return self._giris_sayfasi(200, f'''<form method="post" action="/giris">
                <input type="hidden" name="t" value="{guvenli}">
                <button style="font:600 17px system-ui;padding:12px 28px;border:0;border-radius:8px;background:#1f6feb;color:#fff">Panele gir</button></form>''')
        if not self._oturum_gecerli():
            if yol.path == "/ayarlar":
                return self._gonder(401, "{}")
            return self._giris_sayfasi(401, "Girmek icin Telegram'da bota <b>/panel</b> yaz ve gelen linke dokun.")
        if yol.path in ("/", "/index.html"):
            self._gonder(200, SAYFA, "text/html; charset=utf-8")
        elif yol.path == "/ayarlar":
            d = disari_ver(oku())
            d["uzak"] = self.uzak
            self._gonder(200, json.dumps(d, ensure_ascii=False))
        else:
            self._gonder(404, "{}")

    def _giris(self, token):
        if not self.uzak:
            return self._gonder(302, "", basliklar=[("Location", "/")])
        bitis = _giris_linkleri.pop(_ozet_al(token), None) if token else None
        if not bitis or bitis < time.time():
            return self._giris_sayfasi(
                403, "Bu link gecersiz ya da suresi dolmus (linkler 10 dakika gecerli ve tek kullanimlik). "
                     "Telegram'da bota <b>/panel</b> yazip yenisini al.")
        oturum = secrets.token_urlsafe(32)
        with _kilit:
            d = _oturumlar()
            d[_ozet_al(oturum)] = time.time() + OTURUM_OMRU
            _oturumlari_yaz(d)
        cerez = f"{CEREZ}={oturum}; Path=/; Max-Age={OTURUM_OMRU}; HttpOnly; Secure; SameSite=Strict"
        # linkteki token adres cubugunda kalmasin diye ana sayfaya yonlendir
        self._gonder(302, "", basliklar=[("Set-Cookie", cerez), ("Location", "/")])

    def do_POST(self):
        yol = urlparse(self.path).path
        # baska bir sitenin tarayicin uzerinden ayar degistirmesini engelle
        koken = self.headers.get("Origin")
        if koken and koken not in self.izinli_koken:
            if yol == "/giris":
                return self._giris_sayfasi(403, "Giris reddedildi. Telegram'da bota <b>/panel</b> yazip yeni linkle tekrar dene.")
            return self._gonder(403, json.dumps({"ok": False, "hatalar": ["izin yok"]}))
        if yol == "/giris" and self.uzak:
            uzunluk = min(int(self.headers.get("Content-Length", 0) or 0), 2000)
            token = parse_qs(self.rfile.read(uzunluk).decode("utf-8", "ignore")).get("t", [""])[0]
            return self._giris(token)
        if not self._oturum_gecerli():
            return self._gonder(401, json.dumps({"ok": False, "hatalar": ["giris gerekli"]}))
        if yol == "/cikis":
            c = SimpleCookie(self.headers.get("Cookie", ""))
            if CEREZ in c:
                with _kilit:
                    d = _oturumlar()
                    d.pop(_ozet_al(c[CEREZ].value), None)
                    _oturumlari_yaz(d)
            return self._gonder(200, "{}", basliklar=[("Set-Cookie", f"{CEREZ}=; Path=/; Max-Age=0; Secure; HttpOnly")])
        if yol != "/kaydet":
            return self._gonder(404, "{}")
        try:
            uzunluk = int(self.headers.get("Content-Length", 0))
            if uzunluk > 200_000:
                return self._gonder(413, "{}")
            gelen = json.loads(self.rfile.read(uzunluk) or b"{}")
            ayar, hatalar = gelen_ayari_uygula(gelen)
        except (ValueError, json.JSONDecodeError) as e:
            return self._gonder(400, json.dumps({"ok": False, "hatalar": [str(e)]}))
        if hatalar:
            return self._gonder(200, json.dumps({"ok": False, "hatalar": hatalar}, ensure_ascii=False))
        yaz(ayar)
        print("Ayarlar kaydedildi.", flush=True)
        self._gonder(200, json.dumps({"ok": True}))

    def log_message(self, *a):
        pass


def sunucuda_baslat(log=print):
    """Bot sunucudayken cagrilir: paneli sadece sunucunun icinden (127.0.0.1) acar.
    Disaridan erisim Caddy uzerinden HTTPS ile gelir (panel_kurulum.sh)."""
    ayar = oku()
    adres = str(ayar.get("panel_adres", "")).strip().rstrip("/")
    if not adres:
        log("Panel kurulu degil (config.json'da panel_adres yok). Kurmak icin: bash panel_kurulum.sh")
        return
    Isleyici.uzak = True
    Isleyici.izinli_koken = (adres,)
    try:
        sunucu = ThreadingHTTPServer(("127.0.0.1", PORT), Isleyici)
    except OSError as e:
        log(f"Panel baslatilamadi: {e}")
        return
    threading.Thread(target=sunucu.serve_forever, daemon=True).start()
    log(f"Ayar paneli acik: {adres} (giris icin Telegram'a /panel)")


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    uzak_adres = panel_adresi(oku()) if "--yerel" not in sys.argv else ""
    if uzak_adres:
        print(f"Ayarlar artik sunucuda: {uzak_adres}")
        print("Ilk kez aciyorsan ya da 'giris' sayfasi gelirse Telegram'da bota /panel yaz ve gelen linke tikla.")
        webbrowser.open(uzak_adres)
        return
    Isleyici.uzak = False
    Isleyici.izinli_koken = (f"http://localhost:{PORT}", f"http://127.0.0.1:{PORT}")
    sunucu = ThreadingHTTPServer(("127.0.0.1", PORT), Isleyici)
    adres = f"http://localhost:{PORT}"
    print(f"Ayar paneli acik: {adres}")
    print("Bu pencere acik kaldikca panel calisir. Isin bitince kapatabilirsin, bot etkilenmez.")
    if "--tarayici-acma" not in sys.argv:
        threading.Timer(0.8, lambda: webbrowser.open(adres)).start()
    sunucu.serve_forever()


if __name__ == "__main__":
    main()
