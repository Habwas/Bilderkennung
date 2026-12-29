"""ADDISON Direkt im Browser bedienen: Belege herunterladen, umbenennen und in Bereiche verschieben.

Der Mensch meldet sich selbst an und öffnet den Ordner. Das Programm klickt im Menü eines Belegs nur auf „Herunterladen“ und
„Verschieben“, nie auf etwas anderes. Passt etwas nicht genau, bricht es bei diesem Beleg ab, statt zu raten.
"""

from __future__ import annotations

import base64
import json
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Error, sync_playwright

from . import bericht, kategorien
from .mandant import ordner as mandanten_ordner

WARTEN = 10.0  # Sekunden auf eine Reaktion der Seite
_SPEICHERN = re.compile(r"^\s*(Speichern|Übernehmen|Sichern|OK)\s*$", re.I)
_ANMELDEN = re.compile(r"^\s*(Anmelden|Einloggen|Log ?in|Sign in|Weiter|Next|Continue)\s*$", re.I)
_ZU = re.compile(r"^\s*(Schließen|Zurück|Abbrechen|close)\s*$", re.I)
_ENDUNG = re.compile(r"(?i)\.(pdf|jpe?g|png|tiff?|bmp|webp|heic)$")


class PortalFehler(Exception):
    """Dieser Schritt ging nicht. Der Text ist für den Menschen am Bildschirm."""


# Merkmal der drei Punkte: Bauart und Klassen des Knopfs und seiner Eltern, keine Inhalte
_LERNEN = r"""
() => {
  if (window.__lernt) return; window.__lernt = true;
  const teil = (e) => {
    let s = e.tagName.toLowerCase();
    const t = e.getAttribute('data-testid'); if (t && !/\d/.test(t)) s += `[data-testid="${CSS.escape(t)}"]`;
    const r = e.getAttribute('role'); if (r) s += `[role="${CSS.escape(r)}"]`;
    for (const k of e.classList) if (!/(active|focus|hover|open|select|press|visited|ripple|\d{3,})/i.test(k)) s += '.' + CSS.escape(k);
    return s;
  };
  window.addEventListener('click', (ev) => {
    const weg = ev.composedPath().filter(x => x.nodeType === 1);
    const e = weg.find(x => /^(button|a)$/i.test(x.tagName) || x.getAttribute('role') === 'button') || weg.find(x => !x.closest('svg') || x.tagName.toLowerCase() === 'svg');
    const teile = []; let x = e;
    for (let i = 0; x && i < 4 && x.tagName !== 'BODY'; i++, x = x.parentElement) teile.unshift(teil(x));
    window.__gelernt(teile.join(' > '));
  }, true);
}
"""
_KARTE = r"""
(el, sel) => {
  let c = el;
  if (document.querySelectorAll(sel).length > 1) while (c.parentElement && c.parentElement.querySelectorAll(sel).length === 1) c = c.parentElement;
  else while (c.parentElement && c.parentElement !== document.body && !/\p{L}{2}/u.test([...c.children].filter(k => !k.contains(el)).map(k => k.innerText || '').join(' '))) c = c.parentElement;
  return c;
}
"""
# Die Texte einer Karte einzeln: Name, Datum und Größe können ohne Zeilenumbruch nebeneinander stehen
_STUECKE = r"""
(c) => { const w = document.createTreeWalker(c, NodeFilter.SHOW_TEXT), aus = [];
  while (w.nextNode()) { const t = w.currentNode.data.trim().replace(/\s+/g, ' '); if (t && w.currentNode.parentElement.getClientRects().length) aus.push(t); }
  return aus; }
"""
# Alle sichtbaren Textstücke in Reihenfolge; das Element bekommt eine Nummer zum Wiederfinden
_TEXTE = r"""
() => {
  const aus = []; let n = 0;
  const wurzeln = [...document.querySelectorAll('[role=dialog],[role=alertdialog],dialog[open],.modal,[aria-modal=true]')].filter(e => e.getClientRects().length);
  const wurzel = wurzeln.length ? wurzeln[wurzeln.length - 1] : document.body;
  document.querySelectorAll('[data-sa-nr]').forEach(e => e.removeAttribute('data-sa-nr'));
  for (const e of wurzel.querySelectorAll('*')) {
    const option = e.tagName === 'OPTION';
    if (!option && (!e.getClientRects().length || /^(SCRIPT|STYLE|SELECT)$/.test(e.tagName))) continue;
    const eigen = [...e.childNodes].filter(k => k.nodeType === 3).map(k => k.data).join(' ').trim();
    if (!eigen) continue;
    e.setAttribute('data-sa-nr', ++n);
    aus.push({nr: n, text: eigen, option});
  }
  return aus;
}
"""


