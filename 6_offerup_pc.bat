@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PY=
where py >nul 2>nul && set PY=py
if not defined PY set PY=python
%PY% -m pip install -q --disable-pip-version-check requests beautifulsoup4 anthropic
echo Sadece OfferUp'a bakan bot calisiyor (Craigslist, eBay ve e-postayi sunucu yapiyor).
echo Bu pencereyi kapatirsan sadece OfferUp kontrolu durur.
echo.
%PY% bot.py --offerup-pc
pause
