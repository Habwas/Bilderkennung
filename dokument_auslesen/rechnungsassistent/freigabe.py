"""Freigabedatei lesen und jeden Dateizugriff dagegen prüfen.

Alle anderen Module greifen nur über diese Klasse auf Dateien zu.
"""

from __future__ import annotations

import configparser
import hashlib
import ipaddress
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from datetime import date, datetime
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

from . import thunderbird
from . import optionen as optionen_modul
from . import tresor as tresor_modul
from .tresor import Tresor, TresorFehler


# Schreibt das Ollama-Einrichtungsscript: die Helfer, an die dieser Rechner Aufgaben abgeben darf.
HELFER_DATEI = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Ollama-Einrichtung" / "helfer.txt"
# Schreibt es auch: wann es zuletzt fertig durchgelaufen ist (datum=JJJJ-MM-TT), und mit welcher Ollama-Fassung.
STAND_DATEI = HELFER_DATEI.with_name("stand.txt")
MODELLNAME = re.compile(r"[A-Za-z0-9][\w.:/-]{0,99}")
# Davon hält jeder Laptop eine verschlüsselte Kopie vom letzten Start mit NAS, für unterwegs (Klaus, 22.12.2026)
KOPIE = ("zustand.json", "empfaenger.csv", "namen.csv", "konto.json", "regeln.json", "belegregeln.json")


def einrichtung_stand(datei: Path | None = None) -> date | None:
    """Tag, an dem das Ollama-Einrichtungsscript zuletzt durchlief. None: nie oder unlesbar."""
    try:
        text = (datei or STAND_DATEI).read_text(encoding="ascii")
    except (OSError, UnicodeDecodeError):
        return None
    m = re.search(r"(?m)^datum=(\d{4}-\d{2}-\d{2})\s*$", text)
    try:
        return date.fromisoformat(m[1]) if m else None
    except ValueError:
        return None


class FreigabeFehler(Exception):
    """Zugriff ist nicht freigegeben oder die Freigabedatei ist ungültig."""


def _echt(pfad) -> Path:
    """Löst Verknüpfungen und '..' auf, damit niemand die Prüfung umgeht."""
    return Path(os.path.realpath(pfad))


def _inhalt(pfad: Path) -> bytes:
    return pfad.read_bytes()


def _liegt_in(pfad, ordner) -> bool:
    return _echt(pfad).is_relative_to(_echt(ordner))


# Unterordner der Dokumentenablage mit Jahr (Klaus, 25.12.2026): „{YYYY}\\Mit.Belegnummer“, „{YYYY}“, „Belege.{YYYY}“
_JAHR = re.compile(r"\{(YYYY|JJJJ|YY|JJ)\}", re.I)


def unterordner_pruefen(text: str) -> str:
    """Liefert den Unterordner in einheitlicher Schreibweise. Das Jahr muss vorkommen: die Belegnummern beginnen jedes
    Jahr neu."""
    text = text.strip().replace("/", "\\").rstrip("\\")
    ohne = _JAHR.sub("0", text)
    if "{" in ohne or "}" in ohne:
        raise FreigabeFehler("Im Unterordner gibt es nur die Platzhalter {YYYY} und {YY} für das Jahr.")
    if ohne == text:
        raise FreigabeFehler(f"Im Unterordner fehlt das Jahr, zum Beispiel {{YYYY}}\\{text or 'Mit.Belegnummer'}. "
                             "Die Belegnummern beginnen jedes Jahr neu.")
    if any(not t.strip() or t != t.strip() or t.endswith(".") or re.search(r'[:*?"<>|;\x00-\x1f]', t) for t in ohne.split("\\")):
        raise FreigabeFehler("Im Unterordner dürfen nur Ordnernamen und {YYYY} stehen, getrennt mit \\. Ohne Laufwerk.")
    return text


def jahr_einsetzen(unterordner: str, jahr: int) -> str:
    return _JAHR.sub(lambda m: f"{int(jahr):04d}"[-len(m[1]):], unterordner)


