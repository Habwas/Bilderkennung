"""Fehlerbericht für die Entwicklung: was nicht ging und wie die Seite an der Stelle aufgebaut ist.

Namen, Nummern und Dateinamen werden durch ihre Länge ersetzt (‹12›). Der Bericht bleibt auf diesem Rechner, bis ihn
jemand weitergibt.
"""

from __future__ import annotations

import platform
import re
import sys
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

STAND = "29.12.2026, 16:15"  # bei jeder Änderung am Programm anpassen: steht im Fenstertitel und im Fehlerbericht
DATEI = Path(__file__).resolve().parent.parent / "Fehlerbericht.txt"
HAENGT_NACH = 240  # Sekunden ohne neuen Schritt
_schloss = threading.Lock()
schritte: list[tuple[float, str]] = []  # die letzten Schritte, ohne Namen von Belegen

_AUFBAU = r"""
() => {
  const kurz = (e) => {
    const a = {};
    for (const n of e.getAttributeNames ? e.getAttributeNames() : [])
      if (/^(id|class|role|type|name|title|draggable|tabindex|aria-.*|data-.*)$/.test(n)) a[n] = (e.getAttribute(n) || '').slice(0, 150);
    return {tag: e.tagName.toLowerCase(), a};
  };
  const eigenerText = (e) => [...e.childNodes].filter(k => k.nodeType === 3).map(k => k.data.trim()).join(' ').trim().slice(0, 150);
    const zeilen = [];
    const gehen = (e, tiefe) => {
      if (zeilen.length > 4000 || /^(SCRIPT|STYLE|NOSCRIPT|TEMPLATE|LINK|META|HEAD)$/.test(e.tagName)) return;
      if (e.tagName.toLowerCase() === 'svg') { zeilen.push({tiefe, tag: 'svg', a: {}, text: ''}); return; }
      if (e.tagName !== 'HTML' && e.tagName !== 'BODY' && !e.getClientRects().length && !e.shadowRoot && !e.children.length) return;
      const feld = /^(INPUT|TEXTAREA|SELECT)$/.test(e.tagName) || e.isContentEditable;
      zeilen.push({tiefe, ...kurz(e), text: feld ? '' : eigenerText(e)});
      if (feld) return;
      for (const k of [...(e.shadowRoot ? e.shadowRoot.children : []), ...e.children]) gehen(k, tiefe + 1);
    };
    gehen(document.documentElement, 0);
    return zeilen;
}
"""

# Diese Wörter dürfen im Seitenaufbau stehen bleiben, alles andere wird durch seine Länge ersetzt.
_BEKANNT = set("""allgemeine angaben persönliche daten bankverbindung progressionseinkünfte sonstiges sonderausgaben spenden und mitgliedsbeiträge
berufsausbildungskosten außergewöhnliche belastungen behinderten pauschbetrag weitere aufwendungen haushaltsnahe geringfügig beschäftigung
beschäftigungen dienstleistungen handwerkerleistungen vorsorgeaufwendungen inländische ausländische kranken pflegeversicherung altersvorsorge
förderung von altersvorsorgebeiträgen nichtselbständige arbeit steuerpflichtige person ehegatte lebenspartner einnahmen belege zu fahrten zwischen
wohnung arbeitsstätte werbungskosten zur doppelten haushaltsführung renten andere leistungen leibrenten aus gesetzlicher privaten sonstigen
sonstige einkünfte erhaltene unterhaltsleistungen private veräußerungsgeschäfte der beteiligungen kinder schulgeld kinderbetreuung körperbehinderung
vermietung verpachtung neues objekt anschaffungs herstellungskosten kapitalvermögen kapitalerträge anlage eür sachverhalte nicht steuerlich
relevante hinzufügen umbenennen bezeichnung ändern bearbeiten verschieben kopieren löschen herunterladen download drucken öffnen anzeigen ansehen
details speichern sichern abbrechen schließen ok ja nein übernehmen weiter zurück auswählen alle markieren auswahl aufheben ausgewählt kategorie
kategorien unterkategorie ordner beleg dokument dokumente datei dateien name dateiname datum größe status typ suchen suche filter filtern sortieren
hochladen upload versenden übermitteln aktualisieren neu mehr aktionen menü übersicht digitale steuerakte beleghub geprüft ungeprüft prüfen
trennen zusammenfassen zusammenführen drehen in nach den die das ziel wählen bestätigen einstellungen hilfe seite von bis pro""".split())


