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


_NAME = re.compile(r"(?:(?:von|van|de|zu|der|den|vom|zum)\s+)*[A-ZÄÖÜ][a-zäöüßéèáóçñ]+(?:['’-][A-ZÄÖÜ]?[a-zäöüßéèáóçñ]+)*")
_KEIN_NAME = re.compile(r"(?i)akte|beleg|steuer|dokument|sonstig|übersicht|mandant|kanzlei|abmeld|anmeld|einstell|hilfe|start|addison|wolters|kluwer|ordner|datei|nachricht|"
                        r"aufgabe|suche|filter|angaben|ausgaben|einkünfte|aufwend|kapital|vermiet|kinder|anlage|sachverhalt|zurück|willkommen|hallo|neu|alle|profil|benutzer|"
                        r"gmbh|direkt|digital|portal|jahr|januar|februar|märz|april|mai|juni|juli|august|september|oktober|november|dezember|^(ihre?|mein|der|die|das|und|für|bitte|zum|zur|guten|von)$")


def aus_titel(text: str) -> tuple[str, str] | None:
    """(Name, Ehegatte) aus der Kopfzeile, z. B. „10023 Mustermann, Max und Erika“. None, wenn es kein Name ist."""
    text = re.sub(r"\([^)]*\)", " ", " ".join((text or "").split()))
    text = re.sub(r"(?i)^\W*(?:mandant(?:in)?|eheleute|familie|herr|frau)?\W*[\d./-]*\s*[-–:|]?\s*", "", text)
    text = re.sub(r"[\s\W]*\d[\d./-]*\s*$", "", text)
    text = re.sub(r"(?i)\b(?:herrn?|frau|dr|prof|dipl|ing|med)\b\.?[ -]?", "", text).strip(" ,-–|:")
    teile = [t.strip() for t in re.split(r"\s+(?:und|u\.|&|\+)\s+|\s*/\s*", text)]
    if not 1 <= len(teile) <= 2 or not all(teile):
        return None

    def worte(t: str) -> list[str] | None:
        w = _NAME.findall(t)
        return w if 1 <= len(w) <= 4 and " ".join(w) == " ".join(t.split()) and not any(_KEIN_NAME.search(x) for x in w) else None

    menschen, nach = [], ""
    for i, t in enumerate(teile):
        links, komma, rechts = t.partition(",")
        a, b = worte(links.strip()), worte(rechts.strip()) if komma else []
        if a is None or b is None or komma and not b:
            return None
        if komma:
            nach = " ".join(a)
            menschen.append(f"{' '.join(b)} {nach}")
        elif len(a) == 1 and len(teile) == 1:
            return None
        elif i and nach:  # „Mustermann, Max und Erika“
            menschen.append(" ".join(a) if a[-1] == nach else f"{' '.join(a)} {nach}")
        else:
            menschen.append(" ".join(a))
    if len(teile) == 2 and not nach:
        eins, zwei = (m.split() for m in menschen)
        if len(eins) == 1 and len(zwei) == 1:
            return None
        if len(eins) == 1:  # „Max und Erika Mustermann“
            menschen[0] = f"{eins[0]} {zwei[-1]}"
        elif len(zwei) == 1:  # „Mustermann Max und Erika“
            menschen = [f"{' '.join(eins[1:])} {eins[0]}", f"{zwei[0]} {eins[0]}"]
    return menschen[0], menschen[1] if len(menschen) == 2 else ""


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
