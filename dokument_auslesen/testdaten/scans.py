"""Erfundene Scans wie vom Kopierer: graue A4-Seiten mit Kassenzetteln und Handschrift.

Alle Namen, IBANs und Beträge sind ausgedacht.
"""

from __future__ import annotations

import io
import random
from functools import cache
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

from .erzeugen import GESCHAEFT, MAX, TECHNIK

_FONTS = Path(r"C:\Windows\Fonts")
DRUCK, BON, HAND, HAND2 = "arial.ttf", "consola.ttf", "segoesc.ttf", "Inkfree.ttf"
BREITE, HOEHE = 1654, 2339  # A4 mit 200 dpi


def _schrift(name: str, groesse: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(_FONTS / name), groesse)


def _bon(zeilen: list[str], breite: int = 560) -> Image.Image:
    bild = Image.new("L", (breite, 60 + 34 * len(zeilen)), 246)
    stift = ImageDraw.Draw(bild)
    for i, zeile in enumerate(zeilen):
        links, _, rechts = zeile.partition("|")
        stift.text((24, 28 + 34 * i), links, fill=95, font=_schrift(BON, 25))
        if rechts:
            stift.text((breite - 24, 28 + 34 * i), rechts, fill=95, font=_schrift(BON, 25), anchor="ra")
    return bild


def _seite(bons=(), hand=(), druck=()) -> Image.Image:
    """bons: (x, y, Drehung, Zeilen), hand: (x, y, Größe, Text), druck: Zeilen einer Rechnung"""
    seite = Image.new("L", (BREITE, HOEHE), 252)
    stift = ImageDraw.Draw(seite)
    for x, y, drehung, zeilen in bons:
        bon = _bon(zeilen)
        ImageDraw.Draw(bon).rectangle((0, 0, bon.width - 1, bon.height - 1), outline=205)
        seite.paste(bon.rotate(drehung, expand=True, fillcolor=252, resample=Image.BICUBIC), (x, y))
    for i, zeile in enumerate(druck):
        stift.text((170, 200 + 52 * i), zeile, fill=30, font=_schrift(DRUCK, 32))
    for i, (x, y, groesse, text) in enumerate(hand):
        stift.text((x, y), text, fill=70, font=_schrift(HAND if i % 2 == 0 else HAND2, groesse))
    zufall = random.Random(7)
    for _ in range(500):
        stift.point((zufall.randrange(BREITE), zufall.randrange(HOEHE)), fill=150)
    return seite.filter(ImageFilter.GaussianBlur(0.7))


def _pdf(*seiten: Image.Image) -> bytes:
    puffer = io.BytesIO()
    seiten[0].save(puffer, "PDF", resolution=200, save_all=True, append_images=seiten[1:], quality=70)
    return puffer.getvalue()


SUPERMARKT = ["   SUPERMARKT BEISPIEL", "   Musterstr. 1, Zwickau", "", "Apfelsaft 6 x 1,50|9,00 A", "Kuchen|14,40 A",
              "-" * 36, "SUMME EUR|23,40", "Geg. BAR|50,00", "Rueckgeld|26,60", "", "16.12.2026  17:42  Bon 4711"]
BAUMARKT = ["   BAUMARKT MUSTER", "", "Schrauben 4x40|7,10 A", "Holzleim|8,95 A", "-" * 36, "SUMME EUR|16,05",
            "EC-Karte|16,05", "", "12.12.2026  10:05"]
BLUMEN = ["   BLUMENLADEN TEST", "", "Adventsgesteck|35,00 A", "-" * 36, "SUMME EUR|35,00", "Geg. BAR|35,00", "",
          "28.11.2026", "Konto des Ladens:", GESCHAEFT]


def _langer_bon(nr: int, leer: int) -> list[str]:
    z = ["   DISCOUNTER MUSTER", "   Musterstr. 1", ""] + [f"Artikel {i}|1,00 A" for i in range(8)]
    z += ["SUMME EUR|8,00", "Kartenzahlung|8,00", "", "", "", "", "   Kartenzahlung", "   EUR 8,00", "", "", ""]
    z += [f"Datum 0{nr}.11.26", "*** Zahlung erfolgt ***", "", "MWST BRUTTO NETTO", "A 19% 1,28 8,00 6,72"]
    return z + [""] * 5 + ["Werbung Zeile"] * 3 + [""] * leer + ["TSE 1234"]