def _eng(text: str) -> str:
    text = re.sub(r"\(\d+\)\s*$", "", text or "")  # Anzahl der Belege hinter dem Namen
    return re.sub(r"[\W_]+", "", text).lower()


_BEREICHE = list(dict.fromkeys(k.bereich for k in kategorien.ALLE))
_JE_BEREICH = {k.je: k.bereich for k in kategorien.ALLE if k.je in ("kind", "konto", "objekt")}


def eng_zeile(text: str) -> str:
    """Wie _eng. Die Überschriften je Person heißen auf der Kanzleiseite anders: „Anlage N …“ statt „Nichtselbständige Arbeit …“."""
    text = " ".join((text or "").split())
    m = re.fullmatch(r"(Anlage N|Nichtselbständige Arbeit|Renten und andere Leistungen)\b\s*(.*?)\s*(?:\(\d+\))?", text, re.I)
    if not m:
        return _eng(text)
    bereich = next(b for b in kategorien.PFLICHTIG if b.lower().startswith("renten") == m[1].lower().startswith("renten"))
    if re.fullmatch(r"(?i)[-–:]?\s*Ehegatte(?:\s*/\s*Lebenspartner(?:\(in\))?)?", m[2]):
        return _eng(kategorien.EHEGATTE[bereich].split("|")[0])
    if m[2] and not re.search(r"(?i)[:/>|›»]| [-–] |ehega", m[2]) and len(m[2]) <= 30 or not m[2] and m[1].lower() == "anlage n":
        return _eng(kategorien.PFLICHTIG[bereich].split("|")[0])
    return _eng(text)


def ist_kopf(text: str) -> bool:
    """Überschrift eines Bereichs, auch „Kapitalvermögen - ING DiBa AG, 4711“ oder „Kinder - Paul“."""
    eng, bereiche = eng_zeile(text), {_eng(b) for b in _BEREICHE}
    personen = {_eng(x.split("|")[0]) for d in (kategorien.EHEGATTE, kategorien.PFLICHTIG) for x in d.values()}
    return eng in bereiche or any(len(b) > 12 and eng.startswith(b) for b in bereiche | personen) \
        or bool(re.match(rf"(?i)(?:{'|'.join(map(re.escape, _BEREICHE))})\s+[-–]\s", text.strip()))


def kopf_mit_name(k: kategorien.Kategorie, wer: str) -> str:
    """„Kapitalvermögen - ING“ in vergleichbarer Form, leer bei Bereichen ohne Namen."""
    return _eng(k.bereich) + _eng(wer) if k.je in _JE_BEREICH and wer else ""


def stufen_von(k: kategorien.Kategorie, wer: str) -> list[str]:
    """Bereich, Name und Unterordner in vergleichbarer Form. Hinter „|“ ist der Name geraten und zählt nicht."""
    if k.je == "person":
        teile = [(kategorien.EHEGATTE if wer == "ehegatte" else kategorien.PFLICHTIG)[k.bereich], k.punkt]
    else:
        teile = [k.bereich, wer, k.punkt]
    return [_eng(s.split("|")[0]) for s in teile if s]


