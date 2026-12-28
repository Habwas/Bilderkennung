@echo off
setlocal
cd /d "%~dp0"
title ADDISON-Schnittstellen erkunden
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0erkunden.ps1" %*
if errorlevel 1 echo [FEHLER] Bitte die Meldung oben abschreiben.
echo.
if not defined OHNE_PAUSE pause