def nebeneinander(rand: bool = True, durchschein: bool = True) -> Image.Image:
    """Drei lange Bons nebeneinander, mit Lücken im Text, Scannerrand oben und durchscheinender Rückseite."""
    seite = _seite()
    for x, y, nr, leer in [(40, 120, 1, 0), (600, 100, 2, 3), (1160, 160, 3, 6)]:
        seite.paste(_bon(_langer_bon(nr, leer), 440), (x, y))
    if rand:
        ImageDraw.Draw(seite).rectangle((0, 0, BREITE, 14), fill=40)
    if durchschein:
        hinten = Image.new("L", seite.size, 255)
        stift = ImageDraw.Draw(hinten)
        for x, y in [(700, 400), (1250, 900), (480, 1500), (1000, 1700), (520, 700), (1080, 300)]:
            stift.rectangle((x, y, x + 180, y + 180), fill=200)
            stift.text((x + 10, y + 200), "Noch kein Fan?", fill=190, font=_schrift(DRUCK, 40))
        hinten = hinten.filter(ImageFilter.GaussianBlur(4)).point(lambda v: 255 - (255 - v) // 2)
        seite = ImageChops.darker(seite, hinten)
    return seite.filter(ImageFilter.GaussianBlur(0.5))


KURZ = ["LADEN {n}, Musterstr. 1, Zwickau", "", "Ware|7,10 A", "Mehr|8,95 A", "-" * 20, "SUMME EUR|16,05", "Karte|16,05",
        "", "12.12.2026"]
RASTER = {
    "4 im Quadrat": [(100, 150), (900, 180), (120, 1200), (880, 1150)],
    "4 nebeneinander": [(20, 300), (430, 330), (840, 280), (1250, 310)],
    "8 als 2x4": [(100, 80 + 560 * i) for i in range(4)] + [(900, 120 + 560 * i) for i in range(4)],
    "8 als 4x2": [(20 + 410 * i, 200) for i in range(4)] + [(20 + 410 * i, 1300) for i in range(4)],
    "8 versetzt": [(60 + 420 * (i % 4), 150 + 520 * (i // 4) + 60 * (i % 2)) for i in range(8)],
}


def raster(plaetze: list[tuple[int, int]]) -> Image.Image:
    """Viele kurze Kassenzettel auf einem Blatt, je 48 mm breit."""
    seite = _seite()
    for n, (x, y) in enumerate(plaetze):
        seite.paste(_bon([KURZ[0].format(n=n)] + KURZ[1:], 380), (x, y))
    return seite


def gestrichen(strich: bool = True, unterstrichen: bool = False) -> Image.Image:
    """Farbscan: ein Bon, eine Zeile mit blauem Kuli durchgestrichen oder unterstrichen, Mengen von Hand davor,
    rechts ein paar Staubkörner."""
    zeilen = ["   DISCOUNTER MUSTER", "   Musterstr. 1", "", "Suppe   1,59 x 2|3,18 A", "Wurst   4,79 x 3|14,37 A",
              "Preisvorteil|-1,00", "Ketchup 1,85 x 2|3,70 A", "Nudeln  0,69 x 10|6,90 A", "zu zahlen|27,15",
              "Karte|27,15"]
    seite = _seite(bons=[(300, 200, 0, zeilen)]).convert("RGB")
    stift = ImageDraw.Draw(seite)
    blau = (40, 70, 190)
    oben = 200 + 28  # erste Zeile des Bons
    if strich:
        y = oben + 34 * 6 + 12
        stift.line((315, y, 300 + 560 - 10, y + 3), fill=blau, width=3)
    if unterstrichen:
        y = oben + 34 * 4 + 27
        stift.line((315, y, 300 + 560 - 10, y), fill=blau, width=3)
    stift.text((262, oben + 34 * 3 - 4), "2x", fill=blau, font=_schrift(HAND, 26))
    for x, y in [(1300, 400), (1450, 900), (1380, 1500)]:
        stift.ellipse((x, y, x + 4, y + 4), fill=(120, 110, 90))
    return seite


def karo_handschrift() -> Image.Image:
    """Farbscan: Notiz in blauer Schreibschrift auf Karopapier. Die grauen Karolinien sehen aus wie Druck über und
    unter der Zeile; ein Durchstreichen ist das trotzdem nicht."""
    seite = Image.new("RGB", (BREITE, HOEHE), "white")
    stift = ImageDraw.Draw(seite)
    mm = HOEHE / 297
    for i in range(37):
        x = round(100 + i * 5 * mm)
        stift.line((x, 300, x, 1500), fill=(170, 170, 170), width=2)
    for i in range(31):
        y = round(300 + i * 5 * mm)
        stift.line((100, y, 900, y), fill=(170, 170, 170), width=2)
    blau = (40, 70, 200)
    for y, text in [(420, "Bastelmaterial"), (520, "für die Kindergruppe"), (680, "bitte an Erika Mustermann"),
                    (780, "erstatten")]:
        stift.text((150, y), text, fill=blau, font=_schrift(HAND, 64))
    return seite


def _lesbar(iban: str) -> str:
    return " ".join(iban[i:i + 4] for i in range(0, len(iban), 4))


@cache  # jedes erzeugte PDF trägt eine andere Uhrzeit
def faelle() -> dict[str, bytes]:
    """Dateiname -> PDF"""
    return {
        # ein Bon, Name von Hand
        "2656_261218004430_001.pdf": _pdf(_seite(
            [(140, 200, 1.5, SUPERMARKT)], [(850, 420, 64, "Erika Mustermann"), (850, 560, 52, "Jugendabend 15.12.")])),
        # zwei Bons, Name und IBAN von Hand
        "2656_261218004430_002.pdf": _pdf(_seite(
            [(120, 180, -1, SUPERMARKT), (900, 200, 2, BAUMARKT)],
            [(200, 1100, 62, "Ausgelegt: Max Beispiel"), (200, 1240, 50, _lesbar(MAX))])),
        # Kollekte, keine Zahlung
        "2657_261218004512_001.pdf": _pdf(_seite(
            [], [(450, 640, 54, "184,50 €"), (450, 760, 54, "13.12.2026"), (300, 1060, 60, "E. Mustermann"),
                 (950, 1060, 60, "M. Beispiel")],
            ["Gemeinde Beispiel", "Kollektenprotokoll", "", "Zweck: Brot für die Welt", "", "", "", "", "Betrag:", "",
             "", "Datum:", "", "", "", "", "Gezählt und bestätigt durch:"])),
        # Rechnung, die schon jemand bezahlt hat
        "2658_261218004601_001.pdf": _pdf(_seite(
            [], [(820, 1150, 64, "bar bezahlt"), (820, 1270, 64, "Erika Mustermann")],
            ["Schlüsseldienst Muster", "Beispielweg 5, 08056 Zwickau", "", "Rechnung Nr. S-778", "Datum 09.12.2026", "",
             "3 Nachschlüssel Gemeindehaus", "Rechnungsbetrag 27,90 EUR", "", f"IBAN {_lesbar(GESCHAEFT)}"])),
        # dieselbe Rechnung wie die Mail „Ihre Rechnung T-2026-77“
        "2659_261218004702_001.pdf": _pdf(_seite(
            [], [], ["Tontechnik Beispiel KG", "Rechnung Nr. T-2026-77", "Kundennummer: 310", "Rechnungsdatum 10.12.2026",
                     "Reparatur Mischpult", "Nettobetrag 1.000,00 EUR", "MwSt. 19 % 190,00 EUR",
                     "Zu zahlender Endbetrag 1.190,00 EUR", f"Bitte überweisen an IBAN {_lesbar(TECHNIK)}"])),
        # Blumenladen: gedruckte IBAN gehört dem Geschäft
        "2660_261218004803_001.pdf": _pdf(_seite([(140, 200, -2, BLUMEN)], [(230, 610, 60, "Erika M. / Advent")])),
    }


def ablegen(ordner: Path) -> None:
    for name, inhalt in faelle().items():
        with open(ordner / name, "xb") as f:
            f.write(inhalt)
