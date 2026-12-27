@echo off
rem The messages are Turkish, in UTF-8.
chcp 65001 >nul
rem Puts this PC on the MLab domain: double-click it.
rem Asks for administrator rights, then runs files\join.ps1.
set "MLAB_SCRIPT=%~dp0files\join.ps1"
if not exist "%MLAB_SCRIPT%" (
  echo Önce zip dosyasının tamamını çıkarın: sağ tıklayın, Tümünü Ayıkla. Sonra bunu o klasörden çalıştırın.
  pause
  exit /b 1
)
powershell.exe -NoProfile -Command "$q = [char]34; Start-Process powershell.exe -Verb RunAs -ArgumentList ('-NoProfile -ExecutionPolicy Bypass -File ' + $q + $env:MLAB_SCRIPT + $q)"
if errorlevel 1 pause
