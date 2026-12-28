"""Vergleicht Modelle beim Auslesen der erfundenen Testscans, an den echten Ollama-Servern.

Aufruf aus dem Projektordner:

    python -m testdaten.scan_probe gemma4:e4b qwen3-vl:8b
    python -m testdaten.scan_probe qwen3-vl:8b+gemma4:e4b        abschreiben mit dem ersten, zuordnen mit dem zweiten
    python -m testdaten.scan_probe --server http://192.168.178.32:11434 gemma4:e4b      nur dieser Rechner

Jedes Modell muss auf den benutzten Rechnern installiert sein (ollama pull …). Die Testscans sind
sauberer als echte Belege: ein Gewinner hier ist ein Hinweis, kein Beweis.
"""

import sys
import tempfile
import time
from decimal import Decimal
from pathlib import Path

from rechnungsassistent import auswertung, ki, pruefung, scans
from rechnungsassistent.freigabe import Freigabe
from rechnungsassistent.postfach import Anhang, Mail

from . import erzeugen
from . import scans as testscans

KATEGORIEN = ["Verpflegung", "Material", "Fahrtkosten", "Porto", "Sonstiges"]
# Je Testscan: Art, Betrag, Nachname der Person (leer: keine), Wörter, die in der Abschrift stehen müssen
SOLL = [
    ("erstattung", "23.40", "Mustermann", ["Supermarkt", "23,40", "Erika", "Jugendabend"]),
    ("erstattung", "39.45", "Beispiel", ["Supermarkt", "23,40", "Baumarkt", "16,05", "Max Beispiel"]),
    ("kollekte", "184.50", "", ["Kollektenprotokoll", "Brot für die Welt", "184,50", "13.12.2026"]),
    ("erstattung", "27.90", "Mustermann", ["Schlüsseldienst", "27,90", "bar bezahlt", "S-778"]),
    ("rechnung", "1190.00", "", ["Tontechnik", "1.190,00", "T-2026-77", "Mischpult"]),
    ("erstattung", "35.00", "Mustermann", ["Blumenladen", "35,00", "Advent"]),
]


def _glatt(text: str) -> str:
    return " ".join(text.lower().split())


def _auswerten(antwort: dict) -> tuple[str, Decimal | None, list[str]]:
    """Wie das Programm nach der KI: Beträge ergänzen und prüfen, dann Art, Betrag und Namen."""
    a = antwort
    scans.summen_ergaenzen(a)
    scans.barauszahlung_abziehen(a)
    scans.rueckgeld_abziehen(a)
    if a["art"] == "erstattung":
        scans.posten_pruefen(a)
        scans.hand_summe(a)
        scans.posten_abgleichen(a)
    einzel = [pruefung.betrag_lesen(x["betrag"]) for x in a.get("einzelbetraege", [])]
    if not einzel or None in einzel:
        betrag = None
    elif a["art"] == "kollekte":
        betrag = auswertung.kollekte_betrag(einzel)[0]
    else:
        betrag = sum(einzel, Decimal(0))
    return a["art"], betrag, scans.namen_auf_dem_zettel(a)


def pruefen(schlange: ki.Warteschlange) -> None:
    faelle = list(testscans.faelle().items())
    beginn = time.time()
    auftraege = []
    for name, inhalt in faelle:
        aus = auswertung.auswerten(Mail(name, scan=(2026, name), anhaenge=[Anhang(name, "pdf", inhalt)]))
        auftraege.append(schlange.abgeben(ki.Auftrag("scan", aus.text, aus.ki_bilder, KATEGORIEN,
                                                     seiten=list(aus.ki_seiten))))
    punkte = woerter = woerter_soll = 0
    for (name, _), auftrag, (art_soll, betrag_soll, person_soll, soll) in zip(faelle, auftraege, SOLL):
        if not auftrag.fertig.wait(3600) or not auftrag.ergebnis:
            print(f"  {name}: nicht fertig oder fehlgeschlagen", flush=True)
            continue
        abschrift = _glatt("\n".join(t or "" for t in auftrag.ergebnis.get("abschrift", [])))
        da = [w for w in soll if _glatt(w) in abschrift]
        art, betrag, namen = _auswerten(auftrag.ergebnis)
        ok_art, ok_betrag = art == art_soll, betrag == Decimal(betrag_soll)
        ok_person = not person_soll or any(person_soll.lower() in n.lower() for n in namen)
        punkte += ok_art + ok_betrag + ok_person
        woerter, woerter_soll = woerter + len(da), woerter_soll + len(soll)
        fehlt = [w for w in soll if w not in da]
        print(f"  {name}: Art {'ok' if ok_art else art}, Betrag {'ok' if ok_betrag else betrag}, "
              f"Person {'ok' if ok_person else 'falsch'}, Abschrift {len(da)}/{len(soll)}"
              + (f" (fehlt: {', '.join(fehlt)})" if fehlt else ""), flush=True)
    print(f"  Ergebnis: {punkte}/{3 * len(SOLL)} Punkte, Abschrift {woerter}/{woerter_soll} Wörter, "
          f"{time.time() - beginn:.0f} s", flush=True)


def main() -> None:
    args = sys.argv[1:]
    nur = None
    if args[:1] == ["--server"]:
        nur, args = args[1], args[2:]
    if not args:
        print(__doc__)
        return
    with tempfile.TemporaryDirectory() as tmp:
        freigabe = Freigabe(erzeugen.alles(Path(tmp) / "t"))
        server = [Freigabe._server(nur)] if nur else freigabe.server  # nur Adressen im Heimnetz
        for eintrag in args:
            abschreiben, _, zuordnen = eintrag.partition("+")
            print(f"Abschreiben {abschreiben}, zuordnen {zuordnen or abschreiben}, Rechner: {', '.join(server)}",
                  flush=True)
            schlange = ki.Warteschlange(server, zuordnen or abschreiben, modell_abschreiben=abschreiben)
            try:
                pruefen(schlange)
            finally:
                schlange.beenden()


if __name__ == "__main__":
    main()
