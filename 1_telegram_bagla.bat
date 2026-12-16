@echo off
chcp 65001 >nul
cd /d "%~dp0"

set PY=
where py >nul 2>nul && set PY=py
if not defined PY where python >nul 2>nul && set PY=python
if not defined PY (
  echo HATA: Python bulunamadi.
  echo Python'u python.org'dan kur ve kurulumda "Add python.exe to PATH" kutusunu isaretle.
  pause
  exit /b
)

echo Python bulundu:
%PY% --version
echo.
echo Kutuphaneler kuruluyor (ilk seferde biraz surebilir)...
%PY% -m pip install --quiet --disable-pip-version-check requests beautifulsoup4
echo.
%PY% chat_id_bul.py
echo.
pause
