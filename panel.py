# -*- coding: utf-8 -*-
"""
Ayar paneli: filtreleri tarayicidan degistirmek icin.
5_ayarlar_paneli.bat ile acilir, tarayicida http://localhost:8765 adresini acar.
Kaydettigin ayarlari bot bir sonraki turda kendiliginden kullanir, botu yeniden baslatmana gerek yok.
Telegram token ve chat id'ye dokunmaz.
"""
import json
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

KLASOR = Path(__file__).resolve().parent
AYAR_DOSYASI = KLASOR / "config.json"
PORT = 8765

# Panelin degistirebilecegi alanlar ve tipleri. Token ve chat id burada YOK, bilerek.
ALANLAR = {
    "min_fiyat": int, "max_fiyat": int, "min_yil": int, "max_mil": int,
    "kontrol_araligi_dakika": int, "durum_raporu_saat": int,
    "sadece_sahibinden": bool, "sadece_temiz_title": bool,
    "craigslist_bolgeleri": list,
    "craigslist_aktif": bool, "unclehenrys_aktif": bool, "ihale_aktif": bool, "kredibirligi_aktif": bool, "dealer_fiyat_ele": bool, "offerup_aktif": bool, "offerup_sehir": str, "offerup_yaricap_mil": int,
    "aranan_modeller": list,
    "elenecek_kelimeler": list, "sari_bayrak_kelimeler": list,
    "artı_kelimeler": list, "curbstoner_kelimeler": list,
    "ai_aktif": bool, "ai_min_puan": int, "kural_min_puan": int, "hedef_net_kar": int, "tamir_tamponu": int, "foto_kontrol_sayisi": int,
    "claude_model": str, "eposta_aktif": bool, "ebay_aktif": bool,
}

VARSAYILAN = {
    "offerup_aktif": True, "offerup_sehir": "portland-me", "offerup_yaricap_mil": 200,
    "sari_bayrak_kelimeler": [], "aranan_modeller": [],
    "ai_aktif": False, "ai_min_puan": 6, "kural_min_puan": 5, "hedef_net_kar": 1000, "tamir_tamponu": 300, "foto_kontrol_sayisi": 4,
    "claude_model": "claude-opus-5-5", "durum_raporu_saat": 6,
}


def oku():
    with open(AYAR_DOSYASI, encoding="utf-8-sig") as f:
        ayar = json.load(f)
    for k, v in VARSAYILAN.items():
        ayar.setdefault(k, v)
    return ayar


def yaz(ayar):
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
                v = bool(v)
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
    return ayar, hatalar


def disari_ver(ayar):
    """Tarayiciya gidecek ayarlar: token ve API anahtari gizli."""
    d = {k: ayar.get(k) for k in ALANLAR}
    d["api_key_var"] = bool(str(ayar.get("anthropic_api_key", "")).strip())
    return d


