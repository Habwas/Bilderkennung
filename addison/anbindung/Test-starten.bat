@echo off
setlocal
cd /d "%~dp0"
title ADDISON-Verbindung testen
set "PS=%SystemRoot%\SysWOW64\WindowsPowerShell\v1.0\powershell.exe"
if not exist "%PS%" set "PS=powershell.exe"
echo Dieser Test liest einen Mandanten aus ADDISON. Er aendert dort nichts.
echo.
set "NR="
set /p "NR=Mandantennummer (am besten ein Testmandant mit Ehegatte, Kind und Bank): "
echo %NR%| findstr /r "^[0-9][0-9]*$" >nul || (echo Bitte nur die Nummer eingeben. & pause & exit /b 2)
"%PS%" -NoProfile -ExecutionPolicy Bypass -File "%~dp0addison.ps1" -Test -Mandant %NR%
if not errorlevel 1 "%PS%" -NoProfile -ExecutionPolicy Bypass -File "%~dp0addison.ps1" -Voll -Mandant %NR%
echo.
echo Bitte den Inhalt von Testergebnis.txt schicken, kein Bild von diesem Fenster.
pause
