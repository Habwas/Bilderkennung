"""Ruft fibu.ps1 in der 32-Bit-PowerShell auf. Nur diese spricht mit ADDISON."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from datetime import date
from pathlib import Path

from . import protokoll

SKRIPT = Path(__file__).resolve().parent.parent / "fibu.ps1"
NACHBAU = ""  # nur für die Tests


class AddisonFehler(Exception):
    """gestartet: Der Import hatte schon begonnen, es kann also etwas in ADDISON stehen."""

    def __init__(self, text: str, gestartet: bool = False):
        super().__init__(text)
        self.gestartet = gestartet


def _powershell() -> str:
    p = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "SysWOW64/WindowsPowerShell/v1.0/powershell.exe"
    return str(p) if p.exists() else "powershell.exe"


def _lauf(aktion: str, *mehr: str, zeit: int = 900) -> dict:
    with tempfile.TemporaryDirectory() as ordner:
        ziel = Path(ordner) / "antwort.json"
        befehl = [_powershell(), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(SKRIPT), "-Aktion", aktion, "-Ziel", str(ziel), "-Protokoll", str(protokoll.DATEI), *mehr]
        if NACHBAU:
            befehl += ["-Nachbau", NACHBAU]
        fehler = ""
        try:
            r = subprocess.run(befehl, capture_output=True, encoding="utf-8", errors="replace", timeout=zeit,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if r.returncode:
                fehler = r.stderr.strip() or "ADDISON hat ohne Meldung abgebrochen."
        except subprocess.TimeoutExpired:
            fehler = "ADDISON hat zu lange nicht geantwortet. Vielleicht wartet dort ein Fenster."
        try:
            daten = json.loads(ziel.read_text("utf-8"))
        except (OSError, ValueError):
            daten = {}
    if fehler:
        raise AddisonFehler(fehler, bool(daten.get("gestartet")))
    if not daten:
        raise AddisonFehler("ADDISON hat keine Antwort geliefert.")
    return daten


def lesen(mandant: int, tag: date) -> dict:
    return _lauf("Lesen", "-Mandant", str(mandant), "-Tag", tag.isoformat())


def verlauf(mandant: int, tag: date, konten: list[str]) -> list[dict]:
    if not konten:
        return []
    return _lauf("Verlauf", "-Mandant", str(mandant), "-Tag", tag.isoformat(), "-Konten", ",".join(konten))["buchungen"]


def treiber() -> list[str]:
    return list(dict.fromkeys(t["text"] for t in _lauf("Treiber", zeit=60).get("texte") or []))


def buchen(mandant: int, tag: date, datei: Path, stapel: str, treibername: str, variante: str) -> dict:
    return _lauf("Buchen", "-Mandant", str(mandant), "-Tag", tag.isoformat(), "-Datei", str(datei), "-Stapel", stapel,
                 "-Treiber", treibername, "-Variante", variante, zeit=1800)
