@echo off
chcp 65001 >nul
cd /d "%~dp0"
powershell -NoProfile -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Startup')+'\araba-bot-offerup.lnk'); $s.TargetPath='%~dp06_offerup_pc.bat'; $s.WorkingDirectory='%~dp0'; $s.WindowStyle=7; $s.Save()"
if errorlevel 1 (
  echo Kisayol olusturulamadi.
) else (
  echo Tamam. Bilgisayar her acildiginda OfferUp botu kucultulmus pencerede kendiliginden baslayacak.
  echo Iptal etmek icin: Win+R tusla, shell:startup yaz, araba-bot-offerup kisayolunu sil.
)
pause
