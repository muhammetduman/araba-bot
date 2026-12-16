@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PY=
where py >nul 2>nul && set PY=py
if not defined PY set PY=python
echo Tek tur deneme: sitedeki uygun ilanlarin hepsini filtreden gecirip gonderir.
echo.
%PY% bot.py --tek --hepsi
echo.
pause
