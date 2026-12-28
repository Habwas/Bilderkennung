"""Was das Programm über einen Mandanten wissen muss, um Kinder, Konten und Objekte zuzuordnen.

Liegt nur auf diesem Rechner unter %LOCALAPPDATA%\\Steuerakte, nie im Programmordner.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path


@dataclass
class Mandant:
    name: str = ""  # steuerpflichtige Person, Vor- und Nachname
    ehegatte: str = ""
    kinder: list[str] = field(default_factory=list)
    konten: list[str] = field(default_factory=list)  # so benannt wie in Addison, z. B. "ING Depot 1234"
    objekte: list[str] = field(default_factory=list)  # z. B. "Musterstr. 5, Zwickau"


def ordner() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Steuerakte" / "Mandanten"


def _datei(name: str, wo: Path | None) -> Path:
    sauber = re.sub(r"[^\w -]", "", name).strip()
    if not sauber:
        raise ValueError("Der Name fehlt.")
    return (wo or ordner()) / f"{sauber}.json"


def speichern(m: Mandant, wo: Path | None = None) -> None:
    ziel = _datei(m.name, wo)
    ziel.parent.mkdir(parents=True, exist_ok=True)
    neu = ziel.with_suffix(".neu")
    neu.write_text(json.dumps(asdict(m), ensure_ascii=False, indent=1), "utf-8")
    neu.replace(ziel)


def alle(wo: Path | None = None) -> list[Mandant]:
    liste = []
    for datei in sorted((wo or ordner()).glob("*.json")):
        try:
            liste.append(Mandant(**json.loads(datei.read_text("utf-8"))))
        except (OSError, ValueError, TypeError):
            continue
    return liste
