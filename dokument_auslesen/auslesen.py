"""Liest eigene Dokumente (PDF, JPG, PNG …) mit Ollama aus und zeigt Text und Daten an.

    python auslesen.py "C:\\Pfad\\Rechnung.pdf"
    python auslesen.py Bon.jpg Rechnung.pdf --speichern       legt zusätzlich je eine Textdatei daneben
    python auslesen.py Rechnung.pdf --server http://192.168.178.32:11434     anderer Rechner im Heimnetz
    python auslesen.py Rechnung.pdf --ocr-modell glm-ocr      anderes Modell nur fürs Abschreiben

Die Dokumente werden nur gelesen, nie verändert, und gehen nur an den angegebenen Ollama-Rechner.
"""

import argparse
import io
import sys
import time
from datetime import date
from pathlib import Path

from PIL import Image, ImageOps

from rechnungsassistent import auswertung, ki, pruefung, scans
from rechnungsassistent.freigabe import Freigabe, FreigabeFehler
from rechnungsassistent.postfach import Anhang, Mail

KATEGORIEN = ["Verpflegung", "Material", "Fahrtkosten", "Porto", "Sonstiges"]


def als_pdf(pfad: Path) -> bytes:
    """Fotos werden im Speicher zu einer PDF, dann läuft alles wie bei einem Scan."""
    if pfad.suffix.lower() == ".pdf":
        return pfad.read_bytes()
    with Image.open(pfad) as roh:
        bild = ImageOps.exif_transpose(roh).convert("RGB")
    ziel = io.BytesIO()
    bild.save(ziel, "PDF", resolution=max(bild.size) / 11.7, quality=95)  # lange Seite wie A4
    return ziel.getvalue()


def nachpruefen(a: dict, aus: auswertung.Auswertung, schlange: ki.Warteschlange) -> list[str]:
    """Dieselben Prüfungen in derselben Reihenfolge wie im Rechnungs-Assistenten (vorgang.py)."""
    a["seiten"] = list(aus.ki_seiten)
    m = scans.summen_ergaenzen(a)
    scans.barauszahlung_abziehen(a)
    m += scans.rueckgeld_abziehen(a)
    m += scans.datum_tauschen(a)
    scans.druckdatum_ersetzen(a)
    m += scans.mwst_statt_summe(a) + scans.retoure_abziehen(a) + scans.bons_trennen(a)
    m += scans.gleicher_einkauf_entfernen(a) + scans.zahlungsbeleg_entfernen(a)
    scans.folgeseite_anhaengen(a)
    m += scans.aufstellung_entfernen(a) + scans.gesamt_notiz_entfernen(a)
    if a["art"] == "erstattung":
        scans.striche_vormerken(a, aus.ki_bilder)
        m += scans.striche_nachlesen(a, aus.ki_bilder, lambda s: ki.zeilen_lesen(schlange, s))
        m += scans.randnotizen_pruefen(a, aus.ki_bilder, lambda s: ki.randnotizen_fragen(schlange, s))
        for pruefe in (scans.posten_pruefen, scans.betrag_unter_der_summe, scans.aufstellung_abgleichen,
                       scans.hand_summe, scans.bitte_um_betrag, scans.posten_abgleichen, scans.gesamt_pruefen):
            m += pruefe(a)
    elif a["art"] == "kollekte":
        m += auswertung.kollekte_korrigieren(a)
    elif a["art"] == "rechnung":
        m += scans.skonto_pruefen(a, date.today()) + scans.anzahlung_pruefen(a)
    m += scans.mit_abschrift_vergleichen(a)[0]
    return list(dict.fromkeys(m + a.pop("info", [])))