SAYFA = r"""<!DOCTYPE html>
<html lang="tr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Araba botu ayarlari</title>
<style>
  :root { --bg:#f6f7f9; --kart:#fff; --yazi:#1d2330; --soluk:#667085; --cizgi:#e3e6eb; --ana:#1f6feb; --iyi:#1a7f37; --kotu:#cf222e; }
  @media (prefers-color-scheme: dark) { :root { --bg:#0f1218; --kart:#171b23; --yazi:#e6e9ef; --soluk:#98a2b3; --cizgi:#2a303c; --ana:#4c8dff; --iyi:#3fb950; --kotu:#f85149; } }
  * { box-sizing:border-box; }
  body { margin:0; font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif; background:var(--bg); color:var(--yazi); }
  main { max-width:860px; margin:0 auto; padding:24px 16px 120px; }
  h1 { font-size:22px; margin:0 0 4px; }
  .alt { color:var(--soluk); margin:0 0 20px; }
  section { background:var(--kart); border:1px solid var(--cizgi); border-radius:10px; padding:16px 18px; margin-bottom:16px; }
  h2 { font-size:16px; margin:0 0 12px; }
  .izgara { display:grid; grid-template-columns:repeat(auto-fill,minmax(180px,1fr)); gap:12px; }
  label { display:block; font-size:13px; color:var(--soluk); margin-bottom:4px; }
  input[type=number], input[type=text], input[type=password], textarea, select {
    width:100%; padding:8px 10px; border:1px solid var(--cizgi); border-radius:6px; background:var(--bg); color:var(--yazi); font:inherit; }
  textarea { min-height:110px; resize:vertical; font-size:14px; }
  .tik { display:flex; align-items:center; gap:8px; margin:6px 0; color:var(--yazi); font-size:15px; }
  .tik input { width:18px; height:18px; }
  .not { font-size:13px; color:var(--soluk); margin:6px 0 0; }
  .bolgeler { display:flex; flex-wrap:wrap; gap:6px 16px; }
  .alt-cubuk { position:fixed; left:0; right:0; bottom:0; background:var(--kart); border-top:1px solid var(--cizgi); padding:12px 16px; }
  .alt-cubuk div { max-width:860px; margin:0 auto; display:flex; align-items:center; gap:14px; }
  button { background:var(--ana); color:#fff; border:0; border-radius:8px; padding:10px 22px; font:600 15px system-ui,sans-serif; cursor:pointer; }
  #durum { font-size:14px; }
  .iyi { color:var(--iyi); } .kotu { color:var(--kotu); }
</style></head>
<body><main>
<h1>Araba botu ayarlari</h1>
<p class="alt">Kaydettigin ayarlar botun bir sonraki turunda devreye girer. Botu yeniden baslatmana gerek yok.</p>

<section><h2>Fiyat, yil, kilometre</h2>
  <div class="izgara">
    <div><label>En dusuk fiyat ($)</label><input type="number" id="min_fiyat"></div>
    <div><label>En yuksek fiyat ($)</label><input type="number" id="max_fiyat"></div>
    <div><label>En eski model yili</label><input type="number" id="min_yil"></div>
    <div><label>En fazla mil</label><input type="number" id="max_mil"></div>
    <div><label>Kac dakikada bir baksin</label><input type="number" id="kontrol_araligi_dakika" min="2"></div>
    <div><label>Kac saatte bir "calisiyorum" mesaji (0 = kapali)</label><input type="number" id="durum_raporu_saat" min="0"></div>
  </div>
  <label class="tik"><input type="checkbox" id="sadece_sahibinden"> Sadece sahibinden (bayi ilanlarini alma)</label>
  <label class="tik"><input type="checkbox" id="sadece_temiz_title"> Sadece temiz title (Craigslist)</label>
</section>

<section><h2>Nerede arasin</h2>
  <label>Craigslist bolgeleri</label>
  <div class="bolgeler" id="bolgeler"></div>
  <p class="not">Listede olmayan bir bolge icin asagiya Craigslist adindaki kisaltmayi yaz (ornek: <b>vermont</b>, <b>westernmass</b>).</p>
  <input type="text" id="ek_bolge" placeholder="Ek bolgeler, virgulle">
  <div style="height:12px"></div>
  <label class="tik"><input type="checkbox" id="offerup_aktif"> OfferUp'ta da ara</label>
  <div class="izgara">
    <div><label>OfferUp merkez sehir</label><input type="text" id="offerup_sehir"></div>
    <div><label>OfferUp yaricap (mil)</label><input type="number" id="offerup_yaricap_mil"></div>
  </div>
</section>

<section><h2>Model ve kelimeler</h2>
  <p class="not" style="margin-top:0">Her satira bir tane yaz. Kelimeler ilan basliginda ve aciklamasinda aranir.</p>
  <div class="izgara" style="grid-template-columns:repeat(auto-fill,minmax(250px,1fr))">
    <div><label>Sadece bu modeller (bos = hepsi)</label><textarea id="aranan_modeller" placeholder="civic&#10;corolla&#10;outback"></textarea></div>
    <div><label>Gorurse direkt elesin</label><textarea id="elenecek_kelimeler"></textarea></div>
    <div><label>Elemesin ama uyarsin (sari bayrak)</label><textarea id="sari_bayrak_kelimeler"></textarea></div>
    <div><label>Arti puan (mesajda gosterir)</label><textarea id="artı_kelimeler"></textarea></div>
    <div><label>Curbstoner suphesi</label><textarea id="curbstoner_kelimeler"></textarea></div>
  </div>
  <p class="not">"no rust", "rust free" gibi olumsuz kullanimlar eleme sebebi sayilmaz.</p>
</section>

<section><h2>Ucretsiz puanlama</h2>
  <p class="not" style="margin-top:0">Bot aciklamayi okuyup 1-10 puan verir (tek sahip, bakim kayitlari, motor/sanziman iyi, pas yok gibi isaretler arti; 'as is', ikaz lambasi, kacak, kisa aciklama eksi).</p>
  <div class="izgara"><div><label>En az puan (1-10)</label><input type="number" id="kural_min_puan" min="1" max="10"></div></div>
</section>

<section><h2>Yapay zeka degerlendirmesi (API kredisi ister)</h2>
  <label class="tik"><input type="checkbox" id="ai_aktif"> Ilani yapay zeka okusun (aciklama, fotograflar, galeri isareti), sadece begendiklerini gondersin</label>
  <div class="izgara">
    <div><label>En az puan (1-10)</label><input type="number" id="ai_min_puan" min="1" max="10"></div>
    <div><label>Hedef net kar ($)</label><input type="number" id="hedef_net_kar"></div>
    <div><label>Tamir tamponu ($)</label><input type="number" id="tamir_tamponu"></div>
  </div>
  <div class="izgara">
    <div><label>Ilan basina kac fotograf</label><input type="number" id="foto_kontrol_sayisi" min="1" max="8"></div>
    <div><label>Claude modeli</label><input type="text" id="claude_model"></div>
    <div style="grid-column:span 2"><label>Anthropic API anahtari</label><input type="password" id="anthropic_api_key" autocomplete="off"></div>
  </div>
  <p class="not" id="api_durum"></p>
  <p class="not">Sadece kelime filtresini gecen ilanlara bakar, yani her ilan icin degil. Anahtar bu bilgisayardaki config.json dosyasinda durur.</p>
</section>
</main>

<div class="alt-cubuk"><div><button id="kaydet">Kaydet</button><span id="durum"></span></div></div>

<script>
const BOLGELER = [["maine","Maine"],["nh","New Hampshire"],["boston","Boston"],["worcester","Worcester"],
  ["vermont","Vermont"],["westernmass","Western Mass"],["southcoast","South Coast MA"],["capecod","Cape Cod"],
  ["providence","Rhode Island"],["hartford","Hartford"],["newhaven","New Haven"],["newlondon","Eastern CT"]];
const SAYI = ["min_fiyat","max_fiyat","min_yil","max_mil","kontrol_araligi_dakika","offerup_yaricap_mil","foto_kontrol_sayisi","durum_raporu_saat","ai_min_puan","hedef_net_kar","tamir_tamponu","kural_min_puan"];
const TIK = ["sadece_sahibinden","sadece_temiz_title","offerup_aktif","ai_aktif"];
const LISTE = ["aranan_modeller","elenecek_kelimeler","sari_bayrak_kelimeler","artı_kelimeler","curbstoner_kelimeler"];
const YAZI = ["offerup_sehir","claude_model"];
const $ = id => document.getElementById(id);

async function yukle() {
  const a = await (await fetch("/ayarlar")).json();
  SAYI.forEach(k => $(k).value = a[k] ?? "");
  TIK.forEach(k => $(k).checked = !!a[k]);
  LISTE.forEach(k => $(k).value = (a[k] || []).join("\n"));
  YAZI.forEach(k => $(k).value = a[k] ?? "");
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
}

$("kaydet").onclick = async () => {
  const g = {};
  SAYI.forEach(k => g[k] = $(k).value);
  TIK.forEach(k => g[k] = $(k).checked);
  LISTE.forEach(k => g[k] = $(k).value);
  YAZI.forEach(k => g[k] = $(k).value);
  g.craigslist_bolgeleri = [...document.querySelectorAll("#bolgeler input:checked")].map(i => i.value)
    .concat($("ek_bolge").value.split(",").map(s => s.trim().toLowerCase()).filter(Boolean));
  g.anthropic_api_key = $("anthropic_api_key").value;
  const d = $("durum"); d.className = ""; d.textContent = "Kaydediliyor...";
  try {
    const r = await (await fetch("/kaydet", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(g)})).json();
    if (r.ok) { d.className = "iyi"; d.textContent = "Kaydedildi. Bot bir sonraki turda yeni ayarlari kullanacak."; yukle(); }
    else { d.className = "kotu"; d.textContent = r.hatalar.join(". "); }
  } catch (e) { d.className = "kotu"; d.textContent = "Panel kapanmis olabilir, 5_ayarlar_paneli.bat ile tekrar ac."; }
};
yukle();
</script></body></html>"""


