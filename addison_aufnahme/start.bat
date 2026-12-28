@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
title Addison-Aufnahme
if exist ".venv\Scripts\python.exe" ".venv\Scripts\python.exe" -c "import playwright" >nul 2>&1 && goto :los

set "PY="
py -3 -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1 && set "PY=py -3"
if not defined PY python -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1 && set "PY=python"
if not defined PY (
    echo [FEHLER] Python 3.10 oder neuer fehlt. Bitte von https://www.python.org/downloads/ installieren
    echo          und dabei "Add python.exe to PATH" ankreuzen.
    goto :ende
)
echo Einmalige Einrichtung, dafuer wird Internet gebraucht ...
%PY% -m venv --clear .venv
if errorlevel 1 goto :fehler
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check --quiet -r requirements.txt
if errorlevel 1 goto :fehler

:los
".venv\Scripts\python.exe" aufnahme.py
goto :ende

:fehler
echo [FEHLER] Die Einrichtung hat nicht geklappt. Bitte die Meldung oben abschreiben.

:ende
echo.
if not defined OHNE_PAUSE pause