def bericht(name: str, a: dict, aus: auswertung.Auswertung, meldungen: list[str]) -> str:
    z = [f"=== {name} ===", f"Art:              {a['art']}"]
    for titel, feld in (("Aussteller", "empfaenger_name"), ("IBAN", "iban"), ("Rechnungsnummer", "rechnungsnummer"),
                        ("Kundennummer", "kundennummer"), ("Person", "person"), ("Zweck", "kurzzweck")):
        if a.get(feld):
            z.append(f"{titel + ':':<18}{pruefung.einzeilig(str(a[feld]))}")
    for x in a.get("einzelbetraege", []):
        z.append(f"Betrag:           {x['betrag'] or '?'} {a.get('waehrung') or 'EUR'}  {x['beleg']}  {x.get('datum') or ''}".rstrip())
    for g in aus.girocodes:
        z.append(f"GiroCode:         {g}")
    if meldungen or aus.warnungen or aus.hinweise:
        z += ["", "Bitte prüfen:"] + [f"  - {t}" for t in (*aus.warnungen, *aus.hinweise, *meldungen)]
    z += ["", "Text:"]
    for i, text in enumerate(a.get("abschrift", []), 1):
        z += [f"--- Ausschnitt {i} ---", (text or "").strip()]
    return "\n".join(z) + "\n"


def lesen(pfad: Path, schlange: ki.Warteschlange) -> str | None:
    aus = auswertung.auswerten(Mail(pfad.name, scan=(date.today().year, pfad.name),
                                    anhaenge=[Anhang(pfad.name, "pdf", als_pdf(pfad))]))
    if not aus.ki_bilder:
        print(f"{pfad.name}: nichts zum Lesen gefunden. {' '.join(aus.warnungen)}", file=sys.stderr)
        return None
    auftrag = schlange.abgeben(ki.Auftrag("scan", aus.text, aus.ki_bilder, KATEGORIEN, abschrift=list(aus.ki_texte),
                                          seiten=list(aus.ki_seiten), hand=list(aus.ki_hand)))
    beginn, stand = time.time(), -1
    while not auftrag.fertig.wait(1):
        if schlange.alle_aus():
            print("Ollama antwortet nicht. Läuft es auf dem angegebenen Rechner?", file=sys.stderr)
            auftrag.abgebrochen = True
            return None
        if auftrag.abgeschrieben != stand:
            stand = auftrag.abgeschrieben
            print(f"{pfad.name}: {stand} von {len(aus.ki_bilder)} Ausschnitten gelesen "
                  f"({time.time() - beginn:.0f} s)", file=sys.stderr, flush=True)
    if not auftrag.ergebnis:
        grund = "Das Modell fehlt auf dem Ollama-Rechner (ollama pull …)." if auftrag.modell_fehlt else "Das Lesen ist fehlgeschlagen."
        print(f"{pfad.name}: {grund}", file=sys.stderr)
        return None
    a = auftrag.ergebnis
    meldungen = nachpruefen(a, aus, schlange)
    print(f"{pfad.name}: fertig nach {time.time() - beginn:.0f} s", file=sys.stderr, flush=True)
    return bericht(pfad.name, a, aus, meldungen)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("dateien", nargs="+", type=Path)
    p.add_argument("--server", default=ki.LOKAL)
    p.add_argument("--modell", default="gemma4:e4b")
    p.add_argument("--ocr-modell", default="")
    p.add_argument("--speichern", action="store_true")
    o = p.parse_args()
    for strom in (sys.stdout, sys.stderr):
        strom.reconfigure(encoding="utf-8", errors="replace")
    try:
        server = Freigabe._server(o.server)  # nur Adressen im Heimnetz
    except FreigabeFehler as e:
        p.error(str(e))
    fehler = 0
    schlange = ki.Warteschlange([server], o.modell, zeitgrenze=3600, modell_abschreiben=o.ocr_modell)
    try:
        for pfad in o.dateien:
            try:
                text = lesen(pfad, schlange)
            except OSError as e:
                print(f"{pfad}: lässt sich nicht öffnen ({e.strerror or 'kein Bild und keine PDF'})", file=sys.stderr)
                text = None
            if text is None:
                fehler = 1
                continue
            print(text)
            if o.speichern:
                ziel = pfad.with_name(pfad.name + ".ausgelesen.txt")
                try:
                    with ziel.open("x", encoding="utf-8-sig") as f:
                        f.write(text)
                    print(f"Gespeichert: {ziel}", file=sys.stderr)
                except FileExistsError:
                    print(f"Nicht gespeichert, {ziel.name} gibt es schon.", file=sys.stderr)
                    fehler = 1
    finally:
        schlange.beenden()
    return fehler


if __name__ == "__main__":
    sys.exit(main())
