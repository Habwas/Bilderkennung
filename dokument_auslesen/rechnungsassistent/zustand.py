"""Bearbeitete Mails, frühere Zahlungen und die Empfängerliste."""

from __future__ import annotations

import csv
import io
import json
import re
import secrets
import threading
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from . import pruefung
from .freigabe import Freigabe


class ZustandFehler(Exception):
    pass


class Zustand:
    def __init__(self, freigabe: Freigabe):
        self._f = freigabe
        self._schloss = threading.RLock()
        self.mails: dict[str, dict] = {}
        self.zahlungen: list[dict] = []
        # Unterwegs bestätigt, noch nicht auf der NAS (Freigabe.ausgang): Kennung -> Zahlung oder None
        self.vorgemerkt: dict[str, dict | None] = {}
        self.auffrischen()

    def auffrischen(self) -> None:
        """Neu lesen: ein anderer Laptop kann inzwischen etwas erledigt haben. Vor jedem Speichern, damit dessen
        Einträge nicht überschrieben werden."""
        with self._schloss:
            text = self._f.daten_lesen(self._f.zustand)
            try:
                daten = json.loads(text) if text else {}
                mails, zahlungen = daten.get("mails", {}), daten.get("zahlungen", [])
                if not isinstance(mails, dict) or not isinstance(zahlungen, list):
                    raise ValueError
            except (ValueError, AttributeError):
                # Nie mit leerem Zustand weitermachen, sonst fehlt die Doppelzahlungs-Warnung.
                raise ZustandFehler("zustand.json ist beschädigt. Bitte prüfen, bevor es weitergeht.") from None
            self.mails, self.zahlungen = mails, zahlungen

    def _speichern(self) -> None:
        text = json.dumps({"mails": self.mails, "zahlungen": self.zahlungen}, ensure_ascii=False, indent=2)
        self._f.daten_fortschreiben(self._f.zustand, text)

    def erledigt(self) -> set[str]:
        with self._schloss:
            return set(self.mails) | set(self.vorgemerkt)

    def _alle_zahlungen(self) -> list[dict]:
        return self.zahlungen + [z for z in self.vorgemerkt.values() if z]

    def ausgeblendet(self) -> set[str]:
        """Was in der Übersicht nicht mehr erscheint: jede abgehakte Mail, ein Scan aber nur, wenn aus ihm ein Beleg
        wurde. Einen Scan zu ignorieren gibt es nicht (Klaus, 20.12.2026): solange die Datei daliegt, wird er gezeigt."""
        with self._schloss:
            return {k for k, m in self.mails.items() if not k.startswith("scan:") or m.get("beleg")} | set(self.vorgemerkt)

    def belege(self) -> list[tuple[str, dict]]:
        """(Kennung, Eintrag) aller Mails, zu denen es einen Beleg gibt, neueste zuerst. Auch ohne PDF bestätigte (ohne_pdf)."""
        with self._schloss:
            liste = [(k, m) for k, m in self.mails.items() if m.get("beleg") or m.get("ohne_pdf")]
        return sorted(reversed(liste), key=lambda z: z[1].get("am", ""), reverse=True)

    def ohne_beleg(self) -> list[tuple[str, dict]]:
        """(Kennung, Eintrag) aller Mails und Scans, die ohne Beleg abgehakt wurden, neueste zuerst. Auch die aus der
        Liste entfernten (versteckt)."""
        with self._schloss:
            liste = [(k, m) for k, m in self.mails.items() if not m.get("beleg") and not m.get("ohne_pdf")]
        return sorted(reversed(liste), key=lambda z: z[1].get("am", ""), reverse=True)

    def daten_ergaenzen(self, daten: dict[str, dict]) -> None:
        """Zahlungsdaten älterer Belege, die bisher neben der Kopie der Mail standen."""
        with self._schloss:
            self.auffrischen()
            neu = {k: d for k, d in daten.items() if k in self.mails and "daten" not in self.mails[k]}
            if neu:
                self.mails |= {k: {**self.mails[k], "daten": d} for k, d in neu.items()}
                self._speichern()

    def zuruecknehmen(self, kennung: str) -> bool:
        """Ein Abhaken ohne Beleg rückgängig machen. Einträge mit Beleg bleiben."""
        with self._schloss:
            self.auffrischen()
            if kennung not in self.mails or self.mails[kennung].get("beleg") or self.mails[kennung].get("ohne_pdf"):
                return False
            del self.mails[kennung]
            self._speichern()
            return True

    def wieder_neu(self, kennung: str) -> str:
        """Eine Bestätigung zurücknehmen (Klaus, 23.12.2026): die Mail gilt wieder als offen. Der alte Eintrag bleibt unter
        einer eigenen Kennung im Protokoll, seine PDF liegt ja noch da. Auch die Zahlung bleibt: vielleicht ist sie schon
        überwiesen, dann warnt die Suche nach doppelten Zahlungen. Liefert die neue Kennung des alten Eintrags, sonst ""."""
        with self._schloss:
            self.auffrischen()
            alt = self.mails.get(kennung)
            if not alt or kennung.startswith("scan:") or alt.get("zurueck") or not (alt.get("beleg") or alt.get("ohne_pdf")):
                return ""
            neu = f"zurueck:{secrets.token_hex(4)}:{kennung}"
            vorher, jetzt = self.mails, datetime.now().isoformat(timespec="seconds")
            self.mails = {(neu if k == kennung else k):
                          {**m, "zurueck": kennung, "zurueck_am": jetzt} if k == kennung else m for k, m in vorher.items()}
            try:
                self._speichern()
            except Exception:
                self.mails = vorher
                raise
            return neu

    def datei_weg(self, kennung: str) -> None:
        """Die PDF zu einem ungültigen Beleg ist gelöscht."""
        with self._schloss:
            self.auffrischen()
            if kennung in self.mails:
                self.mails[kennung] = {**self.mails[kennung], "datei_weg": True}
                self._speichern()

    def zurueckgenommen(self, kennung: str) -> list[dict]:
        with self._schloss:
            return [m for m in self.mails.values() if m.get("zurueck") == kennung]

    def verstecken(self, kennungen: set[str], versteckt: bool = True) -> None:
        """Einträge aus der Liste im Archiv nehmen oder zurückholen (Klaus, 22.12.2026). Gemerkt bleiben sie:
        sonst stünde eine noch ungelesene Mail wieder in der Übersicht, und
        die Suche nach doppelten Rechnungen braucht die Belege."""
        with self._schloss:
            self.auffrischen()
            vorher = self.mails
            self.mails = {k: {**{n: w for n, w in m.items() if n != "versteckt"}, **({"versteckt": True} if versteckt else {})}
                          if k in kennungen else m for k, m in vorher.items()}
            if self.mails == vorher:
                return
            try:
                self._speichern()
            except Exception:
                self.mails = vorher
                raise

    def aufraeumen(self, grenze: date) -> None:
        """Einträge ohne Beleg von vor diesem Tag endgültig vergessen (Klaus, 22.12.2026: nach 4 Monaten). Belege und
        Zahlungen bleiben: daran hängt die Warnung vor doppelten Zahlungen."""
        with self._schloss:
            self.auffrischen()
            vorher = self.mails
            self.mails = {k: m for k, m in vorher.items()
                          if m.get("beleg") or m.get("ohne_pdf") or not m.get("am") or m["am"][:10] >= grenze.isoformat()}
            if self.mails == vorher:
                return
            try:
                self._speichern()
            except Exception:
                self.mails = vorher
                raise

    def merken(self, kennung: str, status: str, zahlung: dict | None = None, **angaben) -> None:
        with self._schloss:
            self.auffrischen()
            jetzt = datetime.now().isoformat(timespec="seconds")
            self.mails[kennung] = {"status": status, "am": jetzt, **angaben}
            if zahlung:
                self.zahlungen.append({**zahlung, "am": jetzt})
            self._speichern()

    @staticmethod
    def _gleiche_rechnung(z: dict, rechnungsnummer: str, zweck: str) -> bool | None:
        """None: lässt sich nicht sagen, weil auf einer Seite Nummer und Verwendungszweck fehlen. Zahlungen von vor dem
        25.12.2026 haben nur die Nummer, sie steht meist auch im Verwendungszweck."""
        eng = lambda t: pruefung.normalisiert(t).replace(" ", "")
        nummern = [eng(rechnungsnummer), eng(z.get("rechnungsnummer", ""))]
        if all(nummern):
            neu, alt = [nummern[0]], [nummern[1]]
        else:
            neu, alt = ([t for t in (n, eng(pruefung.ohne_beleg(w))) if t] for n, w in zip(nummern, (zweck, z.get("zweck", ""))))
        return any(a in b or b in a for a in neu for b in alt) if neu and alt else None

    def schon_gezahlt(self, iban: str, betrag: Decimal, rechnungsnummer: str, zweck: str) -> str:
        """Der Tag („05.12.2026“), an dem dieser Betrag zu derselben Rechnung bestätigt wurde, sonst leer. Nur sicher
        gleiche Rechnungen, zurückgenommene Bestätigungen zählen nicht."""
        with self._schloss:
            zurueck = {m.get("am") for m in self.mails.values() if m.get("zurueck")}
        tage = [z["am"] for z in self.doppelte(iban, betrag, rechnungsnummer, zweck)
                if z.get("am") and z["am"] not in zurueck and self._gleiche_rechnung(z, rechnungsnummer, zweck)]
        return f"{max(tage)[8:10]}.{max(tage)[5:7]}.{max(tage)[:4]}" if tage else ""

    def doppelte(self, iban: str, betrag: Decimal | None, rechnungsnummer: str, zweck: str = "") -> list[dict]:
        """Frühere Zahlungen mit gleicher IBAN, gleichem Betrag und gleicher Rechnungsnummer oder, wo sie fehlt, gleichem
        Verwendungszweck (Klaus, 25.12.2026). Fehlt beides, reichen IBAN und Betrag für eine Warnung."""
        treffer = []
        for z in self._alle_zahlungen():
            if z["iban"] != pruefung.iban_kompakt(iban) or betrag is None or Decimal(z["betrag"]) != betrag:
                continue
            if self._gleiche_rechnung(z, rechnungsnummer, zweck) is not False:
                treffer.append(z)
        return treffer

    def iban_stand(self, name: str, iban: str, adresse: str = "") -> tuple[str, dict | None]:
        """Ist die IBAN bekannt (Klaus, 23.12.2026)? ("bekannt" | "neu" | "geaendert", letzte Zahlung dazu).

        Verglichen wird mit den Zahlungen an denselben Namen (ohne Rechtsform), sonst mit denen zu Mails derselben
        Adresse. Kamen von ihr Rechnungen verschiedener Empfänger, leitet sie nur weiter und zählt nicht. Zurückgenommene
        Bestätigungen zählen auch nicht: vielleicht war gerade die IBAN falsch."""
        with self._schloss:
            zurueck = {m.get("am") for m in self.mails.values() if m.get("zurueck")}
            alle = [z for z in self._alle_zahlungen() if not z.get("am") or z["am"] not in zurueck]
        iban, kern, adresse = pruefung.iban_kompakt(iban), pruefung.namenskern(name), adresse.strip().lower()
        fruehere = [z for z in alle if kern and pruefung.namenskern(z["empfaenger"]) == kern]
        if not fruehere and adresse:
            fruehere = [z for z in alle if z.get("adresse") == adresse]
            if len({pruefung.namenskern(z["empfaenger"]) for z in fruehere}) > 1:
                fruehere = []
        gleiche = [z for z in fruehere or alle if z["iban"] == iban]
        if gleiche:
            return "bekannt", gleiche[-1]
        return ("geaendert", fruehere[-1]) if fruehere else ("neu", None)


