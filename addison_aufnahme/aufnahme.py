"""Nimmt auf, wie ADDISON Direkt bedient wird, damit sich das Umbenennen und Verschieben später automatisieren lässt.

Aufgezeichnet werden angeklickte Schaltflächen, der Aufbau der Seite und die Form der Anfragen an den Server. Nicht
aufgezeichnet werden: alles vor dem Start der Aufnahme (Anmeldung), getippter Text, Dateiinhalte, Cookies und
Zugangsschlüssel. Das Ergebnis ist eine Textdatei neben diesem Programm. Es wird nichts verschickt.
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from playwright.async_api import Error, async_playwright

HIER = Path(__file__).resolve().parent
SCHRITTE = [
    ("Übersicht", "Öffne den TESTMANDANTEN und dort den Ordner mit den unsortierten Belegen."),
    ("Menü", "Klick bei einem Beleg auf die drei Punkte und lass das Menü OFFEN."),
    ("Umbenennen", "Benenne den Beleg um, z. B. in „Test Spende“, und speichere."),
    ("Verschieben", "Verschiebe den Beleg in „Spenden und Mitgliedsbeiträge“."),
    ("Mehrere verschieben", "Markiere zwei Belege und verschiebe sie gemeinsam, falls das geht."),
    ("Herunterladen", "Lade einen Beleg herunter."),
]

# Läuft in jeder Seite und jedem Rahmen. Texte werden erst in Python bereinigt, getippte Werte gar nicht erst gelesen.
SKRIPT = r"""
(() => {
  if (window.__aufnahme) return;
  const kurz = (e) => {
    const a = {};
    for (const n of e.getAttributeNames ? e.getAttributeNames() : [])
      if (/^(id|class|role|type|name|title|draggable|tabindex|aria-.*|data-.*)$/.test(n)) a[n] = (e.getAttribute(n) || '').slice(0, 150);
    return {tag: e.tagName.toLowerCase(), a};
  };
  const eigenerText = (e) => [...e.childNodes].filter(k => k.nodeType === 3).map(k => k.data.trim()).join(' ').trim().slice(0, 150);
  const melden = (art) => (ev) => {
    const weg = ev.composedPath().filter(x => x.nodeType === 1);
    if (!weg.length || (weg[0].type || '') === 'password') return;
    const el = weg.find(x => /^(button|a|input|select)$/i.test(x.tagName) || /^(button|menuitem|option|tab|treeitem|link)$/.test(x.getAttribute('role') || ''));
    const feld = /^(input|textarea|select)$/i.test(weg[0].tagName) || weg[0].isContentEditable;
    window.__melden({art, text: feld ? '' : ((el || weg[0]).innerText || '').trim().slice(0, 80), taste: art === 'keydown' ? ev.key : '',
                     weg: weg.slice(0, 9).map(kurz)});
  };
  for (const art of ['click', 'contextmenu', 'dblclick', 'dragstart', 'drop', 'change']) window.addEventListener(art, melden(art), true);
  window.addEventListener('keydown', (ev) => { if (['Enter', 'Escape', 'Tab', 'F2', 'Delete'].includes(ev.key)) melden('keydown')(ev); }, true);
  window.__aufnahme = () => {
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
  };
})();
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
_BEDIENUNG = {"button", "menuitem", "option", "tab"}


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


def form(wert, tiefe: int = 0):
    """Nur der Aufbau von JSON: Feldnamen und Arten, keine Inhalte."""
    if isinstance(wert, dict) and tiefe < 6:
        return {(k if re.fullmatch(r"[A-Za-z_$@][\w.$-]{0,40}", k) else "‹name›"): form(w, tiefe + 1) for k, w in list(wert.items())[:60]}
    if isinstance(wert, list) and tiefe < 6:
        return [form(wert[0], tiefe + 1), f"… {len(wert)}x"] if wert else []
    return type(wert).__name__


def adresse(url: str) -> str:
    u = urlsplit(url)
    pfad = "/".join(t if re.fullmatch(r"[A-Za-z][A-Za-z_.-]{0,40}|v\d+|", t) and not re.search(r"(?i)\.(pdf|jpe?g|png|tiff?)$", t) else "‹id›"
                    for t in u.path.split("/"))
    fragen = "&".join(f"{technisch(k)}=‹…›" for k, _ in parse_qsl(u.query, keep_blank_values=True))
    return f"{u.scheme}://{u.hostname}{pfad}{'?' + fragen if fragen else ''}"


