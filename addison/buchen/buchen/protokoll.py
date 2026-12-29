"""Protokoll.txt neben dem Programm: jeder Schritt und jeder Fehler, sofort geschrieben.

Bleibt etwas hängen, steht der letzte Schritt trotzdem da. Belegnamen kommen nie hinein; Pfade, Namen in Anführungszeichen
und lange Nummern in Fehlermeldungen werden ersetzt. Benutzt nur Python selbst, damit es auch fehlende Pakete melden kann.
"""

from __future__ import annotations

import platform
import re
import sys
import threading
import traceback
from datetime import datetime
from pathlib import Path

DATEI = Path(__file__).resolve().parent.parent / "Protokoll.txt"
_schloss = threading.Lock()


def anonym(text: str) -> str:
    text = " ".join(str(text).split())
    text = re.sub(r"'[^']*'|\"[^\"]*\"|„[^“]*“", "‹…›", text)
    text = re.sub(r"(?i)\b[a-z]:\\.*|\\\\\S.*", "‹Pfad›", text)
    # Jahre in Datumsangaben wie 12.2026 bleiben lesbar
    return re.sub(r"(?<![0-9A-Fa-fx])(?<!\d\.)\d{4,}(?![0-9A-Fa-f])", "‹Nummer›", text)[:800]


def schritt(text: str) -> None:
    """text stammt aus diesem Programm und nennt keine Belege, Firmen oder Mandanten."""
    try:
        with _schloss:
            if DATEI.exists() and DATEI.stat().st_size > 2_000_000:
                DATEI.replace(DATEI.with_name("Protokoll-alt.txt"))
            neu = not DATEI.exists()
            with DATEI.open("a", encoding="utf-8-sig" if neu else "utf-8") as f:
                f.write(f"{datetime.now():%d.%m.%Y %H:%M:%S}  {text}\n")
    except OSError:
        pass  # ein gesperrtes Protokoll darf das Programm nicht aufhalten


def fehler(was: str, e: BaseException) -> None:
    zeilen = [f"FEHLER {was}: {type(e).__name__}: {anonym(e)}"]
    while e:
        zeilen += [f"    in {Path(s.filename).name}:{s.lineno} {s.name}" for s in traceback.extract_tb(e.__traceback__)[-8:]]
        e = e.__cause__
        if e:
            zeilen.append(f"  ausgelöst durch {type(e).__name__}: {anonym(e)}")
    schritt("\n".join(zeilen))


def start() -> None:
    schritt(f"=== Start, Python {sys.version.split()[0]} ({platform.machine()}), {platform.platform()} ===")
