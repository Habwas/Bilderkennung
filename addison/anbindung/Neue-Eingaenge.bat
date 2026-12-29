@echo off
setlocal
cd /d "%~dp0"
title Neue Eingaenge aus ADDISON Direkt
set "PS=%SystemRoot%\SysWOW64\WindowsPowerShell\v1.0\powershell.exe"
if not exist "%PS%" set "PS=powershell.exe"
echo Sucht bei allen Mandanten nach unbearbeiteten Eingaengen. In ADDISON wird nichts geaendert.
echo.
"%PS%" -NoProfile -ExecutionPolicy Bypass -File "%~dp0addison.ps1" -Eingaenge -Ziel "%~dp0Testergebnis-Eingaenge.txt"
echo.
echo Mandantennummern: Neue-Eingaenge.txt    Bericht zum Weitergeben: Testergebnis-Eingaenge.txt
pause
