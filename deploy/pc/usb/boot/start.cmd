@echo off
rem Runs before Windows Setup on a stick that erases the disk by itself (ADR 0020) or gives out names (ADR 0031).
rem Whatever goes wrong in start.js, Setup starts as usual and asks for the disk.
title MLab
rem Without this Setup waits almost 3 minutes for removable disks to be ready.
wpeinit
cscript //nologo %SYSTEMDRIVE%\mlab\start.js
if errorlevel 10 (wpeutil shutdown & exit /b)
if exist %SYSTEMDRIVE%\mlab\answers.xml (
  %SYSTEMDRIVE%\setup.exe /unattend:%SYSTEMDRIVE%\mlab\answers.xml
) else (
  %SYSTEMDRIVE%\setup.exe
)
