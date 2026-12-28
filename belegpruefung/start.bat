@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
title Belegpruefung
if not exist ".venv\Scripts\activate.bat" (
    echo Bitte zuerst setup.bat starten.
    pause
    exit /b 1
)
call ".venv\Scripts\activate.bat"
echo Beenden mit Strg+C.
python watcher.py
echo.
echo Belegpruefung beendet.
pause