def anonym(text: str) -> str:
    """Nur bekannte Wörter der Oberfläche bleiben, der Rest wird zu ‹Länge›."""
    return re.sub(r"\w[\w.@-]*", lambda m: m[0] if m[0].lower().rstrip(".") in _BEKANNT else f"‹{len(m[0])}›", " ".join((text or "").split()))


def technisch(wert: str) -> str:
    """Für Kennungen und Klassen: lange Zahlen, GUIDs und Mailadressen fallen weg."""
    wert = re.sub(r"[\w.+-]+@[\w.-]+", "‹mail›", wert or "")
    wert = re.sub(r"(?i)\b[0-9a-f]{8}-[0-9a-f-]{20,}\b|\b(?=\w*\d)[\w-]{24,}\b", "‹id›", wert)
    return re.sub(r"\d{3,}", "‹zahl›", " ".join(wert.split()))


def element(e: dict) -> str:
    teile = []
    for n, w in e["a"].items():
        # Beschriftungen und freie data-Werte können Mandantendaten enthalten, Klassen und Test-Kennungen nicht
        klar = n in ("class", "role", "type", "draggable", "tabindex", "aria-expanded", "aria-selected", "aria-haspopup", "aria-checked") \
            or re.fullmatch(r"data-(test.*|cy|qa|automation.*)", n)
        teile.append(f'{n}="{technisch(w) if klar else anonym(w) if " " in w or n in ("title", "aria-label") else technisch(anonym_kennung(w))}"')
    return f"<{' '.join([e['tag'], *teile])}>"


def anonym_kennung(w: str) -> str:
    """id="move-button" bleibt, id="Mustermann_Max.pdf" nicht."""
    return w if re.fullmatch(r"[a-z][a-zA-Z0-9:_-]*", w) else anonym(w)


def schritt(text: str) -> None:
    """text nennt nur den Arbeitsschritt, nie einen Belegnamen."""
    schritte.append((time.time(), text))
    del schritte[:-40]


def haengt() -> bool:
    return bool(schritte) and schritte[-1][1] != "wartet" and time.time() - schritte[-1][0] > (1200 if schritte[-1][1] == "KI liest" else HAENGT_NACH)


def aufbau(seiten) -> list[str]:
    zeilen = []
    for seite in seiten:
        for rahmen in seite.frames:
            if not rahmen.url.startswith("http"):
                continue
            try:
                teile = rahmen.evaluate(_AUFBAU)
            except Exception:
                continue
            zeilen.append("--- Seite ---")
            zeilen += [f"{' ' * min(z['tiefe'], 40)}{element(z)} {anonym(z['text'])}".rstrip() for z in teile]
    return zeilen


def schreiben(was: str, fehler: BaseException | None = None, seiten=(), klartext: bool = False) -> None:
    """klartext: Die Meldung stammt aus diesem Programm und enthält keine Mandantendaten."""
    z = ["", "=" * 70, f"{datetime.now():%d.%m.%Y %H:%M:%S}  {was}   (Stand {STAND})"]
    if fehler:
        z.append(f"Fehler: {type(fehler).__name__}: {fehler if klartext else anonym(str(fehler))[:600]}")
        z += [f"  in {Path(s.filename).name}:{s.lineno} {s.name}" for s in traceback.extract_tb(fehler.__traceback__)[-8:]]
    z.append("Letzte Schritte:")
    z += [f"  {datetime.fromtimestamp(t):%H:%M:%S} {s}" for t, s in schritte]
    try:
        z += aufbau(seiten)
    except Exception as e:
        z.append(f"Seitenaufbau nicht lesbar ({type(e).__name__})")
    with _schloss:
        neu = not DATEI.exists()
        with DATEI.open("a", encoding="utf-8-sig" if neu else "utf-8") as f:
            if neu:
                f.write(f"Fehlerbericht Steuerakte\nPython {sys.version.split()[0]}, {platform.platform()}\n"
                        "Vor dem Weitergeben bitte nachsehen, dass keine Namen oder Nummern darin stehen.\n")
            f.write("\n".join(z) + "\n")
