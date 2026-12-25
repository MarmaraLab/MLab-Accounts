@echo off
rem Takes this PC off the MLab domain again: double-click it.
rem Asks for administrator rights, then runs leave-pc.ps1 from this folder.
set "MLAB_SCRIPT=%~dp0leave-pc.ps1"
powershell.exe -NoProfile -Command "$q = [char]34; Start-Process powershell.exe -Verb RunAs -ArgumentList ('-NoProfile -ExecutionPolicy Bypass -File ' + $q + $env:MLAB_SCRIPT + $q)"
if errorlevel 1 pause
