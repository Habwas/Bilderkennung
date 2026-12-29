@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
    echo Bitte zuerst Buchen-Einrichten.bat starten.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -c "import tkinter, httpx, PIL, pypdfium2" 2>Startfehler.txt
if errorlevel 1 (
    echo Das Programm kann nicht starten:
    type Startfehler.txt
    echo.
    echo Bitte Buchen-Einrichten.bat noch einmal starten. Hilft das nicht, Startfehler.txt schicken.
    pause
    exit /b 1
)
del Startfehler.txt
start "" ".venv\Scripts\pythonw.exe" Buchen.pyw
