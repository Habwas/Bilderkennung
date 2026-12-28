"""Was der Assistent für dieses Windows-Konto können soll (Klaus, 23.12.2026): privat oder als Buchhaltung.

Der Modus setzt nur die Schalter, danach lässt sich jeder einzeln ändern. Fehlt die Datei oder ist sie beschädigt, gilt
die Buchhaltung: dann stehen weder GiroCode noch volle IBAN in den PDFs.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path


@dataclass(frozen=True)
class Optionen:
    modus: str = "buchhaltung"
    girocode_in_pdf: bool = False
    iban_voll: bool = False
    erstattungen: bool = True
    kollekten: bool = True
    lohn: bool = True
    belegnummern: bool = True


MODI = {
    "privat": ("Privat", "Eigene Rechnungen bezahlen und ablegen, ohne Belegnummern. GiroCode und volle IBAN stehen in der PDF.",
               Optionen("privat", True, True, False, False, False, False)),
    "buchhaltung": ("Buchhaltung", "Für Gemeinde oder Verein, mit Erstattungen, Kollekten und Gehaltsabrechnungen. In der PDF "
                    "ist die IBAN gekürzt, der GiroCode steht nur im Archiv.", Optionen()),
}
SCHALTER = {
    "belegnummern": ("Belegnummern vergeben", "Fortlaufend je Jahr, vorn im Dateinamen. Ohne beginnt der Name mit dem Datum."),
    "girocode_in_pdf": ("GiroCode in die PDF drucken", "Darin steckt immer die ganze IBAN."),
    "iban_voll": ("IBAN in der PDF ganz ausschreiben", "Sonst sind die letzten 6 Stellen unkenntlich."),
    "erstattungen": ("Erstattungen", "Auslagen an Personen zurückzahlen, mit Empfängerliste und Kategorien."),
    "kollekten": ("Kollekten", "Gescannte Zählzettel."),
    "lohn": ("Gehaltsabrechnungen weiterleiten", "Seiten an Arbeitnehmer verteilen."),
}


def lesen(datei: Path) -> Optionen:
    try:
        roh = json.loads(datei.read_text("utf-8"))
        if roh["modus"] not in MODI:
            raise ValueError
        bekannt = {f.name for f in fields(Optionen)} - {"modus"}
        return replace(MODI[roh["modus"]][2], **{n: w for n, w in roh.items() if n in bekannt and isinstance(w, bool)})
    except (OSError, ValueError, KeyError, TypeError):
        return Optionen()


def als_text(o: Optionen) -> str:
    return json.dumps(asdict(o), indent=1)
