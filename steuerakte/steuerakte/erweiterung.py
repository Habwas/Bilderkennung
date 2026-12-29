"""ADDISON Direkt über die Edge-Erweiterung bedienen, in der Seite, in der der Mensch schon angemeldet ist.

Das Programm wartet auf 127.0.0.1 auf die Erweiterung. Ein zufälliger Schlüssel, der nur in deren Ordner steht, hält
andere Programme und Webseiten fern. Hier wird entschieden und gewartet, die Erweiterung macht nur einzelne Handgriffe.
"""

from __future__ import annotations

import base64
import ctypes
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
from .mandant import aus_titel
from .portal import _ENDUNG, PortalFehler, _eng, auswahl_finden, eng_zeile, einstellungen, ist_kopf, kopf_mit_name, merken, stufen_von, ziel_finden

ORDNER = Path(__file__).resolve().parent.parent / "edge_erweiterung"
WARTEN = 10.0
# Die drei Punkte in der Digitalen Steuerakte der Kanzleiseite (29.12.2026); passt es nicht mehr, wird wie bisher angelernt
BEKANNT = '[class*="_previewItem_"] button[aria-haspopup="menu"]'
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
        self.nummer = ""  # gewünschte Mandantennummer; dann wird vor jedem Beleg geprüft, dass noch diese Akte offen ist
        # Eigene Downloads, die noch gelöscht werden müssen, auch vom letzten Mal: [Nummer, Datei, Zeitpunkt]
        self.geladen: list[list] = einstellungen().get("geladen", [])
        self.soll = json.loads((ORDNER / "manifest.json").read_text("utf-8"))["version"]
        self.begonnen = False  # ab dann wechselt nur noch ein Klick des Menschen den Tab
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
                    if daten.get("selbst") and (ich.begonnen or ich.verbunden.is_set()):
                        self.send_error(409)
                        return
                    antwort = {"soll": ich.soll}
                    # Eine ältere Fassung, die das kann, lädt sich jetzt selbst neu und meldet sich gleich wieder
                    if daten.get("version") == ich.soll or "neu" not in daten or daten["neu"] == ich.soll:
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
        beginn, erinnert = time.monotonic(), False
        while True:
            while not self.verbunden.wait(0.3):
                if self.abbruch():
                    raise PortalFehler("Angehalten.")
                if not erinnert and time.monotonic() - beginn > 12:
                    erinnert = True
                    melden("Bitte in Edge den Kunden und den Ordner „Sonstiges“ öffnen. Nur beim ersten Mal: dort auf das Symbol „Steuerakte sortieren“ "
                           "klicken und „Zulassen“ wählen.")
            if self.gruss.get("version") != self.soll:
                raise PortalFehler("Die Erweiterung in Edge ist noch die alte. Bitte edge://extensions öffnen, bei „Steuerakte sortieren“ auf „Neu laden“ "
                                   "klicken, die ADDISON-Seite mit F5 neu laden und wieder auf Start klicken.")
            if not self.gruss.get("fremd") or self._gefragt:
                break
            self._gefragt = True  # nur einmal: Wer ablehnt, soll trotzdem weiterkommen
            self.begonnen = True  # jetzt zählt nur der Klick des Menschen
            self.verbunden.clear()
            bericht.schritt("Eingebettete Seite braucht Erlaubnis")
            text = "Bitte noch einmal auf das Symbol „Steuerakte sortieren“ klicken und die Frage von Edge mit „Zulassen“ beantworten."
            melden(text)
            self.ruf("hinweis", text)
        self.begonnen = True
        self.ruf("hinweis", "")
        bericht.schritt("Erweiterung verbunden")
        self.bereitmachen()

    def schliessen(self) -> None:
        try:  # nur die eigene Datei: Ein neuer Lauf kann seine schon hingelegt haben
            if self.schluessel in self.datei.read_text("utf-8"):
                self.datei.unlink()
        except OSError:
            pass
        if self.zuletzt:
            self.aufraeumen(0)
        self.zu = True
        self.auftraege.put({"was": "ende"})
        time.sleep(0.5)
        self.server.shutdown()
        self.server.server_close()

    def vorne(self) -> None:
        """Holt die Seite in Edge nach vorn, wenn der Mensch dort etwas tun muss."""
        try:
            ctypes.windll.user32.AllowSetForegroundWindow(-1)  # Edge darf sich nach vorn stellen
        except (AttributeError, OSError):
            pass
        self._auftrag(was="vorne")

    def bereitmachen(self) -> None:
        """Lässt die Seite auch verdeckt oder minimiert weiterlaufen. Geht das nicht, muss sie nach vorn."""
        if self._auftrag(was="hintergrund"):
            bericht.schritt("Seite läuft im Hintergrund weiter")
            return
        bericht.schritt("Hintergrund geht nicht, Seite muss sichtbar bleiben")
        self.vorne()
        self.ruf("hinweis", "Bitte dieses Fenster sichtbar lassen, solange das Programm arbeitet.")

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

    # --- Mandant nach Nummer öffnen (Kanzleiseite) ---

    def _akte(self) -> str:
        """Nummer der geöffneten Akte oder leer."""
        r = self.ruf("akte")
        return r[0]["wert"]["nummer"] if len(r) == 1 else ""

    def _kanzlei(self) -> dict:
        r = self.ruf("kanzlei")
        return r[0]["wert"] if r else {}

    def _richtige_akte(self) -> None:
        if self.nummer and self._akte() != self.nummer:
            raise PortalFehler(f"In Edge ist nicht mehr der Mandant {self.nummer} geöffnet.")

    def oeffnen(self, nummer: str, jahr: str = "", melden=lambda text: None, sekunden: float = 120) -> None:
        """Öffnet den Mandanten mit genau dieser Nummer und darin die Mappe des Jahres."""
        self.nummer = nummer
        ende, gesagt = time.monotonic() + sekunden, False
        while not self._kanzlei():
            if self.abbruch():
                raise PortalFehler("Angehalten.")
            if time.monotonic() > ende:
                raise PortalFehler("Die Kanzleiseite von ADDISON ist in Edge nicht geöffnet.")
            if not gesagt:
                gesagt = True
                melden("Bitte in Edge die Kanzleiseite von ADDISON mit der Mandantenliste öffnen. Beim ersten Mal dort auch auf das Symbol „Steuerakte sortieren“ klicken.")
            time.sleep(1)
            self._auftrag(was="tab_waehlen")
        if self._akte() != nummer:
            melden(f"Der Mandant {nummer} wird gesucht …")
            bericht.schritt("Mandantenliste öffnen")
            if not self._kanzlei().get("liste"):
                self.ruf("zur_liste")
            if not self._bis(lambda: self._kanzlei().get("liste"), 20):
                raise PortalFehler("Die Mandantenliste ist nicht aufgegangen. Bitte in ADDISON von Hand öffnen und neu auf Start klicken.")
            time.sleep(1)  # die Liste lädt nach dem Öffnen noch einmal
            bericht.schritt("Mandantennummer filtern")
            self.ruf("liste_filtern", nummer)

            def treffer():  # 10023 findet auch 100234, es zählt nur die ganze Nummer; zweimal gleich heißt fertig gefiltert
                a = self.ruf("liste_treffer", nummer)
                time.sleep(0.6)
                return a and a[0]["wert"]["genau"] == 1 and a == self.ruf("liste_treffer", nummer)

            if not self._bis(treffer, 15):
                raise PortalFehler(f"Die Mandantennummer {nummer} wurde nicht eindeutig gefunden. Bitte die Nummer prüfen und ob in der Mandantenliste "
                                   "ein Filter gesetzt ist, zum Beispiel beim Status.")
            self.ruf("liste_oeffnen", nummer)
            if not self._bis(lambda: self._akte() == nummer, 20):
                raise PortalFehler(f"Der Mandant {nummer} ist nicht aufgegangen.")
        bericht.schritt("Mandant geöffnet")
        self._mappe(jahr, melden)
        self._richtige_akte()

    def _mappe(self, jahr: str, melden) -> None:
        offen = self._kanzlei().get("offen", "")
        if offen and jahr and jahr in offen:
            return
        melden("Die Digitale Steuerakte wird geöffnet …")
        if offen:  # über die Übersicht kommt man zurück zur Auswahl der Mappen
            self.ruf("akte_menue", "Übersicht")
            self._bis(lambda: not self._kanzlei().get("offen"), 10)
        if not self._bis(lambda: self.ruf("akte_menue", "Digitale Steuerakte"), 15):
            raise PortalFehler("Bei diesem Mandanten fehlt der Menüpunkt „Digitale Steuerakte“.")
        mappen = self._bis(lambda: self._kanzlei().get("mappen"), 15)
        if not mappen:
            raise PortalFehler("Bei diesem Mandanten gibt es in der Digitalen Steuerakte keine Mappe.")
        passend = [t for t in mappen if jahr in t]
        passend = [t for t in passend if t.startswith("Einkommensteuer")] or passend
        if len(passend) != 1:
            raise PortalFehler(("Diese Mappe gibt es nicht. " if not passend else "Bitte neben der Mandantennummer das Jahr eintragen. ") + "Vorhanden: " + ", ".join(mappen))
        bericht.schritt("Mappe öffnen")
        if not self.ruf("mappe_oeffnen", passend[0]) or not self._bis(lambda: self._kanzlei().get("offen") == passend[0], 20):
            raise PortalFehler("Die Mappe der Steuerakte ist nicht aufgegangen.")

    # --- Die Liste ---

    def _liste(self) -> tuple[int, list[str]] | None:
        for sel in dict.fromkeys(s for s in (self.punkte, BEKANNT) if s):
            if r := self.ruf("karten", sel):
                self.punkte = sel
                return r[0]["rahmen"], r[0]["wert"]
        return None

    def lernen(self, abbruch=lambda: False, sekunden: float = 300, melden=lambda text: None) -> None:
        """Wartet auf den ersten Klick auf die drei Punkte und sagt in Edge und im Programm, woran es hängt."""
        def sagen(text: str) -> None:
            melden(text)
            self.ruf("hinweis", text)

        bekannt = self.punkte
        bericht.schritt("Warte auf Klick auf die drei Punkte")
        self.ruf("gelernt")  # ab hier hört die Seite auf Klicks
        if self.ruf("menue_da", "Verschieben"):
            self.ruf("escape")  # zu früh geöffnet: schließen, damit der nächste Klick zählt
        if not self._liste():
            self.vorne()  # hier muss der Mensch etwas anklicken
        sagen("Bitte den Kunden und den Ordner „Sonstiges“ öffnen. Es geht dann von selbst weiter. Falls nicht: einmal auf die drei Punkte (⋮) eines Belegs klicken."
              if bekannt else "Bitte jetzt bei einem Beleg einmal auf die drei Punkte (⋮) klicken.")
        start, berichte, erinnert = time.monotonic(), 0, False
        while time.monotonic() - start < sekunden and not abbruch():
            if bekannt:
                self._auftrag(was="tab_waehlen")
                self.punkte = bekannt
                if self._liste():
                    self.ruf("hinweis", "")
                    return
                self.punkte = ""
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
            elif not bekannt and not erinnert and time.monotonic() - start > 40:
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
        self._richtige_akte()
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
        ende, gefragt = time.monotonic() + 90, False
        while time.monotonic() < ende:
            time.sleep(0.4)
            if self.abbruch():
                raise PortalFehler("Angehalten.")
            neu = self._auftrag(was="downloads", seit=seit) or []
            if not neu and not gefragt and ende - time.monotonic() < 78:
                gefragt = True  # Edge fragt oft beim zweiten Download einer Seite nach
                self.vorne()
                self.ruf("hinweis", "Es kommt kein Download an. Fragt Edge oben, ob mehrere Dateien heruntergeladen werden dürfen? Dann bitte „Zulassen“ klicken.")
            if neu and gefragt:
                self.ruf("hinweis", "")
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
        self.ruf("hinweis", "")
        raise PortalFehler("Es kam kein Download an. Bitte in Edge unter edge://settings/content/automaticDownloads die ADDISON-Seite zulassen. Falls sich die PDF in einem Tab öffnet: In Edge unter edge://settings/content/pdfDocuments "
                           "„PDF-Dateien immer herunterladen“ einschalten.")

    # --- Umbenennen ---

    def umbenennen(self, alt: str, neu: str) -> str:
        if _ENDUNG.sub("", alt) == neu:
            return alt
        self._richtige_akte()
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

    def _listen(self) -> list[tuple[int, list[dict]]]:
        """Die Texte, die erst seit „Verschieben“ zu sehen sind: zuerst nur das Fenster über der Seite, dann alles Neue."""
        aus = []
        for r in self.ruf("texte"):
            neu = [t for t in r["wert"] if t["neu"]]
            for teil in ([t for t in neu if t["schwebt"]], neu):
                if teil and (r["rahmen"], teil) not in aus:
                    aus.append((r["rahmen"], teil))
        return aus

    def _suchen(self, k: kategorien.Kategorie, wer: str) -> tuple[int, dict] | None:
        for rahmen, texte in self._listen():
            if ziel := ziel_finden(texte, k, wer):
                return rahmen, ziel
        return None

    def _aufklappen(self, stufe: str) -> bool:
        """Klickt die eine Überschrift an, die so heißt oder, bei gekürzten Namen, so anfängt."""
        for rahmen, texte in self._listen():
            for passt in (lambda e: e == stufe, lambda e: len(stufe) > 12 and e.startswith(stufe)):
                koepfe = [t for t in texte if passt(eng_zeile(t["text"]))]
                if len(koepfe) == 1:
                    self.ruf("waehlen", koepfe[0]["nr"], koepfe[0]["text"], rahmen=rahmen)
                    time.sleep(0.8)
                    return True
        return False

    def _ziel(self, k: kategorien.Kategorie, wer: str) -> tuple[int, dict] | None:
        """Sucht den Bereich und öffnet dafür, wenn nötig, das Auswahlfeld und zugeklappte Überschriften."""
        stufen, mit_name = stufen_von(k, wer), kopf_mit_name(k, wer)

        def zeile_da(eng: str) -> bool:
            return any(eng_zeile(t["text"]) == eng for _, texte in self._listen() for t in texte)

        if fund := self._bis(lambda: self._suchen(k, wer), 1.5):
            return fund
        # Ist die Überschrift schon da, muss sie nur noch aufgeklappt werden. Sonst lädt die Liste vielleicht noch.
        if not zeile_da(mit_name or stufen[0]) and (fund := self._bis(lambda: self._suchen(k, wer), 3.5)):
            return fund
        if not any(_eng(t["text"]).startswith(stufen[0]) for _, texte in self._listen() for t in texte) and self.ruf("auswahlfeld_auf"):
            bericht.schritt("Auswahlfeld geöffnet")
            if fund := self._bis(lambda: self._suchen(k, wer), 2):
                return fund
        for stufe in [mit_name] if mit_name and zeile_da(mit_name) else stufen[:-1]:
            if not self._aufklappen(stufe):
                break
            bericht.schritt("Überschrift aufgeklappt")
            if fund := self._bis(lambda: self._suchen(k, wer), 2):
                return fund
        return None

    def _warum(self, k: kategorien.Kategorie, wer: str) -> str:
        """Grund für den Menschen, Einzelheiten ohne Namen für den Fehlerbericht."""
        stufen = stufen_von(k, wer)
        alle = [t for r in self.ruf("texte") for t in r["wert"]]
        neu = [t for t in alle if t["neu"]]
        bericht.schritt(f"Texte: {len(alle)}, neu {len(neu)}, davon im Fenster {sum(t['schwebt'] for t in neu)}")
        treffer = [sum(s in _eng(t["text"]) for t in neu) for s in stufen]
        bericht.schritt(f"Treffer je Stufe: {treffer}")
        for t in [t for t in alle if any(s in _eng(t["text"]) for s in stufen)][:15]:
            bericht.schritt(f"  {'neu' if t['neu'] else 'alt'}{' Fenster' if t['schwebt'] else ''}: {bericht.anonym(t['text'])}")
        if not neu:
            return "Die Liste „Verschieben“ ist nicht aufgegangen."
        if not treffer[0]:
            return "Der Bereich steht nicht in der Liste „Verschieben“."
        if len(stufen) == 3 and not treffer[1]:
            return "Was bei „Gehört zu“ steht, gibt es in ADDISON so nicht. Bitte über „Ändern“ aus der Auswahl wählen."
        if not treffer[-1]:
            return "Der Unterordner steht nicht in der Liste „Verschieben“."
        return "Der Bereich ist in der Liste „Verschieben“ nicht eindeutig zu finden."

    def mandanten_im_kopf(self) -> list[dict]:
        """Wer oben in der Seite als Mandant stehen könnte: {"name", "ehegatte", "merkmal"}. Nur einer: dann ist er es."""
        akten = [r["wert"] for r in self.ruf("akte")]
        if len(akten) == 1 and (wer := aus_titel(akten[0]["name"])):  # steht neben der Mandantennummer, da gibt es nichts zu fragen
            bericht.schritt("Mandant steht in der Karte der Akte")
            return [{"name": wer[0], "ehegatte": wer[1], "merkmal": "akte", "auch": ["akte"], "nummer": akten[0]["nummer"]}]
        funde: dict[tuple[str, str], dict] = {}
        for r in sorted(self.ruf("kopf", self.punkte), key=lambda r: r["rahmen"]):
            for t in r["wert"]:
                if wer := aus_titel(t["text"]):
                    funde.setdefault(wer, {"name": wer[0], "ehegatte": wer[1], "merkmal": t["merkmal"], "auch": []})["auch"].append(t["merkmal"])
        alle = list(funde.values())
        gemerkt = einstellungen().get("kopf", "")
        bekannt = [f for f in alle if gemerkt and gemerkt in f["auch"]]
        bericht.schritt(f"Kopfzeile: {len(alle)} mögliche Namen, davon {len(bekannt)} an der bekannten Stelle")
        return bekannt if len(bekannt) == 1 else alle

    def auswahl(self, namen: list[str]) -> dict[str, list[str]]:
        """Öffnet bei einem Beleg die Liste „Verschieben“, liest Kinder, Konten und Objekte und bricht wieder ab."""
        fund: dict[str, list[str]] = {}
        einmalige = [n for n in namen if namen.count(n) == 1][:2]
        for i, name in enumerate(einmalige, 1):  # klappt es beim ersten Beleg nicht, noch ein Versuch beim zweiten
            try:
                fund = self._auswahl_bei(name)
            except PortalFehler:
                if i == len(einmalige):
                    raise
            if any(fund.values()):
                break
        return fund

    def _auswahl_bei(self, name: str) -> dict[str, list[str]]:
        # Zeigt schon die Seite selbst die Namen an, hilft das, falls die Liste nicht lesbar ist
        seite: dict[str, list[str]] = {}
        for r in self.ruf("texte"):
            seite.update({je: w for je, w in auswahl_finden(r["wert"]).items() if w})
        self.ruf("merke")
        self._menue(name, "Verschieben")
        bericht.schritt("Auswahl aus der Liste „Verschieben“ lesen")
        try:
            spenden = kategorien.NACH_SCHLUESSEL["spenden"]
            if not self._ziel(spenden, ""):
                bericht.schreiben(self._warum(spenden, ""), seiten=self.pages)
                return seite
            time.sleep(0.7)  # falls noch Zeilen nachgeladen werden

            def lesen() -> dict[str, list[str]]:
                funde = [auswahl_finden(texte) for _, texte in self._listen()]
                return max(funde, key=lambda f: sum(map(len, f.values())), default={})

            fund = lesen()
            for je in ("kind", "konto", "objekt"):  # zugeklappte Bereiche: öffnen, dann stehen die Namen darunter
                if fund.get(je):
                    continue
                k = next(k for k in kategorien.ALLE if k.je == je)
                vorher = {t["text"] for _, texte in self._listen() for t in texte}
                if not self._aufklappen(_eng(k.bereich)):
                    continue

                def darunter() -> list[str]:  # nur, was zwischen dieser und der nächsten Überschrift neu dazugekommen ist
                    for _, texte in self._listen():
                        for i, t in enumerate(texte):
                            if eng_zeile(t["text"]) == _eng(k.bereich):
                                bis = next((j for j in range(i + 1, len(texte)) if ist_kopf(texte[j]["text"])), len(texte))
                                if neu := [x["text"] for x in texte[i + 1:bis] if x["text"] not in vorher]:
                                    return list(dict.fromkeys(neu))
                    return []

                neue = self._bis(darunter, 3) or []
                bericht.schritt(f"Unter „{k.bereich}“: " + (", ".join(bericht.anonym(n) for n in neue[:8]) or "nichts Neues"))
                fund = {**fund, **{j: w for j, w in lesen().items() if w}}
                if not fund.get(je):
                    fest = {_eng(x.split("|")[0]) for q in kategorien.ALLE for x in (q.bereich, q.punkt) if x}
                    if neue and not any(_eng(n).startswith(tuple(fest)) for n in neue):
                        fund[je] = [n for n in neue if len(_eng(n)) > 1 and not re.search(r"(?i)hinzufügen", n)]
            fund = {**seite, **{je: w for je, w in fund.items() if w}}
        finally:
            self._abbrechen()
        bericht.schritt("Gefunden: " + ", ".join(f"{len(w)} {je}" for je, w in fund.items()))
        if not any(fund.values()):
            bericht.schreiben("Keine Kinder, Konten oder Objekte in der Liste „Verschieben“ gefunden", seiten=self.pages)
        return fund

    def verschieben(self, name: str, k: kategorien.Kategorie, wer: str) -> None:
        self.ruf("merke")
        self._menue(name, "Verschieben")
        bericht.schritt("Verschieben: Bereich suchen")
        fund = self._ziel(k, wer)
        if not fund:
            grund = self._warum(k, wer)
            bericht.schreiben(f"Bereich nicht gefunden: {k.schluessel}", seiten=self.pages)
            self._abbrechen()
            raise PortalFehler(grund)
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
