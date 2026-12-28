"""ADDISON Direkt über die Edge-Erweiterung bedienen, in der Seite, in der der Mensch schon angemeldet ist.

Das Programm wartet auf 127.0.0.1 auf die Erweiterung. Ein zufälliger Schlüssel, der nur in deren Ordner steht, hält
andere Programme und Webseiten fern. Hier wird entschieden und gewartet, die Erweiterung macht nur einzelne Handgriffe.
"""

from __future__ import annotations

import base64
import http.server
import itertools
import json
import queue
import re
import secrets
import shutil
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import bericht, kategorien
from .erkennen import ENDUNGEN
from .portal import _ENDUNG, PortalFehler, auswahl_finden, einstellungen, merken, ziel_finden

ORDNER = Path(__file__).resolve().parent.parent / "edge_erweiterung"
WARTEN = 10.0
LIEGEN_LASSEN = 90.0  # so lange bleibt ein Download liegen, weil Edge ihn oft gleich in Adobe öffnet
VERLOREN = 45.0  # Sekunden ohne Lebenszeichen der Erweiterung


class _Seite:
    """So sieht der Fehlerbericht die Seite."""

    url = "http"

    def __init__(self, e: "Erweiterung"):
        self.frames, self._e = [self], e

    def evaluate(self, _js: str) -> list[dict]:
        return [z for r in self._e.ruf("aufbau") for z in r["wert"]]