class Merkliste:
    """namen.csv: wie ein Name auf einem Beleg gelesen wurde und welche Person Klaus dazu gewählt hat.

    Spalten gelesen;person. Im gemeinsamen Ordner ist sie verschlüsselt: falsche Einträge entfernt Klaus auf der
    Seite „Empfängerliste“."""

    def __init__(self, freigabe: Freigabe):
        self._f = freigabe
        self._schloss = threading.Lock()
        self.eintraege: dict[str, str] = {}
        self.laden()

    def laden(self) -> None:
        try:
            text = self._f.daten_lesen(self._f.merkliste) or ""
        except (OSError, UnicodeDecodeError):
            text = ""
        self.eintraege = self.auslesen(text)

    @staticmethod
    def auslesen(text: str) -> dict[str, str]:
        eintraege = {}
        for zeile in csv.DictReader(io.StringIO(text), delimiter=";"):
            gelesen = pruefung.normalisiert((zeile.get("gelesen") or ""))
            if gelesen and (zeile.get("person") or "").strip():
                eintraege[gelesen] = pruefung.einzeilig(zeile["person"])
        return eintraege

    def finde(self, gelesen: str) -> str | None:
        return self.eintraege.get(pruefung.normalisiert(gelesen))

    def merken(self, gelesen: str, person: str) -> bool:
        """Liefert, ob ein neuer Eintrag dazukam. Bestehende Einträge ändert nur Klaus von Hand."""
        schluessel = pruefung.normalisiert(gelesen)
        if not schluessel or schluessel == pruefung.normalisiert(person):
            return False
        with self._schloss:
            self.laden()  # ein anderer Rechner könnte inzwischen etwas eingetragen haben
            if schluessel in self.eintraege:
                return False
            if not self.eintraege:
                try:
                    if self._f.daten_lesen(self._f.merkliste):
                        return False  # Datei da, aber nicht lesbar: nie überschreiben
                except (OSError, UnicodeDecodeError):
                    return False  # nicht erreichbar: nie überschreiben
            self._schreiben({**self.eintraege, schluessel: person})
            return True

    def _schreiben(self, neu: dict[str, str]) -> None:
        puffer = io.StringIO()
        schreiber = csv.writer(puffer, delimiter=";", lineterminator="\r\n")
        schreiber.writerow(["gelesen", "person"])
        for g, p in neu.items():
            schreiber.writerow([g, p])
        self._f.daten_fortschreiben(self._f.merkliste, "\ufeff" + puffer.getvalue())
        self.eintraege = neu

    def entfernen(self, gelesen: str) -> bool:
        """Nur auf Klaus' Knopfdruck. Liefert, ob es den Eintrag noch gab."""
        with self._schloss:
            self.laden()
            if gelesen not in self.eintraege:
                return False
            self._schreiben({g: p for g, p in self.eintraege.items() if g != gelesen})
            return True


