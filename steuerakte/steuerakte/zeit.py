"""Stoppuhr für das Fenster: aktuelle Datei, Durchschnitt pro Datei und Gesamtzeit."""

from __future__ import annotations

import time


def dauer(sekunden: float) -> str:
    s = int(sekunden)
    if s < 60:
        return f"{s} s"
    if s < 3600:
        return f"{s // 60}:{s % 60:02d} min"
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d} h"


class Uhr:
    def __init__(self, jetzt=time.monotonic):
        self.jetzt = jetzt
        self.leeren()

    def leeren(self) -> None:
        self.beginn = self.ende = self.datei = None
        self.summe, self.anzahl = 0.0, 0

    def start(self) -> None:
        self.leeren()
        self.beginn = self.jetzt()

    def neue_datei(self) -> None:
        self.datei = self.jetzt()

    def datei_fertig(self, zaehlt: bool = True) -> None:
        """Was gar nicht bearbeitet werden konnte, zählt nicht und verfälscht den Durchschnitt nicht."""
        if self.datei is not None and zaehlt:
            self.summe += self.jetzt() - self.datei
            self.anzahl += 1
        self.datei = None

    def stopp(self) -> None:
        """Die Zeiten bleiben stehen. Eine angefangene Datei zählt nicht mit."""
        self.datei = None
        if self.beginn is not None and self.ende is None:
            self.ende = self.jetzt()

    def text(self) -> str:
        if self.beginn is None:
            return ""
        jetzt = self.jetzt()
        return "      ".join((f"Aktuelle Datei: {dauer(jetzt - self.datei) if self.datei is not None else '–'}",
                              f"Durchschnitt pro Datei: {dauer(self.summe / self.anzahl) if self.anzahl else '–'}",
                              f"Gesamtzeit: {dauer((self.ende if self.ende is not None else jetzt) - self.beginn)}"))