class Aufnahme:
    def __init__(self):
        self.an = False
        self.zeilen: list[str] = []
        self.offen: set[asyncio.Task] = set()

    def schreibe(self, text: str) -> None:
        if self.an:
            self.zeilen.append(f"{datetime.now():%H:%M:%S} {text}")

    def ereignis(self, quelle, e: dict) -> None:
        if not self.an:
            return
        rolle = {x["a"].get("role") for x in e["weg"][:4]} | {x["tag"] for x in e["weg"][:4]}
        roh = " ".join(e["text"].split())
        # Beschriftung echter Bedienelemente bleibt lesbar, damit unbekannte Menüpunkte erkennbar sind
        text = technisch(roh) if rolle & _BEDIENUNG and len(roh) <= 40 and not re.search(r"\.\w{3,4}\b|\d{3}", roh) else anonym(roh)
        self.schreibe(f"{e['art'].upper()} {e['taste']} „{text}“ in {adresse(quelle['frame'].url)}")
        self.zeilen += [f"    {'  ' * i}{element(x)}" for i, x in enumerate(e["weg"])]

    def antwort(self, r) -> None:
        if self.an and r.url.startswith("http") and r.request.resource_type in ("xhr", "fetch", "document"):
            aufgabe = asyncio.ensure_future(self._antwort(r))
            self.offen.add(aufgabe)
            aufgabe.add_done_callback(self.offen.discard)

    async def _antwort(self, r) -> None:
        q = r.request
        text = f"SERVER {q.method} {adresse(q.url)} -> {r.status}"
        art = (q.headers.get("content-type") or "").split(";")[0]
        if q.method != "GET":
            text += f"\n    gesendet ({technisch(art) or 'ohne Art'}): "
            try:
                text += json.dumps(form(json.loads(q.post_data or "")), ensure_ascii=False)
            except (ValueError, UnicodeDecodeError, Error):
                text += "kein JSON"
        antwortart = (r.headers.get("content-type") or "").split(";")[0]
        if "json" in antwortart:
            try:
                text += "\n    Antwort: " + json.dumps(form(await r.json()), ensure_ascii=False)[:3000]
            except (ValueError, UnicodeDecodeError, Error):
                pass
        else:
            text += f" ({technisch(antwortart)})"
        self.schreibe(text)

    async def aufbau(self, kontext) -> None:
        for seite in kontext.pages:
            for rahmen in seite.frames:
                if not rahmen.url.startswith("http"):  # z. B. das Download-Fenster von Edge
                    continue
                try:
                    zeilen = await asyncio.wait_for(rahmen.evaluate("() => window.__aufnahme ? window.__aufnahme() : []"), 15)
                except (Error, asyncio.TimeoutError):
                    continue
                if zeilen:
                    self.zeilen.append(f"--- Aufbau von {adresse(rahmen.url)} ---")
                    self.zeilen += [f"{' ' * min(z['tiefe'], 40)}{element(z)} {anonym(z['text'])}".rstrip() for z in zeilen]


async def fragen(text: str) -> str:
    return (await asyncio.to_thread(input, text)).strip().lower()


async def browser(p, **mehr):
    """Ein privates Fenster: Cookies und Anmeldung bleiben im Arbeitsspeicher und sind nach dem Schließen weg."""
    for kanal in ("msedge", "chrome"):
        try:
            b = await p.chromium.launch(channel=kanal, **{"headless": False, **mehr})
            return b, await b.new_context(no_viewport=True, accept_downloads=True)
        except Error as f:
            grund = f
    raise SystemExit(f"Weder Edge noch Chrome lässt sich starten:\n{str(grund)[:500]}")


async def aufnehmen(frage=fragen, ordner: Path = HIER, **mehr) -> Path | None:
    a = Aufnahme()
    try:
        async with async_playwright() as p:
            fenster, kontext = await browser(p, **mehr)
            try:
                await kontext.expose_binding("__melden", a.ereignis)
                await kontext.add_init_script(SKRIPT)
                kontext.on("response", a.antwort)

                def neue_seite(seite) -> None:
                    seite.on("download", lambda d: a.schreibe(f"DOWNLOAD {adresse(d.url)} Endung {Path(d.suggested_filename).suffix}"))
                    a.schreibe("NEUES FENSTER")

                kontext.on("page", neue_seite)
                await kontext.new_page()
                await frage("Im neuen Browserfenster ADDISON Direkt öffnen und anmelden.\nBis hierhin wird nichts aufgezeichnet. Fertig angemeldet? Dann hier Enter drücken: ")
                for nr, (name, tun) in enumerate(SCHRITTE, 1):
                    a.an = True
                    a.zeilen.append(f"\n=== Schritt {nr}: {name} ===")
                    antwort = await frage(f"\nSchritt {nr} von {len(SCHRITTE)}: {tun}\nDanach hier Enter drücken (x = geht nicht, ende = aufhören): ")
                    await asyncio.sleep(0.5)
                    if a.offen:
                        await asyncio.wait(set(a.offen), timeout=10)
                    a.an = False
                    if antwort in ("x", "ende"):
                        a.zeilen.append(f"(übersprungen: {antwort})")
                    if antwort == "ende":
                        break
                    if antwort != "x":
                        await a.aufbau(kontext)
            finally:
                try:
                    await fenster.close()
                except Error:
                    pass
    finally:
        if a.zeilen:
            datei = ordner / f"Aufnahme {datetime.now():%Y-%m-%d %H%M%S}.txt"
            datei.write_text("\n".join(a.zeilen) + "\n", "utf-8-sig")
    return datei if a.zeilen else None


def main() -> int:
    for strom in (sys.stdout, sys.stderr):
        strom.reconfigure(encoding="utf-8", errors="replace")
    print("=== Aufnahme für ADDISON Direkt ===\n\nBitte NUR mit einem Testmandanten und erfundenen Belegen benutzen.\n")
    try:
        datei = asyncio.run(aufnehmen())
    except (KeyboardInterrupt, EOFError):
        print("\nAbgebrochen.")
        return 1
    except Error as f:
        print(f"\nDer Browser wurde geschlossen oder reagiert nicht: {str(f)[:300]}")
        return 1
    print(f"\nFertig: {datei}\nBitte die Datei öffnen und nachsehen, dass keine Namen oder Nummern darin stehen.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
