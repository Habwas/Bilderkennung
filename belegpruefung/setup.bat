@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
echo === Belegpruefung einrichten ===

rem --- 1. Python 3.10 oder neuer suchen ---
set "PY="
py -3 -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1 && set "PY=py -3"
if not defined PY python -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1 && set "PY=python"
if not defined PY (
    echo [FEHLER] Python 3.10 oder neuer wurde nicht gefunden.
    echo          Bitte von https://www.python.org/downloads/ installieren,
    echo          dabei "Add python.exe to PATH" ankreuzen und setup.bat neu starten.
    goto :fehler
)
echo [OK] Python gefunden:
%PY% --version

rem --- 2. Virtuelle Umgebung. Eine mitkopierte .venv vom alten Rechner laeuft hier nicht und wird erneuert. ---
if exist ".venv\Scripts\python.exe" ".venv\Scripts\python.exe" -c "import pip" >nul 2>&1 && goto :pakete
echo Virtuelle Umgebung wird angelegt ...
%PY% -m venv --clear .venv
if errorlevel 1 (
    echo [FEHLER] Die virtuelle Umgebung liess sich nicht anlegen.
    goto :fehler
)

:pakete
rem Liegt ein Ordner "pakete" mit Wheels daneben, geht die Einrichtung ganz ohne Internet.
if exist "pakete\*.whl" (
    echo Pakete werden aus dem Ordner "pakete" installiert ...
    ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check --quiet --no-index --find-links pakete -r requirements.txt
) else (
    echo Pakete werden aus dem Internet geladen, das ist nur einmal noetig ...
    ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check --quiet -r requirements.txt
)
if errorlevel 1 (
    echo [FEHLER] Die Pakete liessen sich nicht installieren. Internet oder Proxy pruefen,
    echo          oder den Ordner "pakete" mitliefern ^(siehe README.md^).
    goto :fehler
)
echo [OK] Pakete installiert.

rem --- 3. Ordner und Einstellungen ---
for %%o in (belege_eingang in_arbeit geprueft fehler berichte logs) do if not exist "%%o\" mkdir "%%o"
echo [OK] Ordner vorhanden.
if not exist "config.env" (
    copy /y "config.env.example" "config.env" >nul
    echo [OK] config.env angelegt.
) else echo [OK] config.env ist schon da und bleibt unveraendert.

rem --- 4. Ollama, Modell und OCR pruefen ---
echo.
".venv\Scripts\python.exe" watcher.py --pruefen
if errorlevel 1 (
    echo.
    echo Eingerichtet, aber oben fehlt noch etwas. Danach setup.bat einfach noch einmal starten.
) else (
    echo.
    echo Alles bereit. Weiter mit start.bat.
)
if not defined OHNE_PAUSE pause
exit /b 0

:fehler
echo.
echo Einrichtung abgebrochen.
if not defined OHNE_PAUSE pause
exit /b 1