@dataclass(frozen=True)
class Person:
    name: str
    iban: str
    bic: str = ""


class Empfaengerliste:
    """empfaenger.csv mit den Spalten name;iban;bic (bic darf fehlen)."""

    def __init__(self, freigabe: Freigabe):
        self._f = freigabe
        self._schloss = threading.Lock()
        self.personen: list[Person] = []
        self.probleme: list[str] = []
        self.fehlt = False  # es gibt noch keine Liste
        self.laden()

    @property
    def nach_nachname(self) -> list[Person]:
        """Zum Anzeigen nach Nachnamen sortiert (Klaus, 20.12.2026): „Erika Muster“ unter M, „Muster, Erika“
        ebenso. Die Datei behält ihre Reihenfolge."""
        def schluessel(p: Person) -> tuple[str, str]:
            name = pruefung.einzeilig(p.name)
            nachname = name.split(",", 1)[0] if "," in name else (name.split() or [""])[-1]
            return pruefung.normalisiert(nachname), pruefung.normalisiert(name)
        return sorted(self.personen, key=schluessel)

    def laden(self) -> None:
        pfad = self._f.empfaengerliste
        try:
            text = self._f.daten_lesen(pfad)
            weg = text is None and not self._f.daten_erreichbar(pfad)
        except (OSError, UnicodeDecodeError):
            weg = True
        if weg:  # nicht mit einer leeren Liste verwechseln
            self.personen, self.fehlt = [], False
            self.probleme = ["Die Empfängerliste ist nicht lesbar. Ist die NAS verbunden? Danach „Neu einlesen“."]
            return
        self.fehlt = text is None
        self.personen, self.probleme = self.auslesen(text or "")

    @staticmethod
    def auslesen(text: str) -> tuple[list[Person], list[str]]:
        """(Personen, Probleme)."""
        erste = text.split("\n", 1)[0]
        leser = csv.DictReader(io.StringIO(text), delimiter=";" if ";" in erste else ",")
        personen, probleme = [], []
        for nummer, zeile in enumerate(leser, start=2):
            werte = {(k or "").strip().lower(): (v or "").strip() for k, v in zeile.items() if isinstance(v, str)}
            name, iban = pruefung.einzeilig(werte.get("name", "")), pruefung.iban_kompakt(werte.get("iban", ""))
            if not name and not iban:
                continue
            if not name or not pruefung.iban_gueltig(iban):
                probleme.append(f"Empfängerliste, Zeile {nummer}: Name fehlt oder IBAN ist ungültig.")
                continue
            personen.append(Person(name, iban, pruefung.iban_kompakt(werte.get("bic", ""))))
        return personen, probleme

    def finde(self, name: str) -> Person | None:
        """Genau eine Person mit diesem Namen, egal in welcher Reihenfolge der Wörter."""
        gesucht = set(pruefung.normalisiert(name).split())
        treffer = [p for p in self.personen if set(pruefung.normalisiert(p.name).split()) == gesucht]
        return treffer[0] if gesucht and len(treffer) == 1 else None

    @staticmethod
    def _person(name: str, iban: str, bic: str) -> Person:
        name, iban, bic = pruefung.einzeilig(name), pruefung.iban_kompakt(iban), pruefung.iban_kompakt(bic)
        if not name or not pruefung.iban_gueltig(iban):
            raise ZustandFehler("Für die Empfängerliste braucht es einen Namen und eine gültige IBAN.")
        if bic and not re.fullmatch(r"[A-Z]{6}[A-Z0-9]{2}([A-Z0-9]{3})?", bic):
            raise ZustandFehler("Die BIC ist ungültig. Das Feld darf auch leer bleiben.")
        return Person(name, iban, bic)

    def _vorher_laden(self, was: str) -> None:
        """Immer frisch von der NAS, und nie über eine Liste schreiben, die gerade nicht lesbar war."""
        self.laden()
        if self.probleme:
            raise ZustandFehler(f"Nicht {was}. {self.probleme[0]}")
        if self.fehlt and self._daten_vorhanden():  # NAS kam gerade erst zurück: nie überschreiben
            raise ZustandFehler("Die Empfängerliste war kurz nicht erreichbar. Bitte noch einmal versuchen.")

    def _daten_vorhanden(self) -> bool:
        try:
            return self._f.daten_vorhanden(self._f.empfaengerliste)
        except OSError:
            return True  # nicht erreichbar: lieber nicht schreiben

    def _schreiben(self, personen: list[Person]) -> None:
        puffer = io.StringIO()
        schreiber = csv.writer(puffer, delimiter=";", lineterminator="\r\n")
        schreiber.writerow(["name", "iban", "bic"])
        for p in personen:
            schreiber.writerow([p.name, p.iban, p.bic])
        self._f.daten_fortschreiben(self._f.empfaengerliste, "\ufeff" + puffer.getvalue())
        self.personen = list(personen)

    def _doppelt(self, name: str, ausser: str = "") -> bool:
        return any(pruefung.normalisiert(p.name) == pruefung.normalisiert(name) and p.name != ausser
                   for p in self.personen)

    def aufnehmen(self, name: str, iban: str, bic: str = "") -> Person:
        """Nur nach Klaus' eigenem Haken aufrufen."""
        person = self._person(name, iban, bic)
        with self._schloss:
            self._vorher_laden("aufgenommen")
            if self._doppelt(person.name):
                raise ZustandFehler("Diese Person steht schon in der Empfängerliste. Ändern geht unter „Empfängerliste“.")
            self._schreiben([*self.personen, person])
            return person

    def aendern(self, alt: str, name: str, iban: str, bic: str = "") -> Person:
        """Nur auf Klaus' Knopfdruck auf der Seite „Empfängerliste“."""
        person = self._person(name, iban, bic)
        with self._schloss:
            self._vorher_laden("geändert")
            if not any(p.name == alt for p in self.personen):
                raise ZustandFehler(f"„{alt}“ steht nicht mehr in der Empfängerliste. Bitte die Seite neu laden.")
            if self._doppelt(person.name, ausser=alt):
                raise ZustandFehler("Eine andere Person heißt schon so.")
            self._schreiben([person if p.name == alt else p for p in self.personen])
            return person

    def entfernen(self, alt: str) -> None:
        """Nur auf Klaus' Knopfdruck auf der Seite „Empfängerliste“."""
        with self._schloss:
            self._vorher_laden("entfernt")
            if not any(p.name == alt for p in self.personen):
                raise ZustandFehler(f"„{alt}“ steht nicht mehr in der Empfängerliste. Bitte die Seite neu laden.")
            self._schreiben([p for p in self.personen if p.name != alt])
