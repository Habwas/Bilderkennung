"""Merkt sich, welchen Bereich ein Mensch für Belege eines Absenders gewählt hat.

Liegt nur auf diesem Rechner unter %LOCALAPPDATA%\\Steuerakte\\gelernt.json. Gespeichert werden Absender, Art und
Bereich, keine Namen von Mandanten, Beträge oder Inhalte.
"""

from __future__ import annotations

import json
from pathlib import Path

from . import kategorien, mandant

SICHER_AB = 2  # so oft muss dieselbe Wahl gefallen sein, bevor sie ohne Nachfrage gilt


def _datei() -> Path:
    return mandant.ordner().parent / "gelernt.json"


def _laden() -> dict[str, dict[str, list]]:
    """Absender -> Art -> [Bereich, wie oft hintereinander gewählt]"""
    try:
        d = json.loads(_datei().read_text("utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def merken(absender: str, art: str, vorschlag: str, gewaehlt: str) -> None:
    """vorschlag: was die KI meinte. Stimmt sie von selbst, gibt es nichts zu lernen."""
    from .erkennen import normal

    a, b = normal(absender), normal(art)
    if not a or not b or gewaehlt not in kategorien.NACH_SCHLUESSEL:
        return
    d = _laden()
    alt = d.get(a, {}).get(b)
    if alt is None and vorschlag == gewaehlt:
        return
    d.setdefault(a, {})[b] = [gewaehlt, alt[1] + 1 if alt and alt[0] == gewaehlt else 1]
    ziel = _datei()
    ziel.parent.mkdir(parents=True, exist_ok=True)
    neu = ziel.with_suffix(".neu")
    neu.write_text(json.dumps(d, ensure_ascii=False, indent=1), "utf-8")
    neu.replace(ziel)


def nachsehen(absender: str, art: str) -> tuple[str, bool] | None:
    """(Bereich, sicher) für denselben Absender und dieselbe Art, sonst None."""
    from .erkennen import normal

    try:
        bereich, oft = _laden().get(normal(absender), {})[normal(art)]
    except (KeyError, ValueError, TypeError):
        return None
    return (bereich, oft >= SICHER_AB) if bereich in kategorien.NACH_SCHLUESSEL else None
