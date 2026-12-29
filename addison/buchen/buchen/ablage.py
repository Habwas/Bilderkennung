"""Vorschläge und Gelerntes je Mandant, im Ordner daten neben dem Programm."""

from __future__ import annotations

import configparser
import json
import os
from pathlib import Path

GRUND = Path(__file__).resolve().parent.parent
STANDARD = {"testbetrieb": "ja", "server": "http://127.0.0.1:11434", "modell": "gemma4:e4b", "texterkennung": "automatisch", "treiber": "", "variante": "Extension", "berater": "1001"}


def nur_test(einst: dict) -> bool:
    """Im Zweifel ja: Nur ein ausdrückliches „nein“ erlaubt das Buchen."""
    return einst.get("testbetrieb", "").strip().lower() != "nein"


def einstellungen(pfad: Path | None = None) -> dict:
    c = configparser.ConfigParser(interpolation=None)
    c.read(pfad or GRUND / "einstellungen.ini", encoding="utf-8")
    return STANDARD | (dict(c["buchen"]) if c.has_section("buchen") else {})


def einstellungen_speichern(werte: dict, pfad: Path | None = None) -> None:
    c = configparser.ConfigParser(interpolation=None)
    c["buchen"] = {k: werte[k] for k in STANDARD}
    with (pfad or GRUND / "einstellungen.ini").open("w", encoding="utf-8") as f:
        c.write(f)


class Ablage:
    def __init__(self, mandant: int, ordner: Path | None = None):
        self.ordner = (ordner or GRUND / "daten") / str(mandant)
        self.ordner.mkdir(parents=True, exist_ok=True)
        # Eine kaputte Datei nicht still durch eine leere ersetzen: sonst ginge der Schutz vor doppeltem Buchen verloren
        self.vorschlaege: dict[str, dict] = self._laden("vorschlaege.json")
        self.gelernt: dict[str, dict] = self._laden("gelernt.json")
        self.barkonto: str = self._laden("mandant.json").get("barkonto", "")

    def _laden(self, name: str) -> dict:
        try:
            return json.loads((self.ordner / name).read_text("utf-8"))
        except FileNotFoundError:
            return {}

    def speichern(self) -> None:
        for name, daten in (("vorschlaege.json", self.vorschlaege), ("gelernt.json", self.gelernt), ("mandant.json", {"barkonto": self.barkonto})):
            neu = self.ordner / (name + ".neu")
            neu.write_text(json.dumps(daten, ensure_ascii=False, indent=1), "utf-8")
            os.replace(neu, self.ordner / name)
