@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PY=
where py >nul 2>nul && set PY=py
if not defined PY set PY=python
%PY% -m pip install -q --disable-pip-version-check requests beautifulsoup4 anthropic
echo Bot surekli calisiyor. Bu pencereyi kapatirsan bot durur.
echo Ayarlari degistirmek icin 5_ayarlar_paneli.bat dosyasini ac.
echo.
%PY% bot.py
pause