class Isleyici(BaseHTTPRequestHandler):
    def _gonder(self, kod, govde, tip="application/json; charset=utf-8"):
        veri = govde.encode("utf-8")
        self.send_response(kod)
        self.send_header("Content-Type", tip)
        self.send_header("Content-Length", str(len(veri)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(veri)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            self._gonder(200, SAYFA, "text/html; charset=utf-8")
        elif self.path == "/ayarlar":
            self._gonder(200, json.dumps(disari_ver(oku()), ensure_ascii=False))
        else:
            self._gonder(404, "{}")

    def do_POST(self):
        if self.path != "/kaydet":
            return self._gonder(404, "{}")
        # baska bir sitenin tarayicin uzerinden ayar degistirmesini engelle
        koken = self.headers.get("Origin")
        if koken and koken not in (f"http://localhost:{PORT}", f"http://127.0.0.1:{PORT}"):
            return self._gonder(403, json.dumps({"ok": False, "hatalar": ["izin yok"]}))
        try:
            uzunluk = int(self.headers.get("Content-Length", 0))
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


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    sunucu = ThreadingHTTPServer(("127.0.0.1", PORT), Isleyici)
    adres = f"http://localhost:{PORT}"
    print(f"Ayar paneli acik: {adres}")
    print("Bu pencere acik kaldikca panel calisir. Isin bitince kapatabilirsin, bot etkilenmez.")
    if "--tarayici-acma" not in sys.argv:
        threading.Timer(0.8, lambda: webbrowser.open(adres)).start()
    sunucu.serve_forever()


if __name__ == "__main__":
    main()
