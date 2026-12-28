"""Scans mit der Texterkennung lesen, die in Windows steckt. Braucht rund eine Sekunde je Seite und kein Internet.

Fehlt sie oder ist sie gesperrt, gibt lesen() None zurück, dann schreibt die KI den Scan ab.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path

_SKRIPT = Path(__file__).with_suffix(".ps1")
_geht = True


def _text(zeilen: list[dict]) -> str:
    """Was auf einer Höhe steht, gehört in eine Zeile: „Rechnungsdatum“ und rechts daneben das Datum."""
    reihen: list[list[dict]] = []
    for z in sorted(zeilen, key=lambda z: z["y"]):
        if reihen and abs(z["y"] - reihen[-1][-1]["y"]) < 0.5 * min(z["h"], reihen[-1][-1]["h"]):
            reihen[-1].append(z)
        else:
            reihen.append([z])
    return "\n".join("  ".join(z["t"] for z in sorted(r, key=lambda z: z["x"])) for r in reihen)


def lesen(bilder: list[bytes]) -> list[str] | None:
    global _geht
    if not _geht or not bilder:
        return None
    try:
        with tempfile.TemporaryDirectory(prefix="steuerakte_", ignore_cleanup_errors=True) as ordner:
            dateien = []
            for i, bild in enumerate(bilder):
                dateien.append(Path(ordner).resolve() / f"{i}.png")
                dateien[-1].write_bytes(bild)
            r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(_SKRIPT), *map(str, dateien)],
                               capture_output=True, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if r.returncode:
            raise ValueError(r.returncode)
        texte = [_text(z) for z in json.loads(r.stdout.decode("utf-8-sig"))]
        if len(texte) != len(bilder):
            raise ValueError("Seitenzahl")
        return texte
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        _geht = False  # nicht bei jedem Beleg neu versuchen
        return None
