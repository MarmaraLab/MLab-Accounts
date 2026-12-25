@echo off
rem Takes this PC off the MLab domain again: double-click it.
rem Asks for administrator rights, then runs files\leave-pc.ps1.
set "MLAB_SCRIPT=%~dp0files\leave-pc.ps1"
if not exist "%MLAB_SCRIPT%" (
  echo Extract the whole zip first: right-click it, Extract All. Then run this from that folder.
  pause
  exit /b 1
)
powershell.exe -NoProfile -Command "$q = [char]34; Start-Process powershell.exe -Verb RunAs -ArgumentList ('-NoProfile -ExecutionPolicy Bypass -File ' + $q + $env:MLAB_SCRIPT + $q)"
if errorlevel 1 pause