def ziel_finden(texte: list[dict], k: kategorien.Kategorie, wer: str) -> dict | None:
    """Der eine passende Eintrag in der Liste „Verschieben“, sonst None. texte: {"nr", "text"} in Reihenfolge.

    Zwei Formen: alles in einer Zeile („Sonderausgaben: Spenden …“) oder Überschrift und darunter die Unterordner.
    """
    stufen = stufen_von(k, wer)
    zeilen = [(t, eng_zeile(t["text"])) for t in texte]

    def in_einer(eng: str) -> bool:
        stelle = 0
        for i, s in enumerate(stufen):
            fund = eng.find(s, stelle)
            if fund < 0 or i == 0 and fund != 0:
                return False
            stelle = fund + len(s)
        # „Sonstiges“ oder „Einnahmen“ muss am Ende stehen, sonst passt auch ein längerer Name
        return "|" in k.punkt or stelle == len(eng)

    if len(stufen) > 1:
        eine = [t for t, eng in zeilen if in_einer(eng)]
        if eine:
            return eine[0] if len(eine) == 1 else None

    # Dritte Form: Bereich und Name zusammen in der Überschrift („Kinder - Paul“), darunter die Unterordner
    if mit_name := kopf_mit_name(k, wer):
        stellen = [i for i, (_, eng) in enumerate(zeilen) if eng == mit_name]
        if stellen:
            if len(stellen) > 1:
                return None
            funde = []
            for t, eng in zeilen[stellen[0] + 1:]:
                if ist_kopf(t["text"]):
                    break
                if eng == stufen[-1] if "|" not in k.punkt else eng.startswith(stufen[-1]):
                    funde.append(t)
            return funde[0] if len(funde) == 1 else None

    koepfe = {_eng(x.split("|")[0]) for x in {q.bereich for q in kategorien.ALLE if q.je != "person"} | set(kategorien.EHEGATTE.values()) | set(kategorien.PFLICHTIG.values())}

    def ist(eng: str, s: str, genau: bool) -> bool:
        return eng == s if genau else eng.startswith(s)

    kopf_genau = k.je != "person"
    anfaenge = [i for i, (_, eng) in enumerate(zeilen) if ist(eng, stufen[0], kopf_genau)]
    if len(stufen) == 1:
        return zeilen[anfaenge[0]][0] if len(anfaenge) == 1 else None
    funde = []
    for a in anfaenge:
        ende = next((i for i in range(a + 1, len(zeilen)) if zeilen[i][1] != stufen[0] and (any(zeilen[i][1].startswith(q) for q in koepfe if len(q) > 12 or zeilen[i][1] == q) or ist_kopf(zeilen[i][0]["text"]))
                     and not ist(zeilen[i][1], stufen[-1], "|" not in k.punkt)), len(zeilen))
        abschnitt = zeilen[a + 1:ende]
        if len(stufen) == 3:
            namen = [i for i, (_, eng) in enumerate(abschnitt) if eng == stufen[1]]
            if len(namen) != 1:
                continue
            punkte = {_eng(q.punkt.split("|")[0]) for q in kategorien.ALLE if q.bereich == k.bereich}
            rest = abschnitt[namen[0] + 1:]
            bis = next((i for i, (_, eng) in enumerate(rest) if not any(eng.startswith(q) for q in punkte)), len(rest))
            abschnitt = rest[:bis]
        funde += [t for t, eng in abschnitt if ist(eng, stufen[-1], "|" not in k.punkt)]
    funde = list({t["nr"]: t for t in funde}.values())  # „Beteiligungen“ ist Bereich und Unterordner zugleich
    return funde[0] if len(funde) == 1 else None


