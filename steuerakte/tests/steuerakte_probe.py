"""Erfundene Steuerunterlagen erzeugen und mit den echten Modellen einordnen.

    python -m tests.steuerakte_probe          alle Fälle, zeigt Treffer und Zeit
"""

import io
import sys
import time
from pathlib import Path

import pypdfium2
from fpdf import FPDF

from steuerakte import ablage, erkennen
from steuerakte.mandant import Mandant

ZIEL = Path(__file__).parent / "ausgabe" / "steuerakte"
MANDANT = Mandant("Max Mustermann", "Erika Mustermann", ["Lena", "Paul"], ["ING Depot 4711", "Sparkasse Musterstadt"], ["Beispielweg 7"])
AN = "Max Mustermann\nMusterstr. 1\n08056 Zwickau\n\n"

# Dateiname wie vom Mandanten, Text, erwarteter Bereich, erwartetes „wer“, als Scan?
FAELLE = [
    ("IMG_0815", "Deutsches Rotes Kreuz e.V.\nKreisverband Musterstadt\n\n" + AN + "Musterstadt, 05.04.2023\n\nBestätigung über Geldzuwendungen im Sinne des § 10b EStG\nBetrag der Zuwendung: 150,00 EUR\nTag der Zuwendung: 12.03.2023\nEs handelt sich nicht um den Verzicht auf Erstattung von Aufwendungen.", "spenden", "", True),
    ("lohn", "Ausdruck der elektronischen Lohnsteuerbescheinigung für 2025\n\nArbeitgeber: Beispiel Technik GmbH, Zwickau\nArbeitnehmerin: Erika Mustermann\nDatum: 14.01.2026\nBruttoarbeitslohn 38.400,00\nEinbehaltene Lohnsteuer 4.210,00\nKirchensteuer 378,90", "arbeit_einnahmen", "ehegatte", False),
    ("scan0001", "Malerbetrieb Schmidt\nHauptstr. 9, 08056 Zwickau\n\n" + AN + "Rechnung Nr. 2025-118\nRechnungsdatum: 17.06.2025\nFlur und Wohnzimmer in Ihrer selbst bewohnten Wohnung streichen\nArbeitskosten 640,00 EUR\nMaterial 210,00 EUR\nGesamt inkl. MwSt 1.011,50 EUR", "handwerker", "", True),
    ("Dokument(3)", "Kita Sonnenschein\nTräger: Stadt Musterstadt\n\nFamilie Mustermann\n\nBescheinigung über gezahlte Elternbeiträge 2025\nKind: Paul Mustermann\nBetreuungskosten ohne Verpflegung: 1.920,00 EUR\nMusterstadt, 20.01.2026", "kind_betreuung", "Paul", False),
    ("bank", "ING-DiBa AG\n\n" + AN + "Steuerbescheinigung für 2025\nDepotnummer 80 0123 4711\nHöhe der Kapitalerträge 312,44 EUR\nKapitalertragsteuer 0,00 EUR\nIn Anspruch genommener Sparer-Pauschbetrag 312,44 EUR\nFrankfurt, 02.02.2026", "kapital_ertraege", "ING Depot 4711", False),
    ("Neu", "Barmer\n\n" + AN + "Bescheinigung über Ihre Beiträge zur Kranken- und Pflegeversicherung 2025\nKrankenversicherung 4.812,00 EUR\nPflegeversicherung 960,00 EUR\nWuppertal, 28.01.2026", "krankenversicherung", "", False),
    ("Foto", "Zahnarztpraxis Dr. Beispiel\n\n" + AN + "Rechnung vom 03.09.2025\nZahnersatz, Eigenanteil nach Abzug der Kassenleistung\nZu zahlen: 1.480,20 EUR", "belastungen", "", True),
    ("rente.pdf", "Deutsche Rentenversicherung Bund\n\n" + AN + "Berlin, 26.01.2026\nMitteilung zur Leistung aus der gesetzlichen Rentenversicherung\nzur Vorlage beim Finanzamt für das Jahr 2025\nRentenbetrag 14.880,00 EUR\nAnpassungsbetrag 1.120,00 EUR", "rente_gesetzlich", "", False),
    ("haus", "Hausverwaltung Meier GmbH\n\n" + AN + "Zwickau, 11.03.2026\nJahresabrechnung 2025 für Ihre vermietete Eigentumswohnung\nObjekt: Beispielweg 7, 08056 Zwickau\nNicht umlagefähige Verwaltungskosten 384,00 EUR\nInstandhaltung 610,00 EUR", "miete_werbungskosten", "Beispielweg 7", False),
    ("versicherung", "HUK-COBURG\n\n" + AN + "Coburg, 05.12.2024\nBeitragsrechnung zur Privat-Haftpflichtversicherung\nVersicherungszeitraum 01.01.2025 bis 31.12.2025\nJahresbeitrag 68,40 EUR", "vorsorge", "", False),
    ("elterngeld", "Landratsamt Zwickau, Elterngeldstelle\n\nErika Mustermann\n\nZwickau, 15.01.2026\nBescheinigung für das Finanzamt nach § 32b EStG\nIm Jahr 2025 gezahltes Elterngeld: 5.400,00 EUR", "progression", "", False),
    ("werbung", "Möbelhaus Beispiel\n\nLiebe Familie Mustermann,\nnur bis 30.08.2025: 20 % Rabatt auf alle Sofas!\nBesuchen Sie uns in Zwickau. Gutschein ausschneiden und mitbringen.", "nicht_relevant", "", False),
    ("20250412", "REWE Markt GmbH\nHauptstr. 5, 08056 Zwickau\nUID Nr. DE812706034\n\nMilch 1,19 B\nBrot 2,49 B\nBananen 1,87 B\nShampoo 2,95 A\n\nSUMME EUR 8,50\nGeg. BAR 10,00\nRückgeld 1,50\n12.04.2025 17:42 Bon-Nr. 4711 Markt 0815 Kasse 3\nVielen Dank für Ihren Einkauf", "nicht_relevant", "", True),
    ("IMG_2207", "Thalia Bücher GmbH\nInnere Schneeberger Str. 14, 08056 Zwickau\n\nFachbuch Lohnabrechnung in der Praxis 49,90\nSUMME EUR 49,90\nKartenzahlung girocard\n03.05.2025 11:20 Bon 2207 Kasse 1\nEs bediente Sie: Kasse 1", "arbeit_werbungskosten", "", True),
]