class Freigabe:
    def __init__(self, datei):
        self.datei = Path(datei)
        cp = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=(";",))
        with open(datei, encoding="utf-8-sig") as f:
            cp.read_file(f)

        def wert(abschnitt: str, name: str) -> str:
            roh = cp.get(abschnitt, name, fallback="").strip()
            if not roh:
                raise FreigabeFehler(f"In der Freigabedatei fehlt [{abschnitt}] {name}")
            return os.path.expandvars(roh)

        def einfacher_name(abschnitt: str, name: str) -> str:
            text = wert(abschnitt, name)
            if text in (".", "..") or re.search(r'[\\/:*?"<>|]', text):
                raise FreigabeFehler(f"[{abschnitt}] {name} darf nur ein einfacher Name sein")
            return text

        self.profil = Path(wert("lesen", "thunderbird_profil"))
        self.konto = einfacher_name("lesen", "konto")
        self.ordner = einfacher_name("lesen", "ordner")
        if wert("lesen", "nur_ungelesen").lower() != "ja":
            raise FreigabeFehler("[lesen] nur_ungelesen muss 'ja' sein")

        self.belegordner = Path(wert("schreiben", "belegordner"))
        unterordner = wert("schreiben", "unterordner")
        # bis 25.12.2026 stand dort nur der Name, das Jahr setzte das Programm davor
        self.unterordner = unterordner_pruefen(unterordner if "{" in unterordner else
                                               "{YYYY}\\" + einfacher_name("schreiben", "unterordner"))

        self.datenordner = Path(wert("daten", "datenordner"))
        self.empfaengerliste = Path(wert("daten", "empfaengerliste"))
        self.zustand = Path(wert("daten", "zustand"))
        self.sitzung = self.datenordner / "sitzung.json"
        self.konto_datei = self.datenordner / "konto.json"  # eigenes Konto, auf der Seite eingegeben
        self.regeln_datei = self.datenordner / "regeln.json"  # welche Mails wohin abgelegt werden
        self.belegregeln_datei = self.datenordner / "belegregeln.json"  # welche Belege woanders landen
        self.arbeitnehmer_datei = self.datenordner / "arbeitnehmer.json"  # an wen Gehaltsabrechnungen gehen
        self.frueher_datei = self.datenordner / "belegordner_frueher.json"
        self.belegordner_frueher = self._frueher_lesen()  # (Belegordner, Unterordner), bevor Klaus ihn geändert hat
        self.scanordner_datei = self.datenordner / "scanordner.json"  # nur für dieses Windows-Konto
        self.optionen_datei = self.datenordner / "optionen.json"  # privat oder Buchhaltung, nur für dieses Windows-Konto
        self.optionen = optionen_modul.lesen(self.optionen_datei)
        self.rueckzug_datei = self.datenordner / "gemeinsam_frueher.json"  # der verlassene gemeinsame Ordner
        self.mailordner_datei = self.datenordner / "mailordner.json"  # zusätzlich zum Posteingang gelesene Ordner
        self.markierordner = self.datenordner / "thunderbird"  # Add-on, Hilfsprogramm und Aufträge (markieren.py)
        self.lohnordner = self.datenordner / "lohn"  # einzelne PDFs, bis Klaus die Mails gesendet hat
        self.helfer_bestaetigt = self.datenordner / "helfer.json"  # von Klaus bestätigte KI-Helfer
        self.modellwahl_datei = self.datenordner / "modelle.json"  # auf der Seite gewählte Modelle
        self.ollama_neueste = self.datenordner / "ollama_neueste.json"  # zuletzt nachgesehene neueste Ollama-Fassung
        self.modelle_neueste = self.datenordner / "modelle_neueste.json"  # Prüfsummen der neuesten Modellfassungen
        if not _liegt_in(self.zustand, self.datenordner):
            raise FreigabeFehler("Der Zustand muss im Datenordner liegen")
        if self.empfaengerliste.suffix.lower() != ".csv":  # darf woanders liegen, z. B. auf der NAS
            raise FreigabeFehler("Die Empfängerliste muss eine CSV-Datei sein")
        # Gelesene Namen und die Person, die Klaus dazu gewählt hat. Liegt neben der Empfängerliste.
        self.merkliste = self.empfaengerliste.with_name("namen.csv")

        # Gemeinsamer, verschlüsselter Ordner auf der NAS für alle Laptops (Klaus, 22.12.2026). Welcher, steht in
        # einrichtung.json im lokalen Datenordner, der Schlüssel dieses Laptops daneben (mit DPAPI geschützt).
        # Darin liegen Zustand, Empfängerliste, Merkliste, eigene Konten und die gesicherten Belege. Lokal bleiben
        # nur Dinge dieses Laptops: Sitzung, KI-Helfer, Modellwahl, Protokoll.
        self.einrichtung_datei = self.datenordner / "einrichtung.json"
        self.schluessel_datei = self.datenordner / "schluessel.dpapi"
        self.gemeinsam: Path | None = None
        self.verschluesselt = True  # False: Klaus hat den gemeinsamen Ordner ohne Verschlüsselung eingerichtet
        self.tresor: Tresor | None = None
        self.kopie: Tresor | None = None  # lokal, gleicher Schlüssel: KOPIE und der Ausgang (unterwegs vorgemerkt)
        self._unterwegs: tuple[float, bool] = (0.0, False)
        self.nur_lokal = False  # ausdrücklich ohne gemeinsamen Ordner
        self.einrichtung_fehler = ""
        self._einrichtung_laden()

        # Ollama auf diesem Rechner und die Helfer aus der Liste des Ollama-Einrichtungsscripts. Nur von dort:
        # die Liste können nur Admins ändern, und nur ihre Rechner haben den Netzschlüssel. Ein früherer
        # Eintrag "server" in dieser Datei zählt nicht mehr.
        from .ki import LOKAL  # erst hier, ki braucht diese Datei nicht
        self.servernamen: dict[str, str] = {}  # Adresse -> Rechnername, für die Anzeige
        self.server = [LOKAL] + [s for s in self._helfer(HELFER_DATEI) if s != LOKAL]
        self.modell = wert("ollama", "modell")
        # Darf fehlen: eigenes Modell nur für das Abschreiben gescannter Belege
        self.modell_abschreiben = cp.get("ollama", "modell_abschreiben", fallback="").strip()
        for m in (self.modell, self.modell_abschreiben):
            if m and not MODELLNAME.fullmatch(m):
                raise FreigabeFehler("Ungültiger Modellname in [ollama]")

        # Darf fehlen. Gilt nur, solange auf der Seite kein eigenes Konto eingetragen ist.
        self.auftraggeber = {n: " ".join(cp.get("auftraggeber", n, fallback="").split()) for n in ("name", "iban", "bic")}

        self.kategorien = [k.strip() for k in wert("regeln", "kategorien").split(",") if k.strip()]
        self.art_lieferant = wert("regeln", "art_lieferant")
        self.art_erstattung = wert("regeln", "art_erstattung")
        if self.art_erstattung == "Erstattung.Auslagen":  # steht in älteren Freigabedateien, sagt doppelt dasselbe (Klaus, 24.12.2026)
            self.art_erstattung = "Erstattung"
        self.belegnummer_muster = re.compile(wert("regeln", "belegnummer_muster"))

    # --- Gemeinsamer Ordner ---------------------------------------------------

    def _einrichtung_laden(self) -> None:
        try:
            daten = json.loads(self.einrichtung_datei.read_text("utf-8"))
            ordner = daten["gemeinsam"]
            if not isinstance(ordner, str):
                raise TypeError
        except FileNotFoundError:
            return
        except (OSError, ValueError, KeyError, TypeError):
            self.einrichtung_fehler = "Die Einrichtung dieses Laptops ist beschädigt. Bitte neu einrichten."
            return
        if not ordner:
            self.nur_lokal = True
            return
        self.gemeinsam = Path(ordner)  # auch ohne Schlüssel: dieser Laptop gehört schon zu diesem Ordner
        self.verschluesselt = daten.get("verschluesselt") is not False
        if not self.verschluesselt and tresor_modul.ist_verschluesselt(self.gemeinsam):
            self.einrichtung_fehler = ("Der gemeinsame Ordner ist inzwischen verschlüsselt. Bitte auf „Weiter“ klicken und "
                                       "den Hauptschlüssel eingeben.")
            return
        try:
            schluessel = tresor_modul.oeffnen(self.schluessel_datei.read_bytes()) if self.verschluesselt else None
        except (OSError, TresorFehler):
            self.einrichtung_fehler = ("Der Schlüssel dieses Laptops fehlt oder lässt sich nicht öffnen. Bitte mit dem "
                                       "Hauptschlüssel neu einrichten.")
            return
        self.tresor = Tresor(self.gemeinsam, schluessel)
        kopie = self.datenordner / ("kopie" if self.verschluesselt else "kopie-offen")
        try:
            if not tresor_modul.ist_tresor(kopie):
                tresor_modul.anlegen(kopie, schluessel)
            self.kopie = Tresor(kopie, schluessel)
        except OSError:
            self.kopie = None  # dann eben ohne unterwegs

    @property
    def vorschlag_gemeinsam(self) -> Path:
        neben = self.belegordner.parent
        return (neben / "KI.Topics" if (neben / "KI.Topics").is_dir() else neben) / "Rechnungsassistent"

    @property
    def eingerichtet(self) -> bool:
        return self.tresor is not None or self.nur_lokal

    def einrichten(self, ordner: Path | None, schluessel: bytes | None) -> None:
        """Merkt sich auf diesem Laptop den gemeinsamen Ordner und den geschützten Schlüssel. Ohne Schlüssel:
        unverschlüsselt. Ohne Ordner: nur lokal."""
        self.datenordner.mkdir(parents=True, exist_ok=True)
        if ordner is not None and schluessel is not None:
            self._lokal_ersetzen(self.schluessel_datei, tresor_modul.schuetzen(schluessel))
        self._lokal_ersetzen(self.einrichtung_datei, json.dumps(
            {"gemeinsam": str(ordner) if ordner is not None else "", "verschluesselt": schluessel is not None},
            ensure_ascii=False).encode("utf-8"))
        self.gemeinsam = self.tresor = None
        self.nur_lokal, self.einrichtung_fehler, self.verschluesselt = False, "", True
        self._einrichtung_laden()
        self._unterwegs = (0.0, False)
        self._ausgang_uebernehmen()
        try:
            self.kopie_auffrischen()  # gleich von Anfang an unterwegs nutzbar
        except OSError:
            pass

    def optionen_speichern(self, neu: optionen_modul.Optionen) -> None:
        self.daten_fortschreiben(self.optionen_datei, optionen_modul.als_text(neu))
        self.optionen = neu

    # Zurück auf diesen Laptop (Klaus, 23.12.2026)

    def lokaler_pfad(self, name: str) -> Path | None:
        """Wo eine Datei des gemeinsamen Ordners ohne ihn liegt. None: keine Datei des Programms."""
        for pfad in (self.zustand, self.konto_datei, self.regeln_datei, self.belegregeln_datei, self.arbeitnehmer_datei,
                     self.empfaengerliste, self.merkliste):
            if self.gemeinsamer_name(pfad) == name:
                return pfad
        return self.datenordner.joinpath(*name.split("/")) if name.startswith("belege/") else None

    def lokal_ablegen(self, pfad: Path, inhalt: bytes) -> None:
        """Ein anderer Stand, der dort noch liegt, wird umbenannt, nie überschrieben."""
        if not _liegt_in(pfad, self.datenordner):
            raise FreigabeFehler("Laut Freigabedatei liegt die Empfängerliste nicht auf diesem Laptop. Bitte zuerst dort "
                                 "den Pfad ändern.")
        if pfad.is_file():
            if pfad.read_bytes() == inhalt:
                return
            pfad.rename(pfad.with_name(f"{pfad.name}.vorher-{datetime.now():%Y%m%d%H%M%S%f}"))
        pfad.parent.mkdir(parents=True, exist_ok=True)
        self._lokal_ersetzen(pfad, inhalt)
        if pfad.read_bytes() != inhalt:
            raise OSError("Die Kopie ist nicht gleich")

    def kopien_beiseite(self) -> None:
        """Ein späterer gemeinsamer Ordner hat einen anderen Schlüssel und braucht eine neue Kopie für unterwegs."""
        self.kopie = None
        for ordner in (self.datenordner / "kopie", self.kopie_offen):
            if ordner.is_dir():
                ordner.rename(ordner.with_name(f"{ordner.name}.alt-{datetime.now():%Y%m%d%H%M%S%f}"))

    def verlassene_datei_loeschen(self, ordner: Path, pfad: Path, summe: str) -> None:
        """Aus dem verlassenen gemeinsamen Ordner, auf Klaus' Knopfdruck. Geprüft hat vorher umzug.verlassenen_loeschen."""
        if self.gemeinsam is not None or not (_liegt_in(pfad, ordner / tresor_modul.DATEN) or pfad == ordner / tresor_modul.KOPF):
            raise FreigabeFehler("Diese Datei darf das Programm nicht löschen")
        if hashlib.sha256(pfad.read_bytes()).hexdigest() != summe:
            raise FreigabeFehler("Die Datei hat sich inzwischen geändert")
        pfad.unlink()

    # Nachträglich verschlüsselt: die lesbaren Dateien von vorher (Klaus, 22.12.2026)

    @property
    def kopie_offen(self) -> Path:
        return self.datenordner / "kopie-offen"

    def _ausgang_uebernehmen(self) -> None:
        """Unterwegs Vorgemerktes aus der lesbaren in die verschlüsselte Kopie."""
        if not self.verschluesselt or self.kopie is None or not tresor_modul.ist_tresor(self.kopie_offen):
            return
        alt = Tresor(self.kopie_offen, None)
        for name in alt.namen("ausgang/"):
            if not self.kopie.vorhanden(name):
                self.kopie.anlegen(name, alt.lesen(name))

    def lesbare_dateien(self, gemeinsam: bool = True) -> list[Path]:
        """Im verschlüsselten Ordner und auf diesem Laptop, die Kopfdatei der lesbaren Kopie zuletzt."""
        if self.tresor is None or not self.verschluesselt:
            return []
        dateien = []
        for ordner in [self.gemeinsam / tresor_modul.DATEN] * gemeinsam + [self.kopie_offen / tresor_modul.DATEN]:
            dateien += sorted(p for p in ordner.rglob("*") if p.is_file() and p.suffix != tresor_modul.ENDUNG)
        kopf = self.kopie_offen / tresor_modul.KOPF
        return dateien + [kopf] * kopf.is_file()

    def lesbare_datei_loeschen(self, pfad: Path, inhalt: bytes) -> None:
        """Löscht eine lesbare Datei von vor dem Verschlüsseln endgültig, auf Klaus' Knopfdruck. Dass es sie
        verschlüsselt gibt, prüft vorher umzug.lesbare_loeschen."""
        orte = [self.gemeinsam / tresor_modul.DATEN, self.kopie_offen] if self.tresor and self.verschluesselt else []
        if pfad.suffix == tresor_modul.ENDUNG or not any(_liegt_in(pfad, o) for o in orte):
            raise FreigabeFehler("Diese Datei darf das Programm nicht löschen")
        if pfad.read_bytes() != inhalt:
            raise FreigabeFehler("Die Datei hat sich inzwischen geändert")
        pfad.unlink()

    def leere_kopie_entfernen(self) -> None:
        """rmdir entfernt nur leere Ordner."""
        if self.kopie_offen.is_dir():
            for ordner in [*sorted((p for p in self.kopie_offen.rglob("*") if p.is_dir()), reverse=True), self.kopie_offen]:
                try:
                    ordner.rmdir()
                except OSError:
                    pass

    @staticmethod
    def _lokal_ersetzen(pfad: Path, inhalt: bytes) -> None:
        neu = pfad.with_name(pfad.name + ".neu")
        with open(neu, "wb") as f:
            f.write(inhalt)
            f.flush()
            os.fsync(f.fileno())
        os.replace(neu, pfad)

    def gemeinsame_dateien(self) -> list[Path]:
        """Was in den gemeinsamen Ordner gehört, wie es lokal heißt (für den Umzug)."""
        dateien = [self.zustand, self.konto_datei, self.regeln_datei, self.belegregeln_datei,
                   self.arbeitnehmer_datei, self.empfaengerliste, self.merkliste]
        belege = self.datenordner / "belege"
        if belege.is_dir():
            dateien += sorted(p for p in belege.rglob("*") if p.is_file())
        return dateien

    def alte_dateien(self) -> list[Path]:
        """Unverschlüsselte Dateien von vor dem Umzug, die noch daliegen."""
        if self.tresor is None:
            return []
        return [p for p in self.gemeinsame_dateien() if os.path.isfile(p)]

    def alte_datei_loeschen(self, pfad, inhalt: bytes) -> None:
        """Löscht eine alte, unverschlüsselte Datei endgültig, auf Klaus' Knopfdruck (Klaus, 22.12.2026). Ob ihr
        Inhalt im gemeinsamen Ordner liegt, prüft vorher umzug.alte_loeschen; hier zählt, dass es eine dieser
        Dateien ist und noch genau die geprüfte."""
        if self.tresor is None or self.gemeinsamer_name(pfad) is None:
            raise FreigabeFehler("Diese Datei darf das Programm nicht löschen")
        pfad = Path(pfad)
        if pfad.read_bytes() != inhalt:
            raise FreigabeFehler("Die Datei hat sich inzwischen geändert")
        pfad.unlink()

    def leere_belegordner_entfernen(self) -> None:
        """Nach dem Löschen der alten Belege. rmdir entfernt nur leere Ordner."""
        belege = self.datenordner / "belege"
        if self.tresor is None or not belege.is_dir():
            return
        for ordner in [*sorted((p for p in belege.rglob("*") if p.is_dir()), reverse=True), belege]:
            try:
                ordner.rmdir()
            except OSError:
                pass  # nicht leer

    def gemeinsamer_name(self, pfad) -> str | None:
        """Name der Datei im gemeinsamen Ordner, None für Dateien, die auf diesem Laptop bleiben."""
        echt = _echt(pfad)
        if echt == _echt(self.empfaengerliste):
            return "empfaenger.csv"
        if echt == _echt(self.merkliste):
            return "namen.csv"
        if echt == _echt(self.zustand):
            return "zustand.json"
        if echt == _echt(self.konto_datei):
            return "konto.json"
        if echt == _echt(self.regeln_datei):
            return "regeln.json"
        if echt == _echt(self.belegregeln_datei):
            return "belegregeln.json"
        if echt == _echt(self.arbeitnehmer_datei):
            return "arbeitnehmer.json"
        if echt.is_relative_to(_echt(self.datenordner / "belege")):
            return echt.relative_to(_echt(self.datenordner)).as_posix()
        return None

    def _im_tresor(self, pfad) -> str | None:
        return self.gemeinsamer_name(pfad) if self.tresor is not None else None

    def unterwegs(self) -> bool:
        """Gemeinsamer Ordner eingerichtet, aber gerade nicht erreichbar. Kurz gemerkt: ohne NAS dauert die
        Nachfrage im Netz einige Sekunden."""
        if self.tresor is None:
            return False
        zeit, wert = self._unterwegs
        if time.monotonic() - zeit > 10:
            wert = not tresor_modul.ist_tresor(self.gemeinsam)
            self._unterwegs = (time.monotonic(), wert)
        return wert

    def _ort(self, name: str) -> Tresor:
        """Wo eine gemeinsame Datei gerade gelesen wird: unterwegs aus der Kopie dieses Laptops."""
        if name in KOPIE and self.kopie is not None and self.unterwegs():
            return self.kopie
        return self.tresor

    def kopie_auffrischen(self) -> None:
        """Mit NAS: die Kopie für unterwegs auf den Stand des gemeinsamen Ordners bringen."""
        if self.kopie is None or self.unterwegs():
            return
        for name in KOPIE:
            if (roh := self.tresor.lesen(name)) is not None:
                self.kopie.schreiben(name, roh)

    # Ausgang: unterwegs bestätigte Mails, bis sie mit NAS nachgeholt sind. Der Eintrag bleibt, als erledigt
    # vermerkt (eintrag["nachgeholt"]), die Mail darin nicht.

    @staticmethod
    def _ausgang(kennung: str) -> str:
        """Eine Message-ID enthält Zeichen, die in keinen Dateinamen passen."""
        return "ausgang/" + hashlib.sha256(kennung.encode("utf-8")).hexdigest()[:24]

    def ausgang_ablegen(self, kennung: str, eintrag: dict, original: bytes) -> None:
        if self.kopie is None:
            raise FreigabeFehler("Unterwegs vormerken geht nur mit eingerichtetem gemeinsamen Ordner.")
        ordner = self._ausgang(kennung)
        self.kopie.anlegen(f"{ordner}/mail.eml", original)
        self.kopie.anlegen(f"{ordner}/eintrag.json", json.dumps({**eintrag, "kennung": kennung},
                                                                ensure_ascii=False).encode("utf-8"))

    def ausgang(self) -> list[tuple[str, dict]]:
        """(Kennung, Eintrag) aller vorgemerkten, in der Reihenfolge des Vormerkens."""
        if self.kopie is None:
            return []
        liste = []
        for name in self.kopie.namen("ausgang/"):
            if name.endswith("/eintrag.json"):
                eintrag = json.loads(self.kopie.lesen(name))
                liste.append((eintrag["kennung"], eintrag))
        return sorted(liste, key=lambda z: z[1].get("am", ""))

    def ausgang_mail(self, kennung: str) -> bytes:
        return self.kopie.lesen(f"{self._ausgang(kennung)}/mail.eml") or b""

    def ausgang_vermerken(self, kennung: str, eintrag: dict) -> None:
        self.kopie.schreiben(f"{self._ausgang(kennung)}/eintrag.json", json.dumps(eintrag, ensure_ascii=False).encode("utf-8"))
        if eintrag.get("nachgeholt"):
            self.kopie.schreiben(f"{self._ausgang(kennung)}/mail.eml", b"")  # keine Kopie des Originals

    def modellwahl(self) -> tuple[str, str]:
        """(Modell für alles, Modell nur zum Abschreiben, leer: dasselbe). Auf der Seite gewählt geht vor
        die Freigabedatei; eine kaputte oder fremde Wahl zählt nicht."""
        try:
            daten = json.loads(self.daten_lesen(self.modellwahl_datei) or "{}")
        except (ValueError, OSError):
            daten = {}
        if not isinstance(daten, dict):
            daten = {}
        modell, abschreiben = daten.get("modell"), daten.get("modell_abschreiben", "")
        if not isinstance(modell, str) or not MODELLNAME.fullmatch(modell):
            return self.modell, self.modell_abschreiben
        if not isinstance(abschreiben, str) or abschreiben and not MODELLNAME.fullmatch(abschreiben):
            abschreiben = ""
        return modell, abschreiben

    def modellwahl_speichern(self, modell: str, abschreiben: str) -> None:
        """Leeres Modell: wieder die Modelle aus der Freigabedatei."""
        if not modell:
            self.daten_fortschreiben(self.modellwahl_datei, "{}")
            return
        if not MODELLNAME.fullmatch(modell) or abschreiben and not MODELLNAME.fullmatch(abschreiben):
            raise FreigabeFehler("Ungültiger Modellname")
        self.daten_fortschreiben(self.modellwahl_datei, json.dumps(
            {"modell": modell, "modell_abschreiben": abschreiben if abschreiben != modell else ""}, indent=1))

    def _helfer(self, datei: Path) -> list[str]:
        """Je Zeile Adresse und, wenn da, Rechnername. Fehlt die Datei oder ist eine Zeile ungültig, wird sie
        übergangen: dann rechnet nur Ollama auf diesem Rechner."""
        try:
            zeilen = datei.read_text(encoding="ascii").splitlines()
        except (OSError, UnicodeDecodeError):
            return []
        liste = []
        for z in zeilen:
            teile = z.split()
            try:
                adresse = self._server(teile[0])
            except (FreigabeFehler, IndexError):
                continue
            liste.append(adresse)
            if len(teile) > 1 and re.fullmatch(r"[\w.-]{1,40}", teile[1]):
                self.servernamen[adresse] = teile[1]
        return liste

    @staticmethod
    def _server(adresse: str) -> str:
        teile = urlsplit(adresse)
        try:
            ip = ipaddress.ip_address(teile.hostname or "")
        except ValueError:
            raise FreigabeFehler("Ollama-Server müssen als IP-Adresse angegeben sein") from None
        if teile.scheme != "http" or not ip.is_private or teile.path not in ("", "/"):
            raise FreigabeFehler("Ollama-Server müssen im Heimnetz liegen")
        if teile.username or teile.query or teile.fragment:
            raise FreigabeFehler("Ungültige Adresse für einen Ollama-Server")
        return f"http://{teile.netloc}"

    # --- Thunderbird: nur lesen ---------------------------------------------

    @property
    def postfach(self) -> Path:
        return self.profil / "ImapMail" / self.konto / self.ordner

    def mailordner(self) -> list[thunderbird.Mailordner]:
        """Alle Ordner des Postfachs außer dem Posteingang selbst, mit Unterordnern."""
        return [o for o in thunderbird.mailordner(self.profil / "ImapMail" / self.konto) if o.pfad != self.ordner]

    def mailordner_gewaehlt(self) -> list[str]:
        """Pfade der Ordner, die Klaus zusätzlich zum Posteingang lesen lässt (Klaus, 22.12.2026)."""
        try:
            liste = json.loads(self.daten_lesen(self.mailordner_datei) or "[]")
        except (OSError, ValueError):
            return []
        return [p for p in liste if isinstance(p, str)] if isinstance(liste, list) else []

    def mailordner_speichern(self, pfade: list[str]) -> None:
        self.daten_fortschreiben(self.mailordner_datei, json.dumps(pfade, ensure_ascii=False))

    def _mailordner_pfade(self, unterordner: str) -> tuple[Path, Path]:
        """(Mails, Index) des Posteingangs oder eines anderen Ordners im Postfach, geprüft."""
        konto = self.profil / "ImapMail" / self.konto
        mbox = konto / unterordner if unterordner else self.postfach
        if unterordner and not _liegt_in(mbox, konto):
            raise FreigabeFehler("Der Mailordner liegt außerhalb des Postfachs")
        msf = mbox.with_name(mbox.name + ".msf")
        for pfad in (mbox, msf):
            if not _liegt_in(pfad, self.profil):
                raise FreigabeFehler("Posteingang liegt außerhalb des freigegebenen Profils")
            if unterordner and pfad == mbox and not pfad.exists():
                continue  # leer oder nie heruntergeladen: der Index sagt, welche Mails fehlen
            if not pfad.is_file():
                raise FreigabeFehler(
                    f"{pfad.name} wurde im Thunderbird-Profil nicht gefunden. "
                    "Ist der Posteingang für die Offline-Nutzung eingerichtet?"
                )
        return mbox, msf

    def postfach_index(self, unterordner: str = "") -> bytes:
        """Der Index (.msf): welche Mails es gibt, was ungelesen ist und wo sie stehen."""
        _, msf = self._mailordner_pfade(unterordner)
        for _ in range(5):  # schreibt Thunderbird gerade am Index, gleich noch einmal
            vorher = msf.stat()
            inhalt = _inhalt(msf)
            nachher = msf.stat()
            if (vorher.st_size, vorher.st_mtime_ns) == (nachher.st_size, nachher.st_mtime_ns):
                break
            time.sleep(0.5)
        return inhalt

    @contextmanager
    def postfach_original(self, unterordner: str = ""):
        """Die Mails selbst, nur zum Lesen einzelner Stellen. None, wenn nichts heruntergeladen ist."""
        mbox, _ = self._mailordner_pfade(unterordner)
        if not mbox.exists():
            yield None
            return
        with open(mbox, "rb") as f:
            yield f

    @contextmanager
    def postfach_kopie(self, unterordner: str = ""):
        """Kopiert alle Mails eines Ordners zum Durchsuchen und räumt die Kopie wieder weg. Bei großen Ordnern langsam."""
        mbox, _ = self._mailordner_pfade(unterordner)
        self.datenordner.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="kopie-", dir=self.datenordner) as tmp:
            ziel = Path(tmp) / "INBOX"
            shutil.copyfile(mbox, ziel)
            yield ziel

    # --- Belegordner: auflisten und neu anlegen -----------------------------

    def nas_erreichbar(self) -> bool:
        return self.belegordner.is_dir()

    # --- Referenztest: nur lesen --------------------------------------------

    @property
    def referenzordner(self) -> Path:
        """Ordner „referenztest“ im Projektordner auf der NAS. Die installierte Fassung kennt den
        Projektordner aus installation.json, sonst läuft das Programm im Projektordner selbst."""
        from . import aktualisierung  # erst hier: aktualisierung braucht diese Datei nicht
        try:
            projekt = Path(json.loads((aktualisierung.PROGRAMM / aktualisierung.INFO).read_text("utf-8"))["projekt"])
        except (OSError, ValueError, KeyError, TypeError):
            projekt = aktualisierung.PROGRAMM
        return projekt / "referenztest"

    def referenz_lesen(self, name: str) -> bytes:
        """Eine PDF oder erwartet.json aus dem Referenzordner. Liest nur."""
        ordner = self.referenzordner
        ziel = ordner / name
        if not re.fullmatch(r"[\w .-]{1,100}\.(pdf|json)", name, re.IGNORECASE) or not _liegt_in(ziel, ordner):
            raise FreigabeFehler("Diese Datei gehört nicht zum Referenztest")
        return ziel.read_bytes()

    def jahresordner(self, jahr: int) -> Path:
        return self.belegordner / jahr_einsetzen(self.unterordner, jahr)

    @staticmethod
    def _jahresordner_von(ordner, unterordner: str, jahr: int) -> list[Path]:
        """Auch wie bis 25.12.2026: das Jahr stand immer davor, und „{YYYY}“ war ein Ordner, der wirklich so hieß."""
        neu = [Path(ordner) / jahr_einsetzen(unterordner, jahr)] if _JAHR.search(unterordner) else []
        return neu + ([] if "\\" in unterordner else [Path(ordner) / f"{int(jahr):04d}" / unterordner])

    def _ist_ablage(self, ordner: Path) -> bool:
        """Ist das der Ordner für fertige Belege, egal aus welchem Jahr?"""
        echt, belege = _echt(ordner), _echt(self.belegordner)
        if not echt.is_relative_to(belege):
            return False
        stuecke = _JAHR.split(self.unterordner)  # abwechselnd Text und Platzhalter
        muster = "".join(rf"\d{{{len(s)}}}" if i % 2 else re.escape(s) for i, s in enumerate(stuecke))
        return re.fullmatch(muster, str(echt.relative_to(belege)), re.I) is not None

    # Ändert Klaus den Belegordner, bleiben die alten Belege, wo sie sind. Sie zählen weiter für die Belegnummern,
    # die Suche nach doppelten und das Archiv (Klaus, 22.12.2026). Geschrieben wird nur in den aktuellen.

    def _frueher_lesen(self) -> list[tuple[str, str]]:
        try:
            liste = json.loads(self.frueher_datei.read_text("utf-8"))
            return [(str(o), str(u)) for o, u in liste]
        except (OSError, ValueError, TypeError):
            return []

    def belegordner_wechseln(self, ordner: Path, unterordner: str) -> None:
        """Nach dem Ändern der Freigabedatei auch im laufenden Programm."""
        self.belegordner, self.unterordner = ordner, unterordner

    def belegordner_merken(self) -> None:
        """Vor dem Wechsel: den jetzigen als früheren festhalten."""
        jetzt = (str(self.belegordner), self.unterordner)
        neu = [jetzt, *(x for x in self.belegordner_frueher if x != jetzt)]
        self.daten_fortschreiben(self.frueher_datei, json.dumps(neu, ensure_ascii=False))
        self.belegordner_frueher = neu

    def _jahresordner_alle(self, jahr: int) -> list[Path]:
        return list(dict.fromkeys(p for o, u in [(self.belegordner, self.unterordner), *self.belegordner_frueher]
                                  for p in self._jahresordner_von(o, u, jahr)))

    def belegnamen_alle(self, jahr: int) -> list[str]:
        """Auch die aus früheren Belegordnern."""
        namen = self.belegnamen(jahr)
        for ordner in self._jahresordner_alle(jahr)[1:]:
            try:
                with os.scandir(ordner) as eintraege:
                    namen += [e.name for e in eintraege if e.is_file()]
            except OSError:
                pass  # gibt es nicht mehr
        return namen

    def beleg_ort(self, name: str, anderswo: str = "") -> Path | None:
        """Wo ein fertiger Beleg liegt. None: nicht zu finden, etwa umbenannt. anderswo: der gemerkte Pfad, wenn er
        nach einer Regel nicht im üblichen Belegordner liegt."""
        if anderswo:
            pfad = Path(anderswo)
            if not _liegt_in(pfad, self.belegordner):
                self._kopie_erlaubt(pfad.parent)
            return pfad if pfad.suffix.lower() == ".pdf" and pfad.is_file() else None
        m = re.match(r"\d{3}\.(\d\d)\d{4}\.", name)
        if not m or re.search(r'[\\/:*?"<>|\x00-\x1f]', name):
            return None
        jahr = 2000 + int(m[1])
        for j in (jahr, jahr + 1):  # eine Kollekte vom Dezember kann erst im Januar abgelegt worden sein
            for ordner in self._jahresordner_alle(j):
                if (ordner / name).is_file():
                    return ordner / name
        return None

    def beleg_zeigen(self, name: str, anderswo: str = "") -> None:
        """Öffnet den Ordner im Explorer, der Beleg ist darin markiert."""
        if not (pfad := self.beleg_ort(name, anderswo)):
            raise FreigabeFehler("Der Beleg ist nicht zu finden. Ist die NAS verbunden, oder wurde er umbenannt?")
        subprocess.Popen(f'explorer.exe /select,"{pfad}"')

    def belegnamen(self, jahr: int) -> list[str]:
        """Nur die Dateinamen, nie die Inhalte."""
        if not self.belegordner.is_dir():
            raise FreigabeFehler("Die Dokumentenablage ist nicht erreichbar. Ist die NAS verbunden?")
        ordner = self.jahresordner(jahr)
        if not _liegt_in(ordner, self.belegordner):
            raise FreigabeFehler("Jahresordner liegt außerhalb der Dokumentenablage")
        if not ordner.is_dir():
            return []
        with os.scandir(ordner) as eintraege:
            return [e.name for e in eintraege if e.is_file()]

    def beleg_anlegen(self, jahr: int, name: str, inhalt: bytes) -> Path:
        """Legt eine neue PDF an. Gibt es den Namen schon: FileExistsError."""
        if re.search(r'[\\/:*?"<>|\x00-\x1f]', name) or not name.lower().endswith(".pdf"):
            raise FreigabeFehler("Ungültiger Dateiname für einen Beleg")
        if not self.belegordner.is_dir():
            raise FreigabeFehler("Die Dokumentenablage ist nicht erreichbar. Ist die NAS verbunden?")
        ordner = self.jahresordner(jahr)
        ziel = ordner / name
        if not _liegt_in(ziel, self.belegordner):
            raise FreigabeFehler("Ziel liegt außerhalb der Dokumentenablage")
        ordner.mkdir(parents=True, exist_ok=True)
        with open(ziel, "xb") as f:
            f.write(inhalt)
        return ziel

    def beleg_lesen(self, jahr: int, name: str, ordner: str = "") -> bytes:
        """Zum Ansehen, für gescannte Belege und für die Suche nach doppelten. Liest nur. Jahr 0: der Scan-Ordner."""
        ziel = self._scan_pfad(jahr, name, ordner)
        if re.search(r'[\\/:*?"<>|\x00-\x1f]', name) or not name.lower().endswith(".pdf") \
                or not _liegt_in(ziel, ziel.parent if jahr == 0 else self.belegordner):
            raise FreigabeFehler("Dieser Beleg darf nicht gelesen werden")
        return ziel.read_bytes()

    @staticmethod
    def ist_scan(name: str) -> bool:
        """Scans erkennt man daran, dass der Name nicht wie ein Beleg anfängt: dreistellige Nummer, Datum
        JJMMTT ohne Punkte und dann Buchstaben, etwa „183.261130.Rechnung…“. „222.pdf“ oder
        „183.30.11.2026.Kollekte.pdf“ sind also Scans."""
        if not name.lower().endswith(".pdf") or name.startswith((".", "~")):
            return False
        m = re.match(r"\d{3}\.(\d{6})\.[^\W\d_]+.*\.pdf\Z", name, re.I | re.S)
        try:
            return not m or not datetime.strptime(m[1], "%y%m%d")
        except ValueError:
            return True  # „183.261340.…“: kein Datum, also kein fertiger Beleg

    def scans(self, jahr: int) -> list[tuple[str, int, float]]:
        """(Name, Größe, Änderungszeit) der PDFs ohne Belegnummer, ohne sie zu öffnen."""
        namen = [n for n in self.belegnamen(jahr) if self.ist_scan(n)]
        ergebnis = []
        for name in sorted(namen):
            stand = (self.jahresordner(jahr) / name).stat()
            ergebnis.append((name, stand.st_size, stand.st_mtime))
        return ergebnis

    # --- Eigener Scan-Ordner (Klaus, 23.12.2026) --------------------------------

    def _scanordner_lesen(self) -> dict:
        try:
            daten = json.loads(self.scanordner_datei.read_text("utf-8"))
            return daten if isinstance(daten, dict) else {}
        except (OSError, ValueError):
            return {}

    @property
    def scanordner_alle(self) -> list[Path]:
        """Es dürfen mehrere sein (Klaus, 25.12.2026)."""
        daten = self._scanordner_lesen()
        return [Path(o) for o in [daten.get("ordner"), *(daten.get("weitere") or [])] if o]

    @property
    def scanordner(self) -> Path | None:
        return next(iter(self.scanordner_alle), None)

    @property
    def scans_in_ablage(self) -> bool:
        """Liegen neue Scans auch in der Dokumentenablage? Mit eigenen Scan-Ordnern nur, wenn sie ausdrücklich dabeisteht
        (Klaus, 25.12.2026): sonst gälten dort alte Dateien als neue Scans."""
        return not self.scanordner_alle or bool(self._scanordner_lesen().get("ablage"))

    def _scan_pfad(self, jahr: int, name: str, ordner: str = "") -> Path:
        if jahr:
            return self.jahresordner(jahr) / name
        if not (alle := self.scanordner_alle):
            raise FreigabeFehler("Es ist kein Dokumenteneingang eingestellt")
        if ordner and Path(ordner) not in alle:
            raise FreigabeFehler("Dieser Ordner gehört nicht mehr zum Dokumenteneingang")
        return (Path(ordner) if ordner else alle[0]) / name

    def scanordner_speichern(self, *gewaehlt: Path | None) -> None:
        """Die Ordner wählt Klaus. Sie dürfen auch auf dem Laptop liegen. Ist die Dokumentenablage dabei, sucht das Programm
        auch dort nach Scans; ist sie die einzige, ist das wie ohne eigenen Ordner."""
        ordner_alle, ablage = [], False
        for ordner in filter(None, gewaehlt):
            if not ordner.is_absolute() or ".." in ordner.parts or not ordner.is_dir():
                raise FreigabeFehler("Diesen Ordner gibt es nicht. Bitte den ganzen Pfad eintragen, mit Laufwerk.")
            echt, belege = _echt(ordner), _echt(self.belegordner)
            # der Belegordner, ein Jahresordner darin oder der für die fertigen Belege
            if echt == belege or echt.parent == belege and re.fullmatch(r"\d{4}", echt.name) or self._ist_ablage(ordner):
                ablage = True
            else:
                self._kopie_erlaubt(ordner, nas=False)
                if echt not in [_echt(o) for o in ordner_alle]:
                    ordner_alle.append(ordner)
        texte = [str(o) for o in ordner_alle]
        daten = {"ordner": texte[0], "weitere": texte[1:], "ablage": ablage} if texte else {}
        self.daten_fortschreiben(self.scanordner_datei, json.dumps(daten, ensure_ascii=False))

    def ordner_scans(self, ordner: Path) -> list[tuple[str, int, float]]:
        """(Name, Größe, Änderungszeit) der PDFs direkt in diesem Scan-Ordner, ohne sie zu öffnen."""
        if ordner not in self.scanordner_alle:
            return []
        with os.scandir(ordner) as eintraege:
            return sorted((e.name, e.stat().st_size, e.stat().st_mtime) for e in eintraege
                          if e.is_file() and e.name.lower().endswith(".pdf") and not e.name.startswith((".", "~")))

    def scan_entfernen(self, jahr: int, name: str, inhalt: bytes, neu: Path, neuer_inhalt: bytes, ordner: str = "") -> None:
        """Entfernt einen Scan, der unter neuem Namen im Belegordner liegt oder nach einer Regel in einem anderen Ordner.

        Das ist die einzige Stelle, an der das Programm im Belegordner etwas löscht. Beide
        Dateien werden vorher noch einmal gelesen und verglichen. Jahr 0: aus dem Scan-Ordner verschieben.
        """
        alt = self._scan_pfad(jahr, name, ordner)
        ueblich = self._ist_ablage(neu.parent)
        if jahr and not self.ist_scan(name) or _echt(alt) == _echt(neu) \
                or ueblich and self.ist_scan(neu.name) and self.optionen.belegnummern:
            raise FreigabeFehler("Diese Datei darf das Programm nicht entfernen")
        if not ueblich:
            self._kopie_erlaubt(neu.parent)
        if self.beleg_lesen(jahr, name, ordner) != inhalt or neu.read_bytes() != neuer_inhalt:
            raise FreigabeFehler("Der Scan hat sich geändert oder der neue Beleg ist nicht vollständig")
        alt.unlink()

    def scan_loeschen(self, jahr: int, name: str, inhalt: bytes, ordner: str = "") -> None:
        """Löscht einen Scan endgültig, auf Klaus' ausdrücklichen Knopfdruck (Klaus, 20.12.2026).

        Nur Scans (PDF ohne Belegnummer, seit 23.12.2026 auch jede PDF im Dokumenteneingang, Jahr 0) und nur, wenn die
        Datei noch genau die ist, die angezeigt wurde. Fertige Belege und Mails löscht das Programm nie."""
        if not (self.ist_scan(name) if jahr else name in {n for n, _, _ in self.ordner_scans(self._scan_pfad(0, name, ordner).parent)}):
            raise FreigabeFehler("Diese Datei darf das Programm nicht löschen")
        if self.beleg_lesen(jahr, name, ordner) != inhalt:
            raise FreigabeFehler("Der Scan hat sich inzwischen geändert")
        self._scan_pfad(jahr, name, ordner).unlink()

    @staticmethod
    def unveraendert(pfad: Path, summe: str) -> bool:
        return bool(summe) and pfad.is_file() and hashlib.sha256(pfad.read_bytes()).hexdigest() == summe

    def abgelegtes_loeschen(self, pfad: Path, summe: str) -> None:
        """Löscht eine Datei endgültig, die das Programm zu einer Mail selbst abgelegt hat: nur wenn Klaus beim „Wieder als
        neu markieren“ „Datei löschen“ wählt (Klaus, 23.12.2026) und sie noch genau so ist wie damals."""
        ueblich = self._ist_ablage(pfad.parent)
        if not pfad.is_absolute() or ".." in pfad.parts or ueblich and pfad.suffix.lower() != ".pdf":
            raise FreigabeFehler("Diese Datei darf das Programm nicht löschen")
        if not ueblich:
            self._kopie_erlaubt(pfad.parent)
        if not self.unveraendert(pfad, summe):
            raise FreigabeFehler("Die Datei hat sich inzwischen geändert")
        pfad.unlink()

    # --- Mails ablegen (Klaus, 22.12.2026) ------------------------------------

    def _kopie_erlaubt(self, ordner: Path, nas: bool = True) -> None:
        from . import aktualisierung  # erst hier: aktualisierung braucht diese Datei nicht
        gesperrt = [self.datenordner, self.profil, aktualisierung.PROGRAMM, self.referenzordner.parent]
        if self.gemeinsam is not None:
            gesperrt.append(self.gemeinsam)
        if any(_liegt_in(ordner, g) for g in gesperrt):
            raise FreigabeFehler("In diesen Ordner legt das Programm nichts ab, er gehört zu Programm oder Postfach.")
        echt, belege = _echt(ordner), _echt(self.belegordner)
        if nas and echt.anchor.lower() != belege.anchor.lower():
            raise FreigabeFehler(f"Der Ordner muss auf der NAS liegen, wie die Dokumentenablage ({self.belegordner.anchor}).")
        name = self.unterordner.split("\\")[-1]  # ein fester Name wie „Mit.Belegnummer“ sperrt auch, was darin liegt
        if self._ist_ablage(ordner) or "{" not in name and echt.is_relative_to(belege) and name.lower() in [
                t.lower() for t in echt.relative_to(belege).parts]:
            raise FreigabeFehler(f"In „{self.unterordner}“ liegen nur Belege mit Nummer. Bitte einen anderen Ordner wählen.")

    @staticmethod
    def fester_teil(vorlage: str) -> Path:
        """Der Teil des Ordners vor dem ersten Platzhalter. Nur was danach kommt, legt das Programm selbst an."""
        fest = Path(vorlage)
        while "{" in str(fest):
            fest = fest.parent
        return fest

    def kopie_ordner(self, vorlage: str, ordner: str) -> Path:
        """Prüft den Ordner, den Klaus eingetragen hat. `vorlage` enthält noch die Platzhalter: der Teil davor muss
        schon da sein, sonst legte ein Tippfehler neue Ordner an."""
        if not Path(vorlage).is_absolute() or ".." in Path(vorlage).parts:
            raise FreigabeFehler("Bitte den ganzen Pfad des Ordners eintragen, mit Laufwerk.")
        fest = self.fester_teil(vorlage)
        self._kopie_erlaubt(Path(ordner))
        if _echt(ordner) in [_echt(o) for o in self.scanordner_alle]:
            raise FreigabeFehler("Das ist der Dokumenteneingang. Was dort liegt, gilt als neuer Scan. Bitte einen anderen wählen.")
        if not fest.is_dir():
            raise FreigabeFehler(f"Den Ordner {fest} gibt es nicht. Ist die NAS verbunden?")
        return Path(ordner)

    def kopie_anlegen(self, ordner: Path, name: str, inhalt: bytes) -> Path:
        """Legt eine neue Datei an. Gibt es den Namen schon: FileExistsError."""
        self._kopie_erlaubt(ordner)
        ziel = ordner / name
        if re.search(r'[\\/:*?"<>|\x00-\x1f]', name) or _echt(ziel).parent != _echt(ordner):
            raise FreigabeFehler("Ungültiger Dateiname")
        ordner.mkdir(parents=True, exist_ok=True)
        with open(ziel, "xb") as f:
            f.write(inhalt)
        if ziel.read_bytes() != inhalt:
            raise OSError("Die Datei ist nicht vollständig")
        return ziel

    def ordner_zeigen(self, ordner: Path) -> None:
        """Öffnet einen Ordner mit abgelegten Mails im Explorer."""
        self._kopie_erlaubt(ordner)
        if not ordner.is_dir():
            raise FreigabeFehler(f"Den Ordner {ordner} gibt es nicht. Ist die NAS verbunden?")
        os.startfile(ordner)

    # --- Einzelne Gehaltsabrechnungen (Klaus, 22.12.2026) ----------------------

    def lohn_anlegen(self, name: str, inhalt: bytes) -> Path:
        """Eine Datei, die Thunderbird zum Senden braucht. Jede in einem eigenen neuen Ordner."""
        if not re.fullmatch(r"[\w.+\-]{1,200}\.(pdf|txt)", name):
            raise FreigabeFehler("Ungültiger Dateiname")
        self.lohnordner.mkdir(parents=True, exist_ok=True)
        ziel = Path(tempfile.mkdtemp(dir=self.lohnordner)) / name
        with open(ziel, "xb") as f:
            f.write(inhalt)
        return ziel

    def lohn_reste(self) -> list[Path]:
        """Was lohn_anlegen angelegt hat und noch daliegt."""
        return [p for p in self.lohnordner.glob("*/*") if p.suffix in (".pdf", ".txt") and p.is_file()
                and _liegt_in(p, self.lohnordner)]

    def lohn_loeschen(self, nur: str = "") -> None:
        """Nach dem Senden, auf Klaus' Knopfdruck. Nur die Dateien aus lohn_anlegen, alle oder die in diesem Ordner."""
        for p in self.lohn_reste():
            if nur and p.parent.name != nur:
                continue
            p.unlink()
            try:
                p.parent.rmdir()
            except OSError:
                pass  # nicht leer

    # --- Datenordner --------------------------------------------------------

    def _daten_pfad(self, pfad) -> Path:
        if not _liegt_in(pfad, self.datenordner) and _echt(pfad) not in (_echt(self.empfaengerliste), _echt(self.merkliste)):
            raise FreigabeFehler("Pfad liegt außerhalb des Datenordners")
        return Path(pfad)

    def daten_lesen(self, pfad) -> str | None:
        pfad = self._daten_pfad(pfad)
        if name := self._im_tresor(pfad):
            roh = self._ort(name).lesen(name)
            return None if roh is None else roh.decode("utf-8-sig")
        return pfad.read_text(encoding="utf-8-sig") if pfad.is_file() else None

    def daten_lesen_roh(self, pfad) -> bytes:
        pfad = self._daten_pfad(pfad)
        if name := self._im_tresor(pfad):
            roh = self._ort(name).lesen(name)
            if roh is None:
                raise FileNotFoundError(name)
            return roh
        return pfad.read_bytes()

    def daten_vorhanden(self, pfad) -> bool:
        pfad = self._daten_pfad(pfad)
        if name := self._im_tresor(pfad):
            return self._ort(name).vorhanden(name)
        return pfad.is_file()

    def daten_erreichbar(self, pfad) -> bool:
        """Ist der Ort dieser Datei gerade da (NAS verbunden)? Sonst darf ihr Fehlen nichts bedeuten."""
        pfad = self._daten_pfad(pfad)
        if name := self._im_tresor(pfad):
            try:
                self._ort(name).verbunden()
                return True
            except OSError:
                return False
        return pfad.parent.is_dir()

    # Kopien der Originale legte das Programm bis zum 23.12.2026 zu jedem Beleg an (Klaus: keine Kopie des Originals)

    def originale(self) -> list[Path]:
        if self.tresor is not None:
            return [self.datenordner.joinpath(*n.split("/")) for n in self.tresor.namen("belege/")]
        return sorted(p for p in (self.datenordner / "belege").rglob("*") if p.is_file())

    def original_loeschen(self, pfad: Path) -> None:
        """Auf Klaus' Knopfdruck, endgültig. Dass die Zahlungsdaten im Protokoll stehen, prüft umzug.originale_loeschen."""
        name = self.gemeinsamer_name(pfad)
        if not name or not name.startswith("belege/"):
            raise FreigabeFehler("Diese Datei darf das Programm nicht löschen")
        inhalt = self.daten_lesen_roh(pfad)
        if self._im_tresor(pfad):
            self.tresor.loeschen(name, inhalt)
        if pfad.is_file() and pfad.read_bytes() == inhalt:  # auch der Rest von vor dem gemeinsamen Ordner
            pfad.unlink()
            for ordner in list(pfad.parents)[:len(name.split("/")) - 1]:
                try:
                    ordner.rmdir()
                except OSError:
                    break

    def belegdaten(self) -> list[Path]:
        """Die daten.json aller gesicherten Belege, lesbar über daten_lesen."""
        if self.tresor is not None:
            return [self.datenordner.joinpath(*n.split("/")) for n in self.tresor.namen("belege/")
                    if re.fullmatch(r"belege/[^/]+/[^/]+/daten\.json", n)]
        return sorted((self.datenordner / "belege").glob("*/*/daten.json"))

    def daten_anlegen(self, pfad, inhalt: bytes) -> Path:
        """Neue Datei im Datenordner, überschreibt nie."""
        pfad = self._daten_pfad(pfad)
        if name := self._im_tresor(pfad):
            self.tresor.anlegen(name, inhalt)
            return pfad
        pfad.parent.mkdir(parents=True, exist_ok=True)
        with open(pfad, "xb") as f:
            f.write(inhalt)
        return pfad

    def daten_fortschreiben(self, pfad, text: str) -> None:
        """Nur für die eigenen Dateien des Programms (Zustand, Empfängerliste, Merkliste, Sitzung, eigenes Konto).

        Schreibt erst daneben und tauscht dann aus, damit nie eine halbe Datei bleibt.
        """
        if _echt(pfad) not in [_echt(p) for p in (self.zustand, self.empfaengerliste, self.merkliste, self.sitzung,
                                                           self.konto_datei, self.regeln_datei, self.belegregeln_datei,
                                                           self.arbeitnehmer_datei,
                                                           self.helfer_bestaetigt, self.mailordner_datei, self.frueher_datei,
                                                           self.optionen_datei, self.scanordner_datei, self.rueckzug_datei,
                                                           self.modellwahl_datei, self.ollama_neueste,
                                                           self.modelle_neueste)]:
            raise FreigabeFehler("Diese Datei darf das Programm nicht ändern")
        pfad = self._daten_pfad(pfad)
        if name := self._im_tresor(pfad):
            if self.unterwegs():
                raise OSError("Unterwegs geht das erst wieder mit NAS.")
            self.tresor.schreiben(name, text.encode("utf-8"))
            if name in KOPIE and self.kopie is not None:
                try:
                    self.kopie.schreiben(name, text.encode("utf-8"))
                except OSError:
                    pass  # die Kopie frischt der nächste Start auf
            return
        pfad.parent.mkdir(parents=True, exist_ok=True)
        neu = pfad.with_name(pfad.name + ".neu")
        with open(neu, "w", encoding="utf-8", newline="") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(neu, pfad)
