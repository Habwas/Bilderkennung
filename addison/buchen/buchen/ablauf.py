"""Der ganze Weg eines Belegs, ohne Oberfläche."""

from __future__ import annotations

import hashlib
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

from . import addison, datev, kontieren, protokoll
from .ablage import Ablage, nur_test
from .lesen import ENDUNGEN, Ki, beleg_lesen, tag


class Mandant:
    def __init__(self, nummer: int, am: date, ablage: Ablage | None = None):
        self.nummer, self.am = nummer, am
        self.ablage = ablage or Ablage(nummer)
        self.plan = kontieren.Kontenplan(addison.lesen(nummer, am))
        self.verlauf: list[dict] = []
        self.verlauf_da: set[str] = set()

    @property
    def liste(self) -> list[dict]:
        return list(self.ablage.vorschlaege.values())

    def verlauf_holen(self) -> None:
        fehlt = sorted({v["gegenkonto"] for v in self.liste if v["stand"] == "offen" and v["art"] != "kassenbon"
                        and self.plan.konten.get(v["gegenkonto"], {}).get("art") in ("K", "D")} - self.verlauf_da)
        for i in range(0, len(fehlt), 200):
            self.verlauf += addison.verlauf(self.nummer, self.am, fehlt[i:i + 200])
            self.verlauf_da |= set(fehlt[i:i + 200])

    def ordner_lesen(self, ordner: Path, ki: Ki, melden=lambda t: None, weiter=lambda: True) -> list[str]:
        """Neue Belege lesen und kontieren. Gibt zurück, was nicht ging."""
        probleme, neu = [], []
        dateien = sorted(d for d in ordner.iterdir() if d.is_file() and d.suffix.lower() in ENDUNGEN)
        protokoll.schritt(f"{len(dateien)} Belege im Ordner")
        if not dateien:
            return [f"In diesem Ordner liegen keine Belege. Gelesen werden {', '.join(sorted(ENDUNGEN))}, Unterordner nicht."]
        for i, d in enumerate(dateien, 1):
            if not weiter():
                break
            protokoll.schritt(f"Beleg {i} von {len(dateien)}, {d.suffix.lower()}")
            melden(f"Lese {i} von {len(dateien)}: {d.name}")
            try:
                daten = d.read_bytes()
                kennung = hashlib.sha256(daten).hexdigest()
                if kennung in self.ablage.vorschlaege:
                    self.ablage.vorschlaege[kennung]["datei"] = str(d)
                    continue
                v = kontieren.vorschlag(beleg_lesen(d, daten, ki, self.plan.daten["name"]), self.plan, self.ablage.gelernt, self.ablage.barkonto)
            except Exception as e:  # ein kaputter Beleg darf die anderen nicht aufhalten
                protokoll.fehler(f"bei Beleg {i}", e)
                probleme.append(f"{d.name}: {e or type(e).__name__}")
                continue
            v |= {"datei": str(d), "kennung": kennung}
            self.ablage.vorschlaege[kennung] = v
            neu.append(v)
        melden("Hole bisherige Buchungen aus ADDISON ...")
        try:
            self.verlauf_holen()
        finally:
            for i, v in enumerate(neu, 1):
                melden(f"Wähle Konten: {i} von {len(neu)}")
                try:
                    kontieren.konten_eintragen(v, self.plan, self.verlauf, self.ablage.gelernt, ki.konto)
                except Exception as e:
                    protokoll.fehler("beim Wählen der Konten", e)
                    probleme.append(f"{Path(v['datei']).name}: {e or type(e).__name__}")
            self.ablage.speichern()
        protokoll.schritt(f"{len(neu)} neu gelesen, {len(probleme)} Probleme")
        self.neu = len(neu)
        return probleme

    def pruefen(self, v: dict) -> tuple[list[str], list[str]]:
        fehler, hinweise = kontieren.pruefen(v, self.plan, self.liste, self.verlauf)
        if v["gegenkonto"] in self.plan.konten and v["art"] != "kassenbon" and self.plan.konten[v["gegenkonto"]]["art"] in ("K", "D") and v["gegenkonto"] not in self.verlauf_da:
            fehler.append("Bisherige Buchungen dieses Kontos noch nicht geladen, doppelte Belege wären nicht zu erkennen")
        return fehler, hinweise

    def ampel(self, v: dict) -> str:
        return kontieren.ampel(v, *self.pruefen(v))

    def lernen(self, v: dict) -> None:
        """Was ein Mensch geprüft hat, gilt beim nächsten Beleg derselben Firma."""
        if schluessel := " ".join(sorted(kontieren.kern(v["name"]))):
            w = self.ablage.gelernt.setdefault(schluessel, {"person": "", "konten": {}})
            if v["art"] != "kassenbon":
                w["person"] = v["gegenkonto"]
            w["konten"] |= {z["satz"]: z["konto"] for z in v["zeilen"]}

    def buchen(self, ausgewaehlt: list[dict], einst: dict, melden=lambda t: None) -> list[str]:
        """Schreibt je Monat eine Datei und importiert sie, wenn ein Treiber eingestellt ist. Gibt den Bericht zurück.

        Im Testbetrieb entsteht nur eine Übersicht: kein Import, keine Importdatei, kein Beleg ändert seinen Stand."""
        self.verlauf, self.verlauf_da = [], set()  # frisch holen: inzwischen kann jemand in ADDISON gebucht haben
        melden("Prüfe noch einmal gegen ADDISON ...")
        self.verlauf_holen()
        monate = defaultdict(list)
        bericht = []
        for v in ausgewaehlt:
            if self.ampel(v) == "bereit":
                monate[tag(v["datum"]).replace(day=1)].append(v)
            else:
                bericht.append(f"{Path(v['datei']).name}: nicht mehr bereit, übersprungen")
        if nur_test(einst):
            return bericht + self._probelauf(monate)
        for monat, liste in sorted(monate.items()):
            jetzt = datetime.now()
            stapel = f"KI {monat:%m.%Y} {jetzt:%d%m%y-%H%M%S}"
            datei = self.ablage.ordner / "stapel" / f"EXTF_{self.nummer}_{monat:%Y-%m}_{jetzt:%Y%m%d-%H%M%S}.csv"
            saetze = [s for v in liste for s in datev.buchungen(v, self.plan)]
            datev.schreiben(datei, saetze, self.plan, self.nummer, int(einst["berater"]), stapel, jetzt)
            if not einst["treiber"]:
                self._stand(liste, "Datei erstellt", stapel)
                bericht.append(f"Datei für {monat:%m.%Y} mit {len(saetze)} Buchungen: {datei}")
                continue
            melden(f"Buche {len(saetze)} Sätze für {monat:%m.%Y} in ADDISON ...")
            # Vor dem Import merken: stürzt etwas ab, werden diese Belege nicht einfach noch einmal gebucht
            self._stand(liste, "ungeklärt", stapel)
            try:
                e = addison.buchen(self.nummer, monat, datei, stapel, einst["treiber"], einst["variante"])
            except addison.AddisonFehler as x:
                if not x.gestartet:
                    self._stand(liste, "offen", "")
                bericht.append(f"{monat:%m.%Y}: {x}" + (f" Bitte in ADDISON nachsehen, ob es den Stapel „{stapel}“ gibt." if x.gestartet else ""))
                break
            schlecht = [r["satz"] for r in e["ergebnisse"] if r["status"]]
            if e["gebucht"] == len(saetze) and not schlecht:
                self._stand(liste, "gebucht", stapel)
                bericht.append(f"{monat:%m.%Y}: {len(saetze)} Buchungen im Stapel „{stapel}“.")
                bericht += [f"  Prüfen: {t}" for t in datev.abgleich(saetze, e["stapel"])]
            elif e["gebucht"] == 0 and not e["stapel"] and not any(m.startswith("Der Stapel ließ") for m in e["meldungen"]):
                self._stand(liste, "offen", "")
                bericht.append(f"{monat:%m.%Y}: ADDISON hat nichts gebucht (Rückgabe {e['rueckgabe']}, Abbruch in Zeile {e['abbruch']}).")
            else:
                bericht.append(f"{monat:%m.%Y}: Nur {e['gebucht']} von {len(saetze)} gebucht. Bitte den Stapel „{stapel}“ in ADDISON ansehen.")
            bericht += [f"  ADDISON: {t}" for t in e["meldungen"][:30]]
            if liste[0]["stand"] != "gebucht":
                break  # nach einem Fehler nicht mit dem nächsten Monat weitermachen
        return bericht

    def _probelauf(self, monate: dict) -> list[str]:
        if not monate:
            return []
        name = lambda nr: f"{nr} {self.plan.konten[nr]['name']}"
        zeilen, anzahl = [f"PROBELAUF, nichts gebucht. Mandant {self.nummer} {self.plan.daten['name']}, {datetime.now():%d.%m.%Y %H:%M}"], 0
        for monat, liste in sorted(monate.items()):
            zeilen += ["", f"=== {monat:%m.%Y} ==="]
            for v in liste:
                zeilen += ["", f"{Path(v['datei']).name}: {v['name']}, Beleg {v['nummer'] or '(ohne Nummer)'} vom {tag(v['datum']):%d.%m.%Y}, {v['text']}"]
                for s in datev.buchungen(v, self.plan):
                    soll, haben = (s["konto"], s["gegenkonto"]) if s["sh"] == "S" else (s["gegenkonto"], s["konto"])
                    zeilen.append(f"  {s['betrag']:.2f} €   Soll {name(soll)}   an Haben {name(haben)}   enthaltene Steuer {s['steuer']:.2f} €")
                    anzahl += 1
        ziel = self.ablage.ordner / "probelauf" / f"Probelauf_{datetime.now():%Y%m%d-%H%M%S}.txt"
        ziel.parent.mkdir(exist_ok=True)
        ziel.write_text("\n".join(zeilen) + "\n", "utf-8-sig")
        return [f"Testbetrieb: In ADDISON wurde nichts geändert. {anzahl} Buchungen wären entstanden:", str(ziel)]

    def _stand(self, liste: list[dict], stand: str, stapel: str) -> None:
        for v in liste:
            v["stand"], v["stapel"] = stand, stapel
        self.ablage.speichern()
