# Araba ilanı botu

Craigslist ve OfferUp'taki sahibinden araba ilanlarını tarar, filtreler ve uygun olanları Telegram'a gönderir.

## Bilgisayarda
1. `config.example.json` dosyasını `config.json` adıyla kopyala, Telegram token'ını yaz.
2. `1_telegram_bagla.bat` → Telegram bağlantısı
3. `3_botu_calistir.bat` → botu başlatır
4. `5_ayarlar_paneli.bat` → filtreleri tarayıcıdan değiştir

## Sunucuda (Ubuntu)
```
git clone https://github.com/<kullanici>/araba-bot.git
cd araba-bot
bash sunucu_kurulum.sh
```
Filtreleri Telegram'dan değiştir: botuna `/yardim` yaz.

`config.json` (token ve API anahtarı) depoya **eklenmez**.

## Ayar paneli (telefondan da)

Sunucuda bir kez: `cd ~/araba-bot && git pull && bash panel_kurulum.sh`

Sonra Telegram'da bota `/panel` yaz. Gelen linke dokun, "Panele gir" de. O cihazda 30 gun girisli kalirsin.
Butun cihazlardan cikmak icin `/panel kapat`. Bilgisayarda `5_ayarlar_paneli.bat` ayni paneli acar.