class Erweiterung:
    def __init__(self, abbruch=lambda: False):
        self.abbruch = abbruch
        self.punkte = einstellungen().get("punkte", "")
        self.auftraege: queue.Queue = queue.Queue()
        self.antworten: queue.Queue = queue.Queue()
        self.nummern, self.zuletzt, self.verbunden, self.zu, self.gruss = itertools.count(1), 0.0, threading.Event(), False, {}
        self._gefragt = False
        # Eigene Downloads, die noch gelöscht werden müssen, auch vom letzten Mal: [Nummer, Datei, Zeitpunkt]
        self.geladen: list[list] = einstellungen().get("geladen", [])
        self.schluessel = secrets.token_urlsafe(32)
        ich = self

        class Anfrage(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                laenge = int(self.headers.get("content-length") or 0)
                erlaubt = secrets.compare_digest(self.headers.get("X-Schluessel", "").encode(), ich.schluessel.encode())
                if not erlaubt or self.headers.get("host", "").split(":")[0] != "127.0.0.1" or laenge > 200_000_000:
                    self.send_error(403)
                    return
                daten = json.loads(self.rfile.read(laenge) or b"{}")
                ich.zuletzt = time.monotonic()
                antwort: dict = {}
                if self.path == "/hallo":
                    ich.gruss = daten
                    ich.verbunden.set()
                elif self.path == "/antwort":
                    ich.antworten.put(daten)
                elif self.path == "/auftrag":
                    try:
                        antwort = {"was": "ende"} if ich.zu else ich.auftraege.get(timeout=10)
                    except queue.Empty:
                        antwort = {"was": "nichts"}
                    ich.zuletzt = time.monotonic()
                inhalt = json.dumps(antwort).encode()
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(inhalt)))
                self.end_headers()
                self.wfile.write(inhalt)

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Anfrage)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.datei = ORDNER / "verbindung.json"
        self.datei.write_text(json.dumps({"port": self.server.server_port, "schluessel": self.schluessel}), "utf-8")

    @property
    def kontext(self):
        return self

    @property
    def pages(self) -> list:
        return [_Seite(self)]

    def verbinden(self, melden=lambda text: None) -> None:
        bericht.schritt("wartet")
        soll = json.loads((ORDNER / "manifest.json").read_text("utf-8"))["version"]
        while True:
            while not self.verbunden.wait(0.3):
                if self.abbruch():
                    raise PortalFehler("Angehalten.")
            self.verbunden.clear()
            if self.gruss.get("version") != soll:
                raise PortalFehler("Die Erweiterung in Edge ist noch die alte. Bitte edge://extensions öffnen, bei „Steuerakte sortieren“ auf „Neu laden“ "
                                   "klicken, die ADDISON-Seite mit F5 neu laden und wieder auf Start klicken.")
            if not self.gruss.get("fremd") or self._gefragt:
                break
            self._gefragt = True  # nur einmal: Wer ablehnt, soll trotzdem weiterkommen
            bericht.schritt("Eingebettete Seite braucht Erlaubnis")
            text = "Bitte noch einmal auf das Symbol „Steuerakte sortieren“ klicken und die Frage von Edge mit „Zulassen“ beantworten."
            melden(text)
            self.ruf("hinweis", text)
        self.ruf("hinweis", "")
        bericht.schritt("Erweiterung verbunden")

    def schliessen(self) -> None:
        if self.zuletzt:
            self.aufraeumen(0)
        self.zu = True
        self.auftraege.put({"was": "ende"})
        time.sleep(0.5)
        self.server.shutdown()
        self.server.server_close()

    def aufraeumen(self, alter: float = LIEGEN_LASSEN) -> None:
        """Löscht die eigenen Downloads. Was Adobe noch offen hält, kommt beim nächsten Mal dran."""
        rest = []
        for i, (nr, datei, zeit) in enumerate(self.geladen):
            try:
                weg = time.time() - zeit >= alter and self._auftrag(was="download_weg", id=nr, datei=datei)
            except PortalFehler:
                rest += self.geladen[i:]
                break
            if not weg:
                rest.append([nr, datei, zeit])
        self.geladen = rest
        merken(geladen=rest)

    def pause(self, sekunden: float) -> None:
        time.sleep(sekunden)

    # --- Aufträge ---

    def _auftrag(self, **a):
        if time.monotonic() - self.zuletzt > VERLOREN:
            raise PortalFehler("Die Verbindung zu Edge ist abgerissen. Bitte neu auf Start und dann auf das Symbol in Edge klicken.")
        nr = next(self.nummern)
        self.auftraege.put({"nr": nr, **a})
        ende = time.monotonic() + 30
        while time.monotonic() < ende:
            try:
                r = self.antworten.get(timeout=1)
            except queue.Empty:
                continue
            if r.get("nr") != nr:
                continue  # verspätete Antwort auf einen aufgegebenen Auftrag
            if "fehler" in r:
                if re.search(r"(?i)cannot access|permission|no tab", r["fehler"]):
                    raise PortalFehler("Edge gibt die Seite nicht mehr frei. Bitte neu auf Start und dann auf das Symbol in Edge klicken.")
                return None  # z. B. weil die Seite gerade neu lädt
            return r.get("ergebnis")
        raise PortalFehler("Edge antwortet nicht.")

    def ruf(self, name: str, *werte, rahmen: int | None = None) -> list[dict]:
        """Ein Handgriff aus seite.js, ohne rahmen in allen Rahmen der Seite."""
        return self._auftrag(was="seite", name=name, werte=list(werte), rahmen=rahmen) or []

    def _bis(self, frage, sekunden: float = WARTEN):
        ende = time.monotonic() + sekunden
        while True:
            if ergebnis := frage():
                return ergebnis
            if time.monotonic() > ende:
                return None
            time.sleep(0.25)

    # --- Die Liste ---

    def _liste(self) -> tuple[int, list[str]] | None:
        r = self.ruf("karten", self.punkte) if self.punkte else []
        return (r[0]["rahmen"], r[0]["wert"]) if r else None

    def lernen(self, abbruch=lambda: False, sekunden: float = 300, melden=lambda text: None) -> None:
        """Wartet auf den ersten Klick auf die drei Punkte und sagt in Edge und im Programm, woran es hängt."""
        def sagen(text: str) -> None:
            melden(text)
            self.ruf("hinweis", text)

        bericht.schritt("Warte auf Klick auf die drei Punkte")
        self.ruf("gelernt")  # ab hier hört die Seite auf Klicks
        if self.ruf("menue_da", "Verschieben"):
            self.ruf("escape")  # zu früh geöffnet: schließen, damit der nächste Klick zählt
        sagen("Bitte jetzt bei einem Beleg einmal auf die drei Punkte (⋮) klicken.")
        start, berichte, erinnert = time.monotonic(), 0, False
        while time.monotonic() - start < sekunden and not abbruch():
            if r := self.ruf("gelernt"):
                sel = r[0]["wert"]
                menue = self._bis(lambda: self.ruf("menue_da", "Verschieben") and self.ruf("menue_da", "Herunterladen"), 3)
                self.punkte = sel if menue else ""
                if menue and self._liste():
                    merken(punkte=sel)
                    self.ruf("escape")
                    self.ruf("hinweis", "")
                    time.sleep(0.4)
                    return
                self.punkte = ""
                grund = "Belege neben den drei Punkten nicht lesbar" if menue else "Menü nach dem Klick nicht erkannt"
                if berichte < 3:
                    berichte += 1
                    self._diagnose(grund, sel)
                sagen(f"Klick gesehen, aber: {grund}. Waren es die drei Punkte bei einem Beleg? Sonst bitte noch einmal. "
                      "Falls es wieder nicht geht: im Programm auf „Fehlerbericht“.")
            elif not erinnert and time.monotonic() - start > 40:
                erinnert = True
                self._diagnose("Seit 40 Sekunden kein Klick angekommen", "")
                sagen("Es kommt kein Klick an. Bitte die Seite mit F5 neu laden, im Programm neu auf Start und dann in genau diesem Tab auf das Symbol klicken.")
            bericht.schritt("Warte auf Klick auf die drei Punkte")
            time.sleep(0.3)
        self.ruf("hinweis", "")
        raise PortalFehler("Die drei Punkte wurden nicht erkannt.")

    def _diagnose(self, grund: str, sel: str) -> None:
        bericht.schritt(f"{grund}; Merkmal: {bericht.technisch(sel) or '-'}; fremde Rahmen: {self.gruss.get('fremd', 0)}")
        for r in self.ruf("diagnose", sel):
            w = r["wert"]
            bericht.schritt(f"Rahmen {r['rahmen']}: Treffer {w['treffer']}, Belege {w['karten']}, gekapselt {w['gekapselt']}, eingebettet {w['rahmen']}")
            for m in w["menue"]:
                bericht.schritt(f"  Menütext: {bericht.technisch(m)}")
        bericht.schreiben(grund, seiten=self.pages)

    def namen(self) -> list[str]:
        self._bis(self._liste, 5)
        vorher = -1
        while (jetzt := self._liste()) and len(jetzt[1]) != vorher:
            vorher = len(jetzt[1])
            self.ruf("scrollen", self.punkte, rahmen=jetzt[0])
            time.sleep(0.8)
        return jetzt[1] if jetzt else []

    def _rahmen(self, name: str) -> int:
        """Der Rahmen mit diesem einen Beleg."""
        fund = self._bis(lambda: (x := self._liste()) and name in x[1] and x)
        if not fund:
            raise PortalFehler("Der Beleg ist in der Liste nicht mehr zu finden.")
        if fund[1].count(name) > 1:
            raise PortalFehler("Mehrere Belege heißen gleich, bitte von Hand.")
        return fund[0]

    def _menue(self, name: str, punkt: str) -> None:
        rahmen = self._rahmen(name)
        bericht.schritt(f"Menü öffnen für „{punkt}“")
        if not self.ruf("menue_auf", self.punkte, name, rahmen=rahmen):
            raise PortalFehler("Das Menü des Belegs ließ sich nicht öffnen.")
        da = self._bis(lambda: self.ruf("menue_da", punkt))
        if not da or not self.ruf("menue_klick", punkt, rahmen=da[0]["rahmen"]):
            self.ruf("escape")
            raise PortalFehler(f"Im Menü fehlt „{punkt}“.")

    # --- Herunterladen ---

    def herunterladen(self, name: str, ordner: Path, nummer: int) -> Path:
        self._auftrag(was="fangen", an=True)
        try:
            return self._laden(name, ordner, nummer)
        finally:
            self._auftrag(was="fangen", an=False)

    def _laden(self, name: str, ordner: Path, nummer: int) -> Path:
        seit = (datetime.now(timezone.utc) - timedelta(milliseconds=50)).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        self._menue(name, "Herunterladen")
        bericht.schritt("Warte auf den Download")
        ende = time.monotonic() + 90
        while time.monotonic() < ende:
            time.sleep(0.4)
            neu = self._auftrag(was="downloads", seit=seit) or []
            if len(neu) > 1:
                raise PortalFehler("Es liefen mehrere Downloads gleichzeitig.")
            if neu and neu[0]["stand"] == "interrupted":
                raise PortalFehler("Edge hat den Download abgebrochen.")
            if neu and neu[0]["stand"] in ("gefangen", "complete"):
                d = neu[0]
                endung = Path(d["name"] or d["datei"]).suffix.lower()
                ziel = ordner / f"{nummer:03d}{endung if endung in ENDUNGEN or re.fullmatch(r'\.\w{1,5}', endung) else '.pdf'}"
                if d["stand"] == "gefangen":
                    ziel.write_bytes(base64.b64decode(self._auftrag(was="inhalt", id=d["id"]) or ""))
                else:
                    bericht.schritt(f"Download nicht abgefangen: {bericht.anonym(d['grund']) or 'zu schnell'}")
                    shutil.copyfile(d["datei"], ziel)
                    self.geladen.append([d["id"], d["datei"], time.time()])
                self.aufraeumen()  # nichts soll im Download-Ordner liegen bleiben
                anfang = ziel.read_bytes()[:1024]
                if ziel.suffix == ".pdf" and b"%PDF" not in anfang:
                    art = "leere Datei" if not anfang else "Webseite" if b"<html" in anfang.lower() or b"<!doctype" in anfang.lower() else "anderes Format"
                    raise PortalFehler(f"ADDISON hat keine lesbare PDF geliefert ({art}).")
                return ziel
        raise PortalFehler("Es kam kein Download an. Falls sich die PDF in einem Tab öffnet: In Edge unter edge://settings/content/pdfDocuments "
                           "„PDF-Dateien immer herunterladen“ einschalten.")

    # --- Umbenennen ---

    def umbenennen(self, alt: str, neu: str) -> str:
        if _ENDUNG.sub("", alt) == neu:
            return alt
        rahmen = self._rahmen(alt)
        vorher = self.ruf("adresse")
        bericht.schritt("Umbenennen: Beleg öffnen")
        if not self.ruf("titel_klick", self.punkte, alt, rahmen=rahmen):
            raise PortalFehler("Der Beleg ließ sich nicht öffnen.")
        try:
            feld = self._bis(lambda: self.ruf("feld_da", alt), 1.5)
            if not feld:
                self._bis(lambda: self.ruf("bezeichnung_klick"), 8)
                feld = self._bis(lambda: self.ruf("feld_da", alt), 4)
            if not feld:
                bericht.schreiben("Feld „Bezeichnung“ nicht gefunden", seiten=self.pages)
                raise PortalFehler("Das Feld „Bezeichnung“ mit dem bisherigen Namen wurde nicht gefunden.")
            bericht.schritt("Umbenennen: Feld gefunden")
            if not self.ruf("feld_setzen", alt, neu, rahmen=feld[0]["rahmen"]):
                raise PortalFehler("Der neue Name ließ sich nicht eintragen.")
            time.sleep(0.3)
            self.ruf("speichern", rahmen=feld[0]["rahmen"])
            time.sleep(1)
        finally:
            self._zurueck(vorher)
        fertig = self._bis(lambda: [n for n in (self._liste() or (0, []))[1] if _ENDUNG.sub("", n) == neu])
        if not fertig:
            raise PortalFehler("Der neue Name steht nicht in der Liste, bitte nachsehen.")
        return fertig[0]

    def _zurueck(self, vorher: list[dict]) -> None:
        bericht.schritt("Zurück zur Liste")
        jetzt = self._bis(lambda: self.ruf("adresse"))
        if vorher and jetzt and jetzt[0]["wert"] != vorher[0]["wert"]:
            self._auftrag(was="zurueck")
        elif not self.ruf("schliessen"):
            self.ruf("escape")
        time.sleep(0.5)
        if not self._bis(self._liste):
            raise PortalFehler("Die Liste der Belege ist nicht wieder aufgegangen.")

    # --- Verschieben ---

    def auswahl(self, namen: list[str]) -> dict[str, list[str]]:
        """Öffnet bei einem Beleg die Liste „Verschieben“, liest Kinder, Konten und Objekte und bricht wieder ab."""
        name = next((n for n in namen if namen.count(n) == 1), None)
        if not name:
            return {}
        self._menue(name, "Verschieben")
        bericht.schritt("Auswahl aus der Liste „Verschieben“ lesen")
        try:
            def lesen():
                return next((r["wert"] for r in self.ruf("texte") if ziel_finden(r["wert"], kategorien.NACH_SCHLUESSEL["spenden"], "")), None)

            if not self._bis(lesen, 8):
                bericht.schreiben("Liste „Verschieben“ nicht erkannt", seiten=self.pages)
                return {}
            time.sleep(0.7)  # falls noch Zeilen nachgeladen werden
            fund = auswahl_finden(lesen() or [])
        finally:
            self._abbrechen()
        bericht.schritt("Gefunden: " + ", ".join(f"{len(w)} {je}" for je, w in fund.items()))
        if not any(fund.values()):
            bericht.schreiben("Keine Kinder, Konten oder Objekte in der Liste „Verschieben“ gefunden", seiten=self.pages)
        return fund

    def verschieben(self, name: str, k: kategorien.Kategorie, wer: str) -> None:
        self._menue(name, "Verschieben")
        bericht.schritt("Verschieben: Bereich suchen")

        def suchen():
            for r in self.ruf("texte"):
                if ziel := ziel_finden(r["wert"], k, wer):
                    return r["rahmen"], ziel
            return None

        fund = self._bis(suchen, 6)
        if not fund:
            bericht.schreiben(f"Bereich nicht gefunden: {k.schluessel}", seiten=self.pages)
            self._abbrechen()
            raise PortalFehler("Der Bereich ist in der Liste „Verschieben“ nicht eindeutig zu finden.")
        rahmen, ziel = fund
        if not self.ruf("waehlen", ziel["nr"], ziel["text"], rahmen=rahmen):
            self._abbrechen()
            raise PortalFehler("Der Bereich ließ sich nicht auswählen.")
        bericht.schritt("Verschieben: bestätigen")
        time.sleep(0.4)
        if not self._bis(lambda: self.ruf("verschieben_knopf", rahmen=rahmen), 5):
            self._abbrechen()
            raise PortalFehler("Der Knopf „Verschieben“ ist nicht anklickbar.")
        # Leere Liste zählt erst, wenn der Dialog zu ist: Beim letzten Beleg ist sie danach wirklich leer
        if not self._bis(lambda: name not in (self._liste() or (0, []))[1]):
            self._abbrechen()
            raise PortalFehler("Der Beleg liegt noch im alten Ordner, bitte nachsehen.")

    def _abbrechen(self) -> None:
        if not self.ruf("abbrechen"):
            self.ruf("escape")
        time.sleep(0.3)
