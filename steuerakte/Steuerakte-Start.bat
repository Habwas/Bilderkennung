@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
    echo Bitte zuerst Steuerakte-Einrichten.bat starten.
    pause
    exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" Steuerakte.pyw