def pdf(text: str, scan: bool) -> bytes:
    p = FPDF()
    p.add_font("A", "", r"C:\Windows\Fonts\arial.ttf")
    p.set_font("A", size=12)
    p.add_page()
    p.multi_cell(0, 7, text)
    roh = bytes(p.output())
    if not scan:
        return roh
    bild = pypdfium2.PdfDocument(roh)[0].render(scale=2).to_pil().convert("L").rotate(0.7, expand=True, fillcolor=245)
    puffer = io.BytesIO()
    bild.convert("RGB").save(puffer, "PDF", resolution=144, quality=70)
    return puffer.getvalue()


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ZIEL.mkdir(parents=True, exist_ok=True)
    ki, gut = erkennen.Ki(), 0
    for name, text, bereich, wer, scan in FAELLE:
        datei = ZIEL / f"{Path(name).stem}.pdf"
        datei.write_bytes(pdf(text, scan))
        beginn = time.time()
        v = erkennen.erkennen(datei, MANDANT, ki)
        ok = (v.kategorie, v.wer) == (bereich, wer)
        gut += ok
        print(f"{'ok    ' if ok else 'FALSCH'} {time.time() - beginn:5.0f} s  {'Scan' if scan else 'Text'}  {datei.name:18} -> "
              f"{' / '.join(ablage.zielordner(v))} / {ablage.dateiname(v)}  {v.hinweise or ''}", flush=True)
    print(f"{gut} von {len(FAELLE)} richtig eingeordnet")
    return gut != len(FAELLE)


if __name__ == "__main__":
    sys.exit(main())