def auswahl_finden(texte: list[dict]) -> dict[str, list[str]]:
    """Kinder, Konten und Objekte, die in der Liste „Verschieben“ stehen, genau so geschrieben wie dort."""
    bekannt = {_eng(x.split("|")[0]) for q in kategorien.ALLE for x in (q.bereich, q.punkt)}
    gekuerzt = tuple(_eng(q.punkt.split("|")[0]) for q in kategorien.ALLE if "|" in q.punkt)
    trenner = r"[\s:/>|›»–-]+"
    ergebnis: dict[str, list[str]] = {}
    for je in ("kind", "konto", "objekt"):
        punkte = [k for k in kategorien.ALLE if k.je == je]
        namen: list[str] = []
        for i, t in enumerate(texte):
            zeile, danach = t["text"].strip(), _eng(texte[i + 1]["text"]) if i + 1 < len(texte) else ""
            for k in punkte:
                anfang, _, rest = k.punkt.partition("|")
                eine = re.fullmatch(rf"{re.escape(k.bereich)}{trenner}(.+?){trenner}{re.escape(anfang)}{'.*' if rest else ''}", zeile, re.I)
                name = eine[1] if eine else zeile if danach and (danach.startswith(_eng(anfang)) if rest else danach == _eng(anfang)) else ""
                # Nur anbieten, was sich beim Verschieben auch wiederfinden lässt
                if name and name not in namen and _eng(name) and _eng(name) not in bekannt and not _eng(name).startswith(gekuerzt) and ziel_finden(texte, k, name):
                    namen.append(name)
        if not namen:  # „Kinder - Paul“ als Überschrift, die Unterordner sind noch zugeklappt
            koepfe = [m[1] for t in texte if (m := re.fullmatch(rf"{re.escape(_JE_BEREICH[je])}\s+[-–]\s+(.+?)[\s,;]*(?:\(\d+\))?", t["text"].strip(), re.I))]
            namen = [n for n in koepfe if _eng(n) and _eng(n) not in bekannt and not re.search(r"(?i)hinzufügen", n) and [_eng(x) for x in koepfe].count(_eng(n)) == 1]
        ergebnis[je] = namen
    return ergebnis


def einstellungen_datei() -> Path:
    return mandanten_ordner().parent / "portal.json"


