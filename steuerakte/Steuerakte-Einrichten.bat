@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
echo === Steuerakte einrichten ===
set "PY="
py -3 -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1 && set "PY=py -3"
if not defined PY python -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1 && set "PY=python"
if not defined PY (
    echo [FEHLER] Python 3.11 oder neuer fehlt. Bitte von https://www.python.org/downloads/ installieren
    echo          und dabei "Add python.exe to PATH" ankreuzen.
    goto :ende
)
if not exist ".venv\Scripts\pythonw.exe" %PY% -m venv .venv
echo Pakete werden geladen, das ist nur einmal noetig ...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check --quiet -r requirements.txt
if errorlevel 1 (
    echo [FEHLER] Die Pakete liessen sich nicht installieren.
    goto :ende
)
echo [OK] Pakete installiert.
where ollama >nul 2>&1
if errorlevel 1 (
    echo [FEHLT] Ollama. Bitte von https://ollama.com/download installieren und danach noch einmal hier starten.
    goto :ende
)
ollama show gemma4:e4b >nul 2>&1
if errorlevel 1 (
    echo Das KI-Modell gemma4:e4b wird geladen, etwa 7 GB ...
    ollama pull gemma4:e4b
    if errorlevel 1 goto :ende
)
echo [OK] KI-Modell vorhanden.
ollama show glm-ocr >nul 2>&1
if errorlevel 1 (
    echo Das Modell glm-ocr fuer Kassenzettel wird geladen, etwa 3 GB ...
    ollama pull glm-ocr
)
ollama show glm-ocr >nul 2>&1
if errorlevel 1 (echo [HINWEIS] glm-ocr fehlt. Kassenzettel werden ohne es gelesen, etwas ungenauer.) else (echo [OK] Modell fuer Kassenzettel vorhanden.)
echo.
echo Fertig. Ab jetzt nur noch Steuerakte-Start.bat doppelklicken.
:ende
if not defined OHNE_PAUSE pause
