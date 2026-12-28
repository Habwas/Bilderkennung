"""Zugangsdaten für ADDISON Direkt, verschlüsselt mit Windows-DPAPI: Nur dieses Windows-Konto kann sie wieder öffnen."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from rechnungsassistent import tresor

from .mandant import ordner


@dataclass
class Zugang:
    benutzer: str
    passwort: str = field(repr=False)
    seiten: list[str] = field(default_factory=list)  # nur auf diesen Rechnernamen wird das Passwort eingetragen


def datei() -> Path:
    return ordner().parent / "anmeldung.bin"


def speichern(z: Zugang) -> None:
    ziel = datei()
    ziel.parent.mkdir(parents=True, exist_ok=True)
    neu = ziel.with_suffix(".neu")
    neu.write_bytes(tresor.schuetzen(json.dumps(asdict(z)).encode()))
    neu.replace(ziel)


def laden() -> Zugang | None:
    try:
        return Zugang(**json.loads(tresor.oeffnen(datei().read_bytes())))
    except (OSError, ValueError, TypeError):  # fehlt, beschädigt oder von einem anderen Konto
        return None


def loeschen() -> None:
    datei().unlink(missing_ok=True)
