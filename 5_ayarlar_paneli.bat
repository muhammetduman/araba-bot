@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PY=
where py >nul 2>nul && set PY=py
if not defined PY set PY=python
echo Ayar paneli aciliyor, tarayicinda http://localhost:8765 adresi acilacak.
echo Isin bitince bu pencereyi kapatabilirsin, bot calismaya devam eder.
echo.
%PY% panel.py
pause