def einstellungen() -> dict:
    try:
        d = json.loads(einstellungen_datei().read_text("utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def merken(**werte) -> None:
    datei = einstellungen_datei()
    datei.parent.mkdir(parents=True, exist_ok=True)
    datei.write_text(json.dumps({**einstellungen(), **werte}, ensure_ascii=False, indent=1), "utf-8")


def adresse_pruefen(text: str) -> str:
    u = urlsplit(text.strip() if "://" in text else f"https://{text.strip()}")
    if u.scheme != "https" and u.hostname != "127.0.0.1" or not u.hostname:
        raise PortalFehler("Die Adresse muss mit https:// beginnen.")
    return u.geturl()


class Portal:
    """Alle Aufrufe müssen aus demselben Thread kommen."""

    def __init__(self, adresse: str, sichtbar: bool = True):
        self.pw = sync_playwright().start()
        self.browser = None
        try:
            for kanal in ("msedge", "chrome"):
                try:
                    self.browser = self.pw.chromium.launch(channel=kanal, headless=not sichtbar)
                    break
                except Error:
                    continue
            if not self.browser:
                raise PortalFehler("Weder Edge noch Chrome lässt sich starten.")
            # Privates Fenster: Die Anmeldung liegt nur im Arbeitsspeicher
            self.kontext = self.browser.new_context(no_viewport=True, accept_downloads=True) if sichtbar else self.browser.new_context(accept_downloads=True)
            self.kontext.set_default_timeout(WARTEN * 1000)
            self.klicks: list[str] = []
            self.kontext.expose_binding("__gelernt", lambda quelle, s: self.klicks.append(s))
            self.seite = self.kontext.new_page()
            self.punkte = einstellungen().get("punkte", "")
            try:
                self.seite.goto(adresse, wait_until="domcontentloaded", timeout=30000)
            except Error:
                pass  # die Meldung des Browsers steht im Fenster
        except BaseException:
            self.schliessen()
            raise

    def schliessen(self) -> None:
        for zu in ((self.browser.close if self.browser else None), self.pw.stop):
            try:
                if zu:
                    zu()
            except Exception:
                pass

    def pause(self, sekunden: float) -> None:
        self.seite.wait_for_timeout(sekunden * 1000)

    def _bis(self, frage, sekunden: float = WARTEN):
        """Fragt immer wieder, bis etwas Wahres kommt. Seiten bauen sich währenddessen um, das ist kein Fehler."""
        ende = time.monotonic() + sekunden
        while True:
            try:
                if ergebnis := frage():
                    return ergebnis
            except Error:
                if self.seite.is_closed():
                    raise PortalFehler("Das Browserfenster wurde geschlossen.") from None
            if time.monotonic() > ende:
                return None
            self.pause(0.25)

    # --- Anmelden ---

    def anmelden(self, zugang, vertrauen, sekunden: float = 25) -> bool:
        """Trägt die Zugangsdaten höchstens einmal ein, damit ein falsches Passwort das Konto nicht sperrt.

        Nur in der Hauptseite, nur über https und nur auf bekannten Seiten; sonst entscheidet vertrauen(rechnername).
        """
        bericht.schritt("Anmelden")
        benutzer_da, gefragt, ende = False, set(), time.monotonic() + sekunden
        while time.monotonic() < ende:
            try:
                u = urlsplit(self.seite.url)
                passwort = self._sichtbar("input[type=password]")
                name = self._sichtbar("input[autocomplete=username], input[type=email], input[name*=user i], input[id*=user i], input[name*=login i]:not([type=submit]), "
                                      "input[id*=login i]:not([type=submit]), input[name*=benutzer i], input[id*=benutzer i], input[name*=mail i]")
                if (passwort or name and not benutzer_da) and u.hostname and (u.scheme == "https" or u.hostname == "127.0.0.1"):
                    if u.hostname not in zugang.seiten:
                        if u.hostname in gefragt or not vertrauen(u.hostname):
                            return False
                        gefragt.add(u.hostname)
                        zugang.seiten.append(u.hostname)
                        ende = time.monotonic() + sekunden
                        continue  # die Seite kann inzwischen eine andere sein
                    if name and not benutzer_da:
                        name.fill(zugang.benutzer)
                        benutzer_da = True
                        if not passwort:
                            self._absenden(name)  # Passwort kommt auf der nächsten Seite
                    if passwort:
                        passwort.fill(zugang.passwort)
                        self._absenden(passwort)
                        return True
            except Error:  # ohne Einzelheiten: Die Meldung könnte das Passwort enthalten
                if self.seite.is_closed():
                    raise PortalFehler("Das Browserfenster wurde geschlossen.") from None
            self.pause(0.5)
        return False

    def _absenden(self, feld) -> None:
        knopf = next((k for k in self.seite.get_by_role("button", name=_ANMELDEN).all() if k.is_visible() and k.is_enabled()), None)
        if knopf:
            knopf.click(no_wait_after=True)
        else:
            feld.press("Enter")

    def _sichtbar(self, auswahl: str):
        return next((e for e in self.seite.locator(auswahl).all() if e.is_visible() and e.is_editable()), None)

    # --- Die Liste ---

    def _knoepfe(self) -> list:
        """Die drei Punkte aller Belege, die gerade zu sehen sind."""
        if not self.punkte:
            return []
        for seite in reversed(self.kontext.pages):
            for rahmen in seite.frames:
                try:
                    treffer = rahmen.query_selector_all(self.punkte)
                except Error:
                    continue
                if treffer:
                    self.seite, self.rahmen = seite, rahmen
                    return treffer
        return []

    def lernen(self, abbruch=lambda: False, sekunden: float = 300) -> None:
        """Wartet, bis der Mensch einmal auf die drei Punkte eines Belegs klickt und das bekannte Menü aufgeht."""
        bericht.schritt("Warte auf Klick auf die drei Punkte")
        self.klicks.clear()
        ende = time.monotonic() + sekunden
        while time.monotonic() < ende and not abbruch():
            for seite in self.kontext.pages:
                for rahmen in seite.frames:
                    try:
                        rahmen.evaluate(_LERNEN)
                    except Error:
                        pass
            if self.klicks:
                merkmal = self.klicks[-1]
                self.klicks.clear()
                self.pause(0.8)
                if self._menuepunkt("Verschieben") and self._menuepunkt("Herunterladen"):
                    self.punkte = merkmal
                    if self._knoepfe():
                        merken(punkte=merkmal)
                        self.seite.keyboard.press("Escape")
                        self.pause(0.4)
                        return
                    self.punkte = ""
            self.pause(0.3)
        raise PortalFehler("Die drei Punkte wurden nicht erkannt.")

    def _karten(self) -> list[tuple[str, object, object]]:
        """(Name, Karte, Knopf) je Beleg."""
        ergebnis = []
        for knopf in self._knoepfe():
            karte = knopf.evaluate_handle(_KARTE, self.punkte).as_element()
            zeilen = [z for z in karte.evaluate(_STUECKE) if re.search(r"\w", z)]
            zeilen = [z for z in zeilen if not re.fullmatch(r"more_vert|[⋮…. ]+", z)]
            name = next((z for z in zeilen if _ENDUNG.search(z)), zeilen[0] if zeilen else "")
            if name:
                ergebnis.append((name, karte, knopf))
        return ergebnis

    def namen(self) -> list[str]:
        """Alle Belege im offenen Ordner. Scrollt, bis keine neuen mehr kommen."""
        self._bis(self._knoepfe)
        vorher = -1
        while len(k := self._knoepfe()) != vorher:
            vorher = len(k)
            if k:
                k[-1].scroll_into_view_if_needed()
                self.pause(0.8)
        return [n for n, _, _ in self._karten()]

    def _einer(self, name: str) -> tuple[object, object]:
        gleiche = self._bis(lambda: [(k, p) for n, k, p in self._karten() if n == name])
        if not gleiche:
            raise PortalFehler("Der Beleg ist in der Liste nicht mehr zu finden.")
        if len(gleiche) > 1:
            raise PortalFehler("Mehrere Belege heißen gleich, bitte von Hand.")
        return gleiche[0]

    # --- Menü ---

    def _menuepunkt(self, text: str):
        """Der sichtbare Menüpunkt mit genau diesem Text."""
        for rahmen in self.seite.frames:
            for wo in (rahmen.get_by_role("menuitem", name=text, exact=True), rahmen.get_by_text(text, exact=True)):
                sichtbare = [e for e in wo.all() if e.is_visible()]
                if sichtbare:
                    return sichtbare[-1]
        return None

    def _menue(self, name: str, punkt: str) -> None:
        karte, knopf = self._einer(name)
        karte.scroll_into_view_if_needed()
        karte.hover()
        bericht.schritt(f"Menü öffnen für „{punkt}“")
        knopf.click()
        if not (eintrag := self._bis(lambda: self._menuepunkt(punkt))):
            self.seite.keyboard.press("Escape")
            raise PortalFehler(f"Im Menü fehlt „{punkt}“.")
        eintrag.click()

    # --- Herunterladen ---

    def herunterladen(self, name: str, ordner: Path, nummer: int) -> Path:
        """Als Download oder, falls die PDF in einem neuen Fenster aufgeht, von dort."""
        laden, fenster = [], []
        seite = self.seite
        bericht.schritt("Herunterladen")
        self.kontext.on("page", fenster.append)
        seite.on("download", laden.append)
        try:
            self._menue(name, "Herunterladen")
            ende = time.monotonic() + 60
            while time.monotonic() < ende and not laden:
                for f in fenster:
                    if not getattr(f, "_sa", False):
                        f._sa = True
                        f.on("download", laden.append)
                    if f.is_closed() or not re.match(r"(https?|blob):", f.url):
                        continue
                    self.pause(1.5)  # vielleicht wird doch noch ein Download daraus
                    if laden:
                        break
                    inhalt = self._aus_fenster(f)
                    if inhalt:
                        ziel = ordner / f"{nummer:03d}.pdf"
                        ziel.write_bytes(inhalt)
                        return ziel
                self.pause(0.25)
            if not laden:
                raise PortalFehler("Das Herunterladen hat nicht begonnen.")
            bericht.schritt("Download begonnen")
            endung = Path(laden[0].suggested_filename).suffix.lower()
            ziel = ordner / f"{nummer:03d}{endung if re.fullmatch(r'\.\w{1,5}', endung) else '.pdf'}"
            # Edges eigene Download-Datei blieb im Test hängen, deshalb zuerst dieselbe Adresse direkt holen
            if inhalt := self._holen(laden[0].url):
                laden[0].cancel()
                ziel.write_bytes(inhalt)
                return ziel
            bericht.schritt("Direkt holen ging nicht, warte auf Edge")
            laden[0].save_as(ziel)
            return ziel
        finally:
            self.kontext.remove_listener("page", fenster.append)
            seite.remove_listener("download", laden.append)
            for f in fenster:
                try:
                    f.close()
                except Error:
                    pass

    def _aus_fenster(self, f) -> bytes | None:
        inhalt = self._holen(f.url)
        return inhalt if inhalt and b"%PDF" in inhalt[:1024] else None

    def _holen(self, url: str) -> bytes | None:
        try:
            if url.startswith("blob:"):
                roh = self.seite.evaluate("""async u => { const b = new Uint8Array(await (await fetch(u, {signal: AbortSignal.timeout(60000)})).arrayBuffer());
                    let s = ''; for (let i = 0; i < b.length; i += 32768) s += String.fromCharCode(...b.subarray(i, i + 32768)); return btoa(s); }""", url)
                return base64.b64decode(roh)
            r = self.kontext.request.get(url, timeout=60000)
            # Eine Anmelde- oder Fehlerseite ist kein Beleg
            return r.body() if r.ok and "html" not in r.headers.get("content-type", "") else None
        except Error:
            return None

    # --- Umbenennen ---

    def _feld(self, alt: str):
        """Das Eingabefeld „Bezeichnung“, in dem der bisherige Name steht. Ein anderes Feld wird nie benutzt."""
        def suchen():
            for seite in reversed(self.kontext.pages):
                for rahmen in seite.frames:
                    for e in rahmen.locator("input:not([type=password]):not([type=hidden]), textarea").all():
                        if e.is_visible() and e.is_editable() and _ENDUNG.sub("", e.input_value().strip()) == _ENDUNG.sub("", alt):
                            return seite, e
            return None

        beginn, geklickt = time.monotonic(), []

        def suchen_oder_klicken():
            if fund := suchen():
                return fund
            if not geklickt and time.monotonic() - beginn > 0.8:  # steht der Name nur als Text da: anklicken
                for seite in reversed(self.kontext.pages):
                    for rahmen in seite.frames:
                        for e in rahmen.get_by_text(re.compile(r"^\s*Bezeichnung\s*:?\s*$")).all():
                            if e.is_visible():
                                e.click(timeout=2000)
                                geklickt.append(e)
                                return None
            return None

        if fund := self._bis(suchen_oder_klicken):
            return fund
        raise PortalFehler("Das Feld „Bezeichnung“ mit dem bisherigen Namen wurde nicht gefunden.")

    def umbenennen(self, alt: str, neu: str) -> str:
        """Liefert den neuen Namen, wie er in der Liste steht."""
        if _ENDUNG.sub("", alt) == neu:
            return alt
        bericht.schritt("Umbenennen: Beleg öffnen")
        karte, _ = self._einer(alt)
        liste, url, fenster = self.seite, self.seite.url, len(self.kontext.pages)
        titel = karte.evaluate_handle("""(c, n) => [...c.querySelectorAll('*')].filter(e => !e.closest('svg')
            && e.textContent.trim().replace(/\\s+/g, ' ') === n).pop() || null""", alt).as_element()
        (titel or karte).click()
        try:
            seite, feld = self._feld(alt)
            bericht.schritt("Umbenennen: Feld gefunden")
            endung = _ENDUNG.search(feld.input_value().strip())
            feld.click()
            feld.fill(neu + (endung[0] if endung else ""))
            speichern = [k for r in seite.frames for k in r.get_by_role("button", name=_SPEICHERN).all() if k.is_visible() and k.is_enabled()]
            if speichern:
                speichern[-1].click()
            else:
                feld.press("Enter")
                try:
                    feld.blur(timeout=1000)
                except Error:
                    pass  # das Feld ist nach Enter schon weg
            self.pause(1)
        finally:
            self._zurueck(liste, url, fenster)
        fertig = self._bis(lambda: [n for n, _, _ in self._karten() if _ENDUNG.sub("", n) == neu])
        if not fertig:
            raise PortalFehler("Der neue Name steht nicht in der Liste, bitte nachsehen.")
        return fertig[0]

    def _zurueck(self, liste, url: str, fenster: int) -> None:
        for f in self.kontext.pages[fenster:]:
            f.close()
        self.seite = liste
        if liste.url != url:
            try:
                liste.go_back(wait_until="domcontentloaded")
            except Error:
                pass
        else:
            for r in liste.frames:
                knoepfe = [k for k in r.get_by_role("button", name=_ZU).all() if k.is_visible()]
                if knoepfe:
                    knoepfe[-1].click()
                    break
            else:
                liste.keyboard.press("Escape")
        self.pause(0.5)
        if not self._bis(self._knoepfe):
            raise PortalFehler("Die Liste der Belege ist nicht wieder aufgegangen.")

    # --- Verschieben ---

    def verschieben(self, name: str, k: kategorien.Kategorie, wer: str) -> None:
        self._menue(name, "Verschieben")
        bericht.schritt("Verschieben: Bereich suchen")

        def suchen():
            for rahmen in self.seite.frames:
                texte = rahmen.evaluate(_TEXTE)
                if ziel := ziel_finden(texte, k, wer):
                    return rahmen, ziel
            return None

        fund = self._bis(suchen, 6)
        if not fund:
            bericht.schreiben(f"Bereich nicht gefunden: {k.schluessel}", seiten=[self.seite])
            self._abbrechen()
            raise PortalFehler("Der Bereich ist in der Liste „Verschieben“ nicht eindeutig zu finden.")
        bericht.schritt("Verschieben: Bereich gefunden")
        rahmen, ziel = fund
        eintrag = rahmen.locator(f'[data-sa-nr="{ziel["nr"]}"]')
        if ziel.get("option"):
            wert = eintrag.evaluate("e => e.index")
            eintrag.locator("xpath=ancestor::select").select_option(index=wert)
        else:
            eintrag.scroll_into_view_if_needed()
            eintrag.click()

        def knopf():
            alle = [b for r in self.seite.frames for b in r.get_by_role("button", name="Verschieben", exact=True).all() if b.is_visible() and b.is_enabled()]
            return alle[-1] if alle else None

        if not (los := self._bis(knopf, 5)):
            self._abbrechen()
            raise PortalFehler("Der Knopf „Verschieben“ ist nicht anklickbar.")
        los.click()
        if not self._bis(lambda: name not in [n for n, _, _ in self._karten()]):
            self._abbrechen()
            raise PortalFehler("Der Beleg liegt noch im alten Ordner, bitte nachsehen.")

    def _abbrechen(self) -> None:
        for r in self.seite.frames:
            for b in r.get_by_role("button", name=re.compile(r"^\s*Abbrechen\s*$")).all():
                if b.is_visible():
                    b.click()
                    return
        self.seite.keyboard.press("Escape")
        self.pause(0.3)
