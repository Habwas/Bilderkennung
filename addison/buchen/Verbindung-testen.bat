@echo off
setlocal
cd /d "%~dp0"
title Buchhaltung in ADDISON testen
set "PS=%SystemRoot%\SysWOW64\WindowsPowerShell\v1.0\powershell.exe"
if not exist "%PS%" set "PS=powershell.exe"
echo Dieser Test liest Konten eines Mandanten aus ADDISON. Er bucht nichts.
echo.
set "NR="
set /p "NR=Mandantennummer (am besten ein Testmandant mit Buchhaltung): "
echo %NR%| findstr /r "^[0-9][0-9]*$" >nul || (echo Bitte nur die Nummer eingeben. & pause & exit /b 2)
set "TAG="
set /p "TAG=Ein Tag im Wirtschaftsjahr, z. B. 2026-12-01: "
echo %TAG%| findstr /r "^[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]$" >nul || (echo Bitte so eingeben: 2026-12-01 & pause & exit /b 2)
"%PS%" -NoProfile -ExecutionPolicy Bypass -File "%~dp0fibu.ps1" -Aktion Test -Mandant %NR% -Tag %TAG% -Ziel "%~dp0Testergebnis-Buchen.txt" -Protokoll "%~dp0Protokoll.txt"
echo.
echo Bitte den Inhalt von Testergebnis-Buchen.txt schicken.
pause
