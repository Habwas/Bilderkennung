"""Zahlungsdaten aus Mail und Anhängen zusammentragen, mit Quelle je Feld."""

from __future__ import annotations

import io
import itertools
import re
import threading
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from difflib import SequenceMatcher

import pypdf
import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_raw
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps

from . import erechnung, girocode, pruefung
from . import rahmen as rahmen_
from .postfach import Anhang, Mail

# pdfium darf nie in zwei Fäden gleichzeitig laufen.
_PDFIUM = threading.Lock()

MAX_SEITEN = 30
MAX_KI_BILDER = 6
MAX_SCAN_BILDER = 30  # jedes Bild kostet ohne Grafikkarte etwa eine Minute, mehrere Rechner teilen sich das
MAX_JE_SEITE = 12  # bis zu 8 Kassenzettel und ein paar Notizen
ABSCHRIFT_PLATZ = "[[Abschrift Bild {}]]"  # im Text einer Mail: hier setzt die KI die Abschrift des Bildes ein


@dataclass
class Seite:
    quelle: str
    png: bytes


@dataclass
class Feld:
    wert: object = ""
    quelle: str = ""


@dataclass
class Auswertung:
    """Alles, was ohne KI aus der Mail zu holen ist."""

    text: str = ""
    belegtext: str = ""  # nur der Text der Anhänge
    seiten: list[Seite] = field(default_factory=list)
    ki_bilder: list[bytes] = field(default_factory=list)
    ki_seiten: list[int] = field(default_factory=list)  # bei Scans: Seite je Bild, zum Zusammenfügen geteilter Belege
    ki_hand: list[bool] = field(default_factory=list)  # bei Scans: Bild ist eine Notiz in farbigem Kuli
    # bei Scans: Text je Bild aus einer digitalen PDF, None = von der KI abschreiben lassen
    ki_texte: list[str | None] = field(default_factory=list)
    ocr: str = ""  # bei Mails: Texterkennung des Kopierers auf gescannten Seiten, nur für IBANs, Regeln und Warnungen
    ki_abschreiben: bool = False  # bei Mails: die Bilder sind Scans oder Fotos, erst abschreiben (ABSCHRIFT_PLATZ)
    girocodes: list[girocode.Zahlung] = field(default_factory=list)
    rechnung: dict | None = None
    mail_ibans: list[str] = field(default_factory=list)
    beleg_ibans: list[str] = field(default_factory=list)
    hinweise: list[str] = field(default_factory=list)
    warnungen: list[str] = field(default_factory=list)


def _png(bild: Image.Image, kante: int) -> bytes:
    kopie = bild.convert("RGB")
    kopie.thumbnail((kante, kante))
    puffer = io.BytesIO()
    kopie.save(puffer, "PNG")
    return puffer.getvalue()


def _gescannt(seite) -> bool:
    """Eine gescannte Seite ist ein Bild über (fast) das ganze Blatt. Eine digitale Rechnung hat höchstens ein Logo."""
    breite, hoehe = seite.get_size()
    for objekt in seite.get_objects(max_depth=3):
        if objekt.type == pdfium_raw.FPDF_PAGEOBJ_IMAGE:
            l, u, r, o = objekt.get_bounds()
            if (r - l) * (o - u) > 0.5 * breite * hoehe:
                return True
    return False


def _pdf_seiten(inhalt: bytes, digital: list[bool] | None = None) -> tuple[list[tuple[str, Image.Image]], int]:
    seiten = []
    with _PDFIUM:
        pdf = pdfium.PdfDocument(inhalt)
        try:
            anzahl = len(pdf)
            for i in range(min(anzahl, MAX_SEITEN)):
                seite = pdf[i]
                textseite = seite.get_textpage()
                text = textseite.get_text_bounded()
                bild = seite.render(scale=200 / 72).to_pil().copy()
                seiten.append((text, bild))
                if digital is not None:
                    digital.append(not _gescannt(seite))
                textseite.close()
                seite.close()
        finally:
            pdf.close()
    return seiten, anzahl


def seitenzahl(inhalt: bytes) -> int:
    with _PDFIUM:
        pdf = pdfium.PdfDocument(inhalt)
        try:
            return len(pdf)
        finally:
            pdf.close()


def seite_als_png(inhalt: bytes, i: int) -> bytes:
    with _PDFIUM:
        pdf = pdfium.PdfDocument(inhalt)
        try:
            bild = pdf[i].render(scale=160 / 72).to_pil().copy()
        finally:
            pdf.close()
    return _png(bild, 2000)


def _xml_in_pdf(inhalt: bytes) -> list[bytes]:
    try:
        leser = pypdf.PdfReader(io.BytesIO(inhalt))
        return [d for name, liste in leser.attachments.items() if name.lower().endswith(".xml") for d in liste]
    except Exception:
        return []


def _anhang(a: Anhang, aus: Auswertung, scan: bool = False, rahmen: rahmen_.Auswahl | None = None) -> list[str]:
    texte: list[str] = []
    if a.typ == "pdf":
        try:
            digital: list[bool] = []
            seiten, anzahl = _pdf_seiten(a.inhalt, digital)
        except Exception:
            aus.warnungen.append(f"Die PDF „{a.name}“ ließ sich nicht öffnen.")
            return texte
        if anzahl > MAX_SEITEN:
            aus.hinweise.append(f"Von „{a.name}“ wurden nur die ersten {MAX_SEITEN} Seiten durchsucht.")
        if scan:
            if rahmen and not rahmen.passt(a.inhalt):
                rahmen = None
                aus.hinweise.append("Die Datei hat sich seit dem Setzen der Rahmen geändert. Gelesen wurde ohne sie.")
            _scan_pdf(a.name, seiten, digital, aus, rahmen)
            texte += [t for t, _ in seiten]
        else:
            # Wie im Scan-Ordner: Der Texterkennung eines Kopierers fehlen oft ganze Zeilen, etwa der volle Betrag neben
            # dem mit Skonto. Gescannte Seiten schreibt deshalb die KI ab (Klaus, 23.12.2026: Mail und Scan gleich).
            gescannt = [len(t.strip()) < 40 or not (d and _textebene_brauchbar(t)) for d, (t, _) in zip(digital, seiten)]
            for i, (text, bild) in enumerate(seiten):
                if gescannt[i]:
                    texte.append(_mail_scan(a.name, bild, aus, text.strip(), danach=sum(gescannt[i + 1:])))
                else:
                    texte.append(text)
                    _bild(a.name, bild, aus, fuer_ki=False)
        for xml in _xml_in_pdf(a.inhalt):
            aus.rechnung = aus.rechnung or erechnung.lesen(xml)
    elif a.typ == "bild":
        try:
            with Image.open(io.BytesIO(a.inhalt)) as roh:
                bild = ImageOps.exif_transpose(roh).convert("RGB")
        except Exception:
            aus.warnungen.append(f"Das Bild „{a.name}“ ließ sich nicht öffnen.")
            return texte
        texte.append(_mail_scan(a.name, bild, aus))
    elif a.typ == "xml":
        aus.rechnung = aus.rechnung or erechnung.lesen(a.inhalt)
    else:
        aus.hinweise.append(f"„{a.name}“ ist weder PDF noch Bild und wurde nicht ausgelesen.")
    return texte


def _mail_scan(name: str, bild: Image.Image, aus: Auswertung, ocr: str = "", danach: int = 0) -> str:
    """Eine gescannte Seite oder ein Foto in einer Mail. Verkleinert kann das Textmodell es kaum lesen: wie ein
    Scan aus dem Belegordner in Ausschnitte zerlegt, die die KI erst abschreibt. Liefert für den Text der Mail die
    Platzhalter, an deren Stelle dann die Abschriften stehen. ocr: Text, der schon in der PDF steckt, falls kein Platz
    mehr ist. danach: so viele gescannte Seiten folgen noch, jede soll ein Bild bekommen."""
    if ocr:
        aus.ocr += ocr + "\n"
    _bild(name, bild, aus, fuer_ki=False)  # Seite zeigen, GiroCode suchen
    frei, vorher = MAX_KI_BILDER - len(aus.ki_bilder), len(aus.ki_bilder)
    if frei <= 0:
        aus.warnungen.append(f"Die KI bekommt höchstens {MAX_KI_BILDER} Bilder. „{name}“ bitte selbst prüfen.")
        return ocr
    for teil in ausschnitte(bild, max(1, frei - danach)) or [bild]:
        aus.ki_bilder.append(_png(teil, 2000))
        aus.ki_seiten.append(len(aus.seiten))
        aus.ki_hand.append(bool(teil.info.get("hand")))
        aus.ki_texte.append(None)
    aus.ki_abschreiben = True
    return "\n".join(ABSCHRIFT_PLATZ.format(i) for i in range(vorher, len(aus.ki_bilder)))


def _dokumente(text: list[str], digital: list[bool]) -> tuple[list[bool], list[int]]:
    """Je Seite: Steht ihr Text brauchbar in der PDF? Und mit welcher Seite beginnt das Dokument, zu dem sie gehört?"""
    mit_text = [d and _textebene_brauchbar(t) for d, t in zip(digital, text)]
    anfang = list(range(len(text)))
    for i in range(1, len(text)):
        if mit_text[i] and mit_text[i - 1]:
            bisher = "\n".join(text[anfang[i - 1]:i])
            if not _neuer_beleg(bisher, text[i]):
                anfang[i] = anfang[i - 1]
    return mit_text, anfang


def _gescannte_teile(bilder: dict[int, Image.Image], digital: list[bool], belegt: int) -> dict[int, list[Image.Image]]:
    return dict(zip(bilder, _scan_teile(list(bilder.values()), MAX_SCAN_BILDER - belegt, [digital[i] for i in bilder])))


def _striche(bild: Image.Image) -> Image.Image:
    return striche_markieren(schraeg_gestrichen_markieren(bild)[0])[0]


def _vorschlaege(bild: Image.Image, i: int, digital: bool, teile: list[Image.Image]) -> list[tuple[rahmen_.Rahmen, Image.Image]]:
    """Zu jedem Zettel der Seite der Rahmen, der vorgeschlagen wird, und der Ausschnitt, den die KI ohne Rahmen bekäme."""
    grau = ImageOps.autocontrast(bild.convert("L"))
    # Handschrift hat keine geraden Zeilen, ihr Winkel wäre geraten
    return [(rahmen_.aus_kasten(grau, i, t.info["kasten"], not digital and not t.info["hand"]), t)
            for t in teile if "kasten" in t.info]


def rahmen_vorschlagen(inhalt: bytes) -> list[tuple[bytes, float, list[rahmen_.Rahmen] | None]]:
    """Für die Seite vor dem Auslesen, je Seite der PDF: Bild, Höhe in Seitenbreiten und die Rahmen, mit denen das
    Programm lesen würde. None: digitale Seite, ihr Text steht in der PDF."""
    digital: list[bool] = []
    seiten, _ = _pdf_seiten(inhalt, digital)
    mit_text, anfang = _dokumente([t.replace("\r\n", "\n").strip() for t, _ in seiten], digital)
    bilder = {i: _striche(bild) for i, (_, bild) in enumerate(seiten) if not mit_text[i]}
    teile = _gescannte_teile(bilder, digital, sum(m and anfang[i] == i for i, m in enumerate(mit_text)))
    ergebnis = []
    for i, (_, bild) in enumerate(seiten):
        rahmen = None
        if i in bilder:
            rahmen = [r for r, _ in _vorschlaege(bilder[i], i, digital[i], teile[i])]
        ergebnis.append((_png(bild, 1800), bild.height / bild.width, rahmen))
    return ergebnis


def _scan_pdf(name: str, seiten: list[tuple[str, Image.Image]], digital: list[bool], aus: Auswertung,
              rahmen: rahmen_.Auswahl | None = None) -> None:
    """Eine PDF aus dem Scan-Ordner, Seite für Seite. Gescannte Seiten werden in ihre Zettel zerlegt und von der
    KI abgeschrieben, nach den Rahmen von Klaus, wenn er welche bestätigt hat. Aufeinanderfolgende digitale Seiten
    (etwa eine ausgedruckte Mail mit einer Bestellung über mehrere Seiten) bilden ein Dokument, bis eine Seite einen
    neuen Beleg beginnt. Ihr Text steht fehlerfrei in der PDF: die KI bekommt ihn je Dokument ganz, statt jede Seite
    einzeln abzuschreiben."""
    text = [t.replace("\r\n", "\n").strip() for t, _ in seiten]
    mit_text, anfang = _dokumente(text, digital)
    bilder = {i: _striche(bild) for i, (_, bild) in enumerate(seiten) if not mit_text[i]}
    teile = {}
    if not rahmen or any(r.winkel for r in rahmen.rahmen):
        teile = _gescannte_teile(bilder, digital, len(aus.ki_bilder) + sum(m and anfang[i] == i for i, m in enumerate(mit_text)))
    if rahmen:
        for i, b in bilder.items():
            gewaehlt = rahmen.auf_seite(i)
            # Lässt Klaus einen schrägen Vorschlag, wie er ist, bekommt die KI genau das Bild wie ohne Rahmen
            schraege = [(r, t) for r, t in _vorschlaege(b, i, digital[i], teile[i]) if r.winkel] \
                if any(r.winkel for r in gewaehlt) else []
            teile[i] = [next((t for v, t in schraege if v.gleich(r)), teil)
                        for r, teil in zip(gewaehlt, rahmen_.teile(b, gewaehlt, notiz_in_farbe))]
    for i, (_, bild) in enumerate(seiten):
        if not mit_text[i]:
            ohne = rahmen is not None and not teile[i]  # Klaus hat alle Rahmen der Seite gelöscht: nur zeigen
            _bild(name, bild, aus, fuer_ki=not ohne, scan=not ohne, teile=teile[i])
        elif anfang[i] == i:  # erste Seite eines Dokuments: ein Bild für die KI, dazu der Text aller seiner Seiten
            _bild(name, bild, aus, fuer_ki=True, scan=True, teile=ausschnitte(bild, 1))
            aus.ki_texte[-1] = "\n".join(text[j] for j in range(len(seiten)) if anfang[j] == i)
            aus.ki_hand[-1] = False  # gedruckter Text, auch wenn er farbig ist
        else:  # Folgeseite: steht schon im Text des Dokuments
            _bild(name, bild, aus, fuer_ki=False)


_BELEGNUMMER = re.compile(r"(?i)\b(?:rechnungs?|bestell|auftrags?|beleg|bon)[ -]?(?:nr\.?|nummer|no\.?)?\s*[:#]?\s*"
                          r"([A-Z]{0,4}\d[\dA-Z/-]{3,})")
_ENDBETRAG = re.compile(r"(?im)^.*\b(?:gesamtbetrag|rechnungsbetrag|endbetrag|zu zahlen|gesamtsumme)\b\D{0,20}"
                        r"(\d{1,3}(?:\.\d{3})*,\d{2})")


def _neuer_beleg(bisher: str, seite: str) -> bool:
    """Beginnt diese digitale Seite einen anderen Beleg als die Seiten davor? Ja bei einer anderen Rechnungs- oder
    Bestellnummer, oder wenn beide einen Endbetrag haben und es verschiedene sind. Sonst geht der Beleg weiter."""
    vorher, jetzt = set(_BELEGNUMMER.findall(bisher)), set(_BELEGNUMMER.findall(seite))
    if vorher and jetzt and not vorher & jetzt:
        return True
    summen_vorher, summen_jetzt = set(_ENDBETRAG.findall(bisher)), set(_ENDBETRAG.findall(seite))
    return bool(summen_vorher and summen_jetzt and not summen_vorher & summen_jetzt)


def _textebene_brauchbar(text: str) -> bool:
    """Genug lesbarer Text. Manche PDFs haben Schriften ohne Zuordnung zu Buchstaben: dann lieber abschreiben."""
    zeichen = [c for c in text if not c.isspace()]
    # Steuer-, Ersatz- und Privatzeichen statt Buchstaben
    kaputt = sum(ord(c) < 32 or c == "\ufffd" or "\ue000" <= c <= "\uf8ff" for c in zeichen)
    buchstaben = sum(c.isalpha() for c in zeichen)
    return len(zeichen) >= 20 and kaputt <= 0.02 * len(zeichen) and buchstaben >= 0.4 * len(zeichen)


def _scan_teile(bilder: list[Image.Image], frei: int, digital: list[bool] | None = None) -> list[list[Image.Image]]:
    """Ausschnitte je Seite. Reicht der Platz nicht, gibt die Seite mit den meisten Ausschnitten einen ab,
    bis alles passt. So bekommt jede Seite ihren Anteil, nicht nur die ersten.

    Eine digitale Seite (kein Scanbild) ist eine Rechnung als Ganzes, nie ein Blatt mit aufgeklebten Zetteln:
    sie wird nicht zerlegt, sonst stehen Summen ohne ihre Rechnung da."""
    digital = digital or []
    teile = [ausschnitte(b, 1 if i < len(digital) and digital[i] else MAX_JE_SEITE) for i, b in enumerate(bilder)]
    while sum(map(len, teile)) > max(frei, 0):
        i = max(range(len(teile)), key=lambda j: len(teile[j]))
        if len(teile[i]) <= 1:  # mehr Seiten als Platz: die letzten liest die KI nicht
            j = max(j for j in range(len(teile)) if teile[j])
            teile[j] = []
            continue
        weniger = ausschnitte(bilder[i], len(teile[i]) - 1)
        teile[i] = weniger if len(weniger) < len(teile[i]) else teile[i][:len(teile[i]) - 1]
    return teile


def _bild(name: str, bild: Image.Image, aus: Auswertung, fuer_ki: bool, scan: bool = False,
          teile: list[Image.Image] | None = None) -> None:
    for z in girocode.suchen(bild):
        if z not in aus.girocodes:
            aus.girocodes.append(z)
    aus.seiten.append(Seite(name, _png(bild, 1400)))
    if scan:
        if teile:
            aus.ki_bilder += [_png(b, 2000) for b in teile]
            aus.ki_seiten += [len(aus.seiten)] * len(teile)
            aus.ki_hand += [bool(b.info.get("hand")) for b in teile]
            aus.ki_texte += [None] * len(teile)
        else:
            aus.warnungen.append(f"Die KI hat nicht alle Seiten gelesen. Bitte Seite {len(aus.seiten)} selbst prüfen.")
    elif fuer_ki:
        if len(aus.ki_bilder) < MAX_KI_BILDER:
            aus.ki_bilder.append(_png(bild, 1600))
        else:
            aus.warnungen.append(f"Die KI bekommt höchstens {MAX_KI_BILDER} Bilder. „{name}“ bitte selbst prüfen.")


def _bereiche(belegt: list[bool], luecke: int) -> list[tuple[int, int]]:
    """Abschnitte mit Inhalt, getrennt durch mindestens `luecke` leere Stellen."""
    teile, start, ende = [], None, 0
    for i, voll in enumerate(belegt):
        if not voll:
            continue
        if start is not None and i - ende > luecke:
            teile.append((start, ende + 1))
            start = None
        if start is None:
            start = i
        ende = i
    return teile + ([(start, ende + 1)] if start is not None else [])


def _schmale_anhaengen(teile: list[tuple[int, int]], breite: float) -> list[tuple[int, int]]:
    """Spalten, die schmaler als ein Kassenzettel sind (etwa seine Beträge), gehören zum Nachbarn mit der kleineren Lücke."""
    teile = list(teile)
    while len(teile) > 1:
        i = next((i for i, (a, b) in enumerate(teile) if b - a < breite), None)
        if i is None:
            break
        links = teile[i][0] - teile[i - 1][1] if i > 0 else None
        rechts = teile[i + 1][0] - teile[i][1] if i + 1 < len(teile) else None
        # Bei gleicher Lücke nach rechts: auf Kassenzetteln stehen die Beträge rechts vom Text.
        j = i - 1 if rechts is None or (links is not None and links < rechts) else i + 1
        a, b = min(i, j), max(i, j)
        teile[a:b + 1] = [(teile[a][0], teile[b][1])]
    return teile


def gedreht(png: bytes, winkel: int) -> bytes:
    """Das Bild gegen den Uhrzeigersinn gedreht, für ein quer eingelegtes Blatt."""
    with Image.open(io.BytesIO(png)) as bild:
        puffer = io.BytesIO()
        bild.rotate(winkel, expand=True).save(puffer, "PNG")
    return puffer.getvalue()


def zum_abschreiben(png: bytes, hoechstens: int = 3) -> list[bytes]:
    """Ein langer Kassenzettel in Stücke, die etwa so hoch wie breit sind, geschnitten an leeren Zeilen.

    Das Modell verkleinert jedes Bild auf ein festes Maß. Ein langer Zettel wird dabei so klein, dass
    Mengen von Hand am Rand und kurze Zeilen („zu zahlen“) verloren gehen. Findet sich bei einem Schnitt
    keine leere Zeile, bleibt der Zettel ganz: eine durchgeschnittene Zeile wäre schlimmer.
    """
    try:
        with Image.open(io.BytesIO(png)) as roh:
            bild = roh.convert("L")
    except Exception:  # kein Bild, das wir kennen: so weitergeben, das Modell sagt dann selbst Bescheid
        return [png]
    w, h = bild.size
    stuecke = min(hoechstens, -(-h // round(1.3 * w)))
    if stuecke <= 1:
        return [png]
    tinte = ImageChops.subtract(bild.filter(ImageFilter.GaussianBlur(8)), bild).point(lambda x: 255 if x > 30 else 0)
    profil = list(tinte.resize((1, h), Image.BOX).get_flattened_data())
    grenzen = [0]
    for i in range(1, stuecke):
        ziel = h * i // stuecke
        # mitten in einer Lücke von mindestens 5 ganz leeren Pixelreihen
        leer = [y for y in range(max(grenzen[-1] + 3, ziel - h // 6), min(h - 3, ziel + h // 6))
                if not any(profil[y - 2:y + 3])]
        if not leer:
            return [png]
        grenzen.append(min(leer, key=lambda y: abs(y - ziel)))
    grenzen.append(h)
    teile = []
    for o, u in zip(grenzen, grenzen[1:]):
        puffer = io.BytesIO()
        bild.crop((0, o, w, u)).save(puffer, "PNG", optimize=True)
        teile.append(puffer.getvalue())
    return teile


def _laeufe(reihe: list[int], luecke: int = 1) -> list[tuple[int, int]]:
    """Waagerechte Strecken gesetzter Felder, kleine Lücken überbrückt."""
    return _bereiche([bool(v) for v in reihe], luecke)


def striche_markieren(bild: Image.Image) -> tuple[Image.Image, int]:
    """Findet Zeilen, die mit farbigem Stift durchgestrichen sind, nimmt den Strich weg und schreibt
    GESTRICHEN: davor. Die Modelle übersehen einen dünnen Strich, lesen aber dieses Wort sicher mit.

    Nur farbige Tinte (Kugelschreiber blau, rot, grün): ein schwarzer Strich ist von Druck kaum zu trennen.
    Ein Strich gilt nur, wenn er mindestens 25 mm lang ist und über und unter ihm Schrift steht,
    eine Unterstreichung also nicht.
    """
    rgb = bild.convert("RGB")
    mm = max(rgb.size) / 297
    k = max(2, round(mm))
    r, g, b = rgb.split()
    hell = ImageChops.lighter(ImageChops.lighter(r, g), b)
    dunkel = ImageChops.darker(ImageChops.darker(r, g), b)
    farbig = ImageChops.multiply(ImageChops.subtract(hell, dunkel).point(lambda x: 255 if x > 35 else 0),
                                 dunkel.point(lambda x: 255 if x < 150 else 0))  # Tinte, kein buntes Papier
    # Schrift ist dunkler als ihre Umgebung, wie in ausschnitte()
    schrift = ImageChops.subtract(
        ImageChops.subtract(hell.filter(ImageFilter.GaussianBlur(3 * mm)), hell).point(lambda x: 255 if x > 30 else 0),
        farbig)
    w, h = max(1, rgb.width // k), max(1, rgb.height // k)
    f = farbig.resize((w, h), Image.BOX).point(lambda x: 1 if x > 15 else 0).load()
    lang = 25 * mm / k

    def durch_schrift(a: int, e: int, y: int) -> bool:
        """Schrift dicht über und unter dem Strich, ohne Lücke: er geht mitten durch die Zeile.
        Eine Unterstreichung liegt in der Lücke zwischen zwei Zeilen."""
        kasten = (a * k, max(0, y * k - round(2 * mm)), e * k, min(rgb.height, (y + 2) * k + round(2 * mm)))
        reihen = (1, kasten[3] - kasten[1])  # Mittelwert je Pixelreihe
        fr = list(farbig.crop(kasten).resize(reihen, Image.BOX).get_flattened_data())
        sr = list(schrift.crop(kasten).resize(reihen, Image.BOX).get_flattened_data())
        linie = [i for i, v in enumerate(fr) if v >= 0.3 * max(fr)]
        d = max(1, round(0.4 * mm))
        nachbarn = [i for i in range(linie[0] - d, linie[-1] + d + 1) if 0 <= i < len(sr) and i not in linie]
        return bool(nachbarn) and all(sr[i] > 5 for i in nachbarn)

    def nur_linie(a: int, e: int, y: int) -> bool:
        """Ein Strich ist eine dünne Linie: 1–4 mm darüber und darunter keine farbige Tinte. Eine Zeile von Hand
        in Farbe (etwa auf Karopapier, dessen Linien wie Schrift aussehen) hat dort ihre Ober- und Unterlängen."""
        oben, unten = y * k, (y + 2) * k
        kasten = (a * k, max(0, oben - round(4 * mm)), e * k, min(rgb.height, unten + round(4 * mm)))
        fr = list(farbig.crop(kasten).resize((1, kasten[3] - kasten[1]), Image.BOX).get_flattened_data())
        spitze = max(fr)
        rand = [v for i, v in enumerate(fr) if abs(i - (oben - kasten[1])) >= mm and i < oben - kasten[1]
                or abs(i - (unten - kasten[1])) >= mm and i > unten - kasten[1]]
        return bool(spitze) and (not rand or max(rand) < 0.25 * spitze)

    striche: list[tuple[int, int, int]] = []  # links, rechts, Feldreihe
    for y in range(1, h - 2):
        # Wo der Strich über schwarze Schrift läuft, ist er nicht farbig: Lücken bis 6 mm überbrücken.
        for a, e in _laeufe([f[x, y] or f[x, y + 1] for x in range(w)], round(6 * mm / k)):
            if e - a < lang or not durch_schrift(a, e, y) or not nur_linie(a, e, y):
                continue
            if striche and striche[-1][2] >= y - 2 and min(e, striche[-1][1]) > max(a, striche[-1][0]):
                continue  # derselbe Strich, eine Reihe tiefer
            striche.append((a, e, y))
    if not striche:
        return bild, 0
    schrift_gross = ImageFont.load_default(size=max(10, round(3 * mm)))
    wort = "GESTRICHEN:"
    breite = round(schrift_gross.getlength(wort))
    platz = max(0, breite + round(2 * mm) - min(a * k for a, _, _ in striche))
    neu = Image.new("RGB", (rgb.width + platz, rgb.height), "white")
    neu.paste(rgb, (platz, 0))
    farbig_neu = Image.new("L", neu.size, 0)
    farbig_neu.paste(farbig, (platz, 0))
    zeichnen = ImageDraw.Draw(neu)
    for a, e, y in striche:
        oben, unten = round(y * k - 1.5 * mm), round((y + 2) * k + 1.5 * mm)
        kasten = (platz + a * k, max(0, oben), platz + e * k, min(neu.height, unten))
        weiss = Image.new("RGB", (kasten[2] - kasten[0], kasten[3] - kasten[1]), "white")
        neu.paste(weiss, kasten[:2], farbig_neu.crop(kasten))  # nur die farbige Tinte, die Schrift bleibt
        mitte = (y + 1) * k
        zeichnen.text((platz + a * k - round(mm), mitte), wort, fill="black", font=schrift_gross, anchor="rm")
    return neu, len(striche)


SCHRAEG_WINKEL = (3.0, 30.0)  # Grad gegen die Waagerechte; flacher ist Schrift oder ein schief eingelegtes Blatt
SCHRAEG_MIN_MM = 50  # kürzere schräge Striche sind Handschrift
SCHRAEG_FREI = 0.75  # Anteil der Strecke ohne Tinte knapp darüber und darunter: Strich, keine Druckzeile
SCHRAEG_DICHT = 0.85  # Anteil der Strecke mit Tinte: ein Strich geht fast ohne Lücke durch
SCHRAEG_PARALLEL = 0.85  # so voll darf eine parallele Reihe (ab 3 mm Abstand) höchstens sein, sonst ist es Schrift


def _schraege_linien(bild: Image.Image, bereich: tuple[float, float] = SCHRAEG_WINKEL) -> list[tuple[float, float, float, float]]:
    """Lange, gerade, schräge Striche (auch schwarze), etwa ein großes X über mehrere Posten einer Rechnung.
    Je Strich (x links, y links, x rechts, y rechts) in Bildpunkten.

    Gesucht wird wie mit einer Hough-Transformation auf einem 1-mm-Raster, geprüft in voller Auflösung: Die Linie
    muss mindestens SCHRAEG_MIN_MM lang sein (Lücken bis 6 mm, wo der Kuli aussetzt) und meist frei stehen, also
    1,5 mm darüber und darunter keine Tinte haben. Gedruckte Zeilen und Handschrift tun das nicht."""
    import math

    grau = bild.convert("L")
    mm = max(grau.size) / 297
    umgebung = grau.filter(ImageFilter.GaussianBlur(max(3, round(2 * mm))))
    tinte = ImageChops.subtract(umgebung, grau).point(lambda x: 255 if x > 25 else 0)
    W, H = tinte.size
    w, h = max(1, round(W / mm)), max(1, round(H / mm))
    raster = tinte.resize((w, h), Image.BOX).point(lambda x: 1 if x > 20 else 0).load()
    punkte = [(x, y) for y in range(h) for x in range(w) if raster[x, y]]
    winkel = [s * (bereich[0] + i * 0.25) for i in range(int((bereich[1] - bereich[0]) / 0.25) + 1) for s in (1, -1)]
    steigung = [math.tan(math.radians(a)) for a in winkel]
    zaehler: dict[tuple[int, int], int] = {}
    for x, y in punkte:
        for i, t in enumerate(steigung):
            k = (i, round(y - x * t))
            zaehler[k] = zaehler.get(k, 0) + 1
    kandidaten = sorted(((n, k) for k, n in zaehler.items() if n >= 0.4 * SCHRAEG_MIN_MM), reverse=True)[:300]
    px, duenn, schritt = tinte.load(), round(1.5 * mm), max(1, round(mm / 2))

    def tinte_bei(x: int, y: int) -> bool:
        return any(0 <= y + d < H and px[x, y + d] for d in (-1, 0, 1))

    def frei(x: int, y: int) -> bool:
        return all(not 0 <= y + s < H or not px[x, y + s] for s in (-duenn, duenn))

    gefunden: list[dict] = []
    for _, (i, c) in kandidaten:
        t = steigung[i]
        if bereich[0] and abs(winkel[i]) <= bereich[0]:
            continue  # am Rand des Suchbereichs
        # Läuft unter demselben Winkel eine fast ebenso volle Reihe parallel, ist das Schrift eines schief eingelegten
        # Blatts und kein Strich. Ein Strich über Schrift ragt deutlich über alle Parallelen heraus.
        if any(zaehler.get((i, c + d), 0) >= SCHRAEG_PARALLEL * zaehler[(i, c)] for d in range(3 - h, h - 2) if abs(d) >= 3):
            continue
        laeufe, an, letzt, treffer, ohne = [], None, 0, 0, 0
        for x in range(0, W, schritt):
            y = round((x / mm * t + c) * mm)
            if tinte_bei(x, y):
                if an is None:
                    an, treffer, ohne = x, 0, 0
                letzt, treffer, ohne = x, treffer + 1, ohne + frei(x, y)
            elif an is not None and x - letzt > 6 * mm:
                laeufe.append((an, letzt, treffer, ohne))
                an = None
        if an is not None:
            laeufe.append((an, letzt, treffer, ohne))
        for a, e, tr, oh in laeufe:
            # Ein Kulistrich geht fast ohne Lücke durch; eine Gerade durch einen Absatz trifft nur hier und da Schrift
            if e - a < SCHRAEG_MIN_MM * mm or oh < SCHRAEG_FREI * tr or tr < SCHRAEG_DICHT * ((e - a) / schritt + 1):
                continue
            ya, ye = a / mm * t + c, e / mm * t + c
            for g in gefunden:  # derselbe Strich unter einem Nachbarwinkel: zusammenfassen
                if abs(math.degrees(math.atan(t) - math.atan(g["t"]))) < 2 \
                        and abs(ya - (a / mm * g["t"] + g["c"])) < 2 and abs(ye - (e / mm * g["t"] + g["c"])) < 2:
                    g["a"], g["e"] = min(g["a"], a), max(g["e"], e)
                    break
            else:
                gefunden.append({"t": t, "c": c, "a": a, "e": e})
    return [(g["a"], (g["a"] / mm * g["t"] + g["c"]) * mm, g["e"], (g["e"] / mm * g["t"] + g["c"]) * mm)
            for g in gefunden]


def schraeg_gestrichen_markieren(bild: Image.Image) -> tuple[Image.Image, int]:
    """Zeilen, über die ein langer schräger Strich geht (oft ein X über mehrere Posten), bekommen GESTRICHEN:
    davor, wie bei striche_markieren. Gestrichen ist jede Textzeile, deren Mitte zwischen den Enden eines Strichs
    liegt. Der Strich selbst bleibt: er geht durch schwarze Schrift, die sonst mit wegginge."""
    linien = _schraege_linien(bild)
    if not linien:
        return bild, 0
    rgb = bild.convert("RGB")
    grau = rgb.convert("L")
    mm = max(grau.size) / 297
    umgebung = grau.filter(ImageFilter.GaussianBlur(max(3, round(2 * mm))))
    px = ImageChops.subtract(umgebung, grau).point(lambda x: 255 if x > DUNKLER_ALS_UMGEBUNG else 0).load()
    W, H = grau.size
    x0, x1 = max(0, int(min(l[0] for l in linien))), min(W, int(max(l[2] for l in linien)) + 1)
    y0 = max(0, int(min(min(l[1], l[3]) for l in linien) - 6 * mm))
    y1 = min(H, int(max(max(l[1], l[3]) for l in linien) + 6 * mm))
    nah = 0.8 * mm  # der Strich selbst; mehr nähme Schrift mit, an der er entlangläuft

    def auf_linie(x: int, y: int) -> bool:
        return any(l[0] <= x <= l[2] and abs(y - (l[1] + (l[3] - l[1]) * (x - l[0]) / max(1, l[2] - l[0]))) <= nah
                   for l in linien)

    # Textzeilen im Bereich der Striche: Reihen mit Tinte, die nicht zum Strich gehört
    schritt = max(1, round(mm / 4))
    reihen = [sum(1 for x in range(x0, x1, schritt) if px[x, y] and not auf_linie(x, y)) for y in range(y0, y1)]
    schwelle = max(2, 0.01 * (x1 - x0) / schritt)
    baender = [(a, e) for a, e in _bereiche([v > schwelle for v in reihen], max(1, round(0.5 * mm))) if e - a >= 1.2 * mm]
    if not baender:
        return bild, 0
    # Ein waagerechter Strich zwischen zwei Zeilen klebt sie zu einem hohen Band zusammen: teilen, an den dünnsten
    # Stellen
    hoch = sorted(e - a for a, e in baender)[len(baender) // 2]
    zeilen = []
    for a, e in baender:
        teile = max(1, round((e - a) / (1.3 * hoch)))
        schnitte = sorted(sorted(range(a + hoch // 2, e - hoch // 2), key=lambda y: reihen[y])[:1] if teile == 2 else
                          [a + (e - a) * k // teile for k in range(1, teile)])
        grenzen = [a, *schnitte, e]
        zeilen += [(y0 + s, y0 + t) for s, t in zip(grenzen, grenzen[1:])]
    gestrichen = []
    for a, e in zeilen:
        mitte, rand = (a + e) / 2, 0.25 * (e - a)
        if not any(min(l[1], l[3]) - rand <= mitte <= max(l[1], l[3]) + rand for l in linien):
            continue
        # Tinte je Spalte, ohne den schrägen Strich und ohne lange waagerechte Läufe (Striche, keine Schrift)
        xs = range(0, W, schritt)
        spalten = [False] * len(xs)
        for y in range(a, e):
            for s, t in _bereiche([bool(px[x, y]) and not auf_linie(x, y) for x in xs], 0):
                if (t - s) * schritt < 6 * mm:
                    for i in range(s, t):
                        spalten[i] = True
        woerter = [(s * schritt, t * schritt) for s, t in _bereiche(spalten, max(1, round(2.5 * mm / schritt)))]
        gestrichen.append((a, e, woerter))  # Lücke ab 2,5 mm trennt Spalten
    if not gestrichen:
        return bild, 0
    # Das Wort steht in allen gestrichenen Zeilen an derselben Stelle, der ersten Spalte (meist die Artikelnummer,
    # für den Betrag unwichtig; sie weicht dem Wort). Links neben der Zeile übergeht es die Texterkennung. Die Spalte
    # ist die, mit der die meisten Zeilen beginnen; breit ist sie bis zum nächsten Wort.
    erste = sorted(w[0] for _, _, w in gestrichen if w)
    if not erste:
        return bild, 0
    links = erste[len(erste) // 2][0]
    rechts = max([r for l, r in erste if abs(l - links) < 2 * mm and r - l < 25 * mm] or [links + 5 * mm])
    weiter = [l for _, _, w in gestrichen for l, _ in w if l > rechts + mm]
    ende = min(weiter) - mm if weiter else rechts + 20 * mm
    neu = rgb.copy()
    zeichnen = ImageDraw.Draw(neu)
    wort = "GESTRICHEN:"
    groesse = max(10, round(2.6 * mm))
    schrift = ImageFont.load_default(size=groesse)
    if schrift.getlength(wort) > ende - links:
        schrift = ImageFont.load_default(size=max(8, round(groesse * (ende - links) / schrift.getlength(wort))))
    for a, e, _ in gestrichen:
        zeichnen.rectangle((links, a, rechts, e), fill="white")
        zeichnen.text((links, (a + e) / 2), wort, fill="black", font=schrift, anchor="lm")
    return neu, len(gestrichen)


LUECKE_IN_ZEILE = 0.4  # Lücke zwischen Bruchstücken einer Zeile, Anteil der Zeilenhöhe
MIN_ZEILE = 0.3  # kleinere Bänder sind Schmutz
DUNKLER_ALS_UMGEBUNG = 40  # Grauwerte


def betragsspalte(bild: Image.Image) -> list[dict]:
    """Die Zeilen in der Betragsspalte eines Kassenzettels, von oben nach unten: je Zeile Höhe und ob ein Strich
    durch den Betrag geht oder durch den Einzelpreis davor („2 x 2,39“). Kurze Striche mit Kuli, auch dunkle, die
    striche_markieren nicht findet (es sucht nur farbige über die ganze Zeile).

    Gedruckte Ziffern haben keine langen waagerechten Läufe; ein Strich geht über einen großen Teil des Betrags.
    Ohne KI, nur das Bild. Wer die Zeilen den Posten zuordnet, prüft, ob die Anzahl aufgeht."""
    rgb = bild.convert("RGB")
    w, h = rgb.size
    r, g, b = rgb.split()
    grau = rgb.convert("L")
    # dunkler als die Umgebung, nicht unter einer festen Schwelle: Thermodruck ist oft verblasst und grau
    umgebung = grau.filter(ImageFilter.GaussianBlur(max(3, w // 60)))
    dunkel = ImageChops.subtract(umgebung, grau).point(lambda x: 255 if x > DUNKLER_ALS_UMGEBUNG else 0)
    farbig = ImageChops.multiply(ImageChops.subtract(b, r).point(lambda x: 255 if x > 25 else 0),
                                 grau.point(lambda x: 255 if x < 170 else 0))
    tinte = ImageChops.lighter(dunkel, farbig)
    papier = list(grau.point(lambda x: 255 if x > 170 else 0).resize((w, 1), Image.BOX).get_flattened_data())
    xs = [x for x, v in enumerate(papier) if v > 127]
    if len(xs) < 20:
        return []
    x0, x1 = xs[0], xs[-1]
    xa, xb, xm = int(x0 + 0.62 * (x1 - x0)), int(x0 + 0.92 * (x1 - x0)), int(x0 + 0.35 * (x1 - x0))
    reihen = list(tinte.crop((xa, 0, xb, h)).resize((1, h), Image.BOX).get_flattened_data())
    schwelle = 2 * 255 / max(1, xb - xa)  # mehr als zwei Punkte Tinte in der Reihe
    baender, an = [], None
    for y, v in enumerate(reihen + [0]):
        if v > schwelle and an is None:
            an = y
        elif v <= schwelle and an is not None:
            baender.append([an, y])
            an = None
    # Eine Zeile zerfällt bei kleiner Auflösung manchmal in mehrere Bänder (dünne Ziffern, Knick im Papier):
    # Lücken schließen, die viel kleiner sind als eine Zeile hoch ist
    hoehen = sorted(e - a for a, e in baender if e - a >= 3) or [10]
    zeile_hoch = hoehen[len(hoehen) * 3 // 4]  # die meisten Bänder sind ganze Zeilen, Bruchstücke sind kleiner
    zusammen: list[list[int]] = []
    for a, e in baender:
        if zusammen and a - zusammen[-1][1] <= max(2, round(LUECKE_IN_ZEILE * zeile_hoch)) \
                and e - zusammen[-1][0] <= 1.3 * zeile_hoch:
            zusammen[-1][1] = e
        else:
            zusammen.append([a, e])
    baender = [(a, e) for a, e in zusammen if e - a >= max(3, round(MIN_ZEILE * zeile_hoch))]

    def strich(kasten: tuple[int, int, int, int], ganz: bool = False) -> tuple[int, int, int]:
        """(längster waagerechter Lauf, Breite der Tinte, Höhe). Beim Betrag nur in der Mitte der Zeile (ein Strich
        hindurch), beim Einzelpreis über die ganze Höhe: dort wird auch unterstrichen („2,39“ mit Linie darunter
        und „1x“ davor heißt: nur eins)."""
        stueck = tinte.crop(kasten)
        sw, sh = stueck.size
        daten = list(stueck.get_flattened_data())
        spalten = [x for x in range(sw) if any(daten[y * sw + x] for y in range(sh))]
        if not spalten:
            return 0, 0, sh
        lauf = 0
        for y in range(0, sh) if ganz else range(sh // 4, sh * 3 // 4 + 1):
            aktuell = 0
            for x in range(sw):
                aktuell = aktuell + 1 if daten[min(y, sh - 1) * sw + x] else 0
                lauf = max(lauf, aktuell)
        return lauf, spalten[-1] - spalten[0] + 1, sh

    def gestrichen(messung: tuple[int, int, int], anteil: float) -> bool:
        lauf, breite, sh = messung
        return breite > 0 and lauf >= max(anteil * breite, 1.5 * sh)

    zeilen = []
    for a, e in baender:
        bunt = sum(farbig.crop((xa, a, xb, e)).get_flattened_data()) / 255 / max(1, (xb - xa) * (e - a))
        rand = max(2, (e - a) // 3)
        betrag, preis = strich((xa, a, xb, e)), strich((xm, a, xa, min(h, e + rand)), ganz=True)
        # ganz links: bei „2 x 2,39“ ist der Druck eingerückt, Tinte dort ist eine Menge von Hand („1x“)
        links = sum(tinte.crop((x0, a, x0 + int(0.2 * (x1 - x0)), e)).get_flattened_data()) / 255
        zeilen.append({"oben": a, "hoehe": e - a, "betrag": gestrichen(betrag, 0.35) or bunt >= 0.02,
                       "strich": gestrichen(betrag, 0.35),  # nur ein richtiger Strich, keine farbige Notiz daneben
                       "preis": gestrichen((preis[0], preis[1], e - a), 0.3), "links": links >= 0.6 * (e - a)})
    return zeilen


def ausschnitte(bild: Image.Image, hoechstens: int = MAX_JE_SEITE) -> list[Image.Image]:
    """Zerlegt ein Blatt in seine Kassenzettel und Notizen.

    Das Modell verkleinert jedes Bild. Auf einem ganzen A4-Blatt wird ein Kassenzettel
    dabei unlesbar, einzeln bleibt er scharf.
    """
    grau = ImageOps.autocontrast(bild.convert("L"))
    mm = max(grau.size) / 297  # Pixel je Millimeter, das Blatt ist A4
    k = max(2, round(mm))  # ein Feld ist etwa 1 mm groß
    ruhig = grau.filter(ImageFilter.MedianFilter(5))  # ohne Staub
    # Schrift ist dunkler als ihre Umgebung, auch auf blassem Thermopapier. Was von der Rückseite
    # durchscheint, ist verschwommen und hebt sich kaum ab.
    umgebung = ruhig.filter(ImageFilter.GaussianBlur(3 * mm))
    tinte = ImageChops.subtract(umgebung, ruhig).point(lambda x: 255 if x > 30 else 0)
    klein = tinte.resize((max(1, grau.width // k), max(1, grau.height // k)), Image.BOX).point(lambda x: 1 if x > 12 else 0)
    w, h = klein.size
    punkt = klein.load()
    # Ränder des Scanners: durchgehende Streifen über fast die ganze Breite oder Höhe
    for y in range(h):
        if sum(punkt[x, y] for x in range(w)) > 0.8 * w:
            for x in range(w):
                punkt[x, y] = 0
    for x in range(w):
        if sum(punkt[x, y] for y in range(h)) > 0.8 * h:
            for y in range(h):
                punkt[x, y] = 0
    # Ein dunkler Streifen am oberen oder unteren Rand, kürzer als das Blatt (Kante des Deckels): er verbindet
    # sonst die Zettel darunter zu einem einzigen.
    for y in [*range(min(h, round(8 * mm / k))), *range(max(0, h - round(8 * mm / k)), h)]:
        if max((b - a for a, b in _laeufe([punkt[x, y] for x in range(w)])), default=0) > 0.3 * w:
            for x in range(w):
                punkt[x, y] = 0
    # Ebenso links und rechts: der Streifen hängt sonst am Zettel daneben und macht ihn breiter, als er ist.
    for x in [*range(min(w, round(5 * mm / k))), *range(max(0, w - round(5 * mm / k)), w)]:
        if max((b - a for a, b in _laeufe([punkt[x, y] for y in range(h)])), default=0) > 0.3 * h:
            for y in range(h):
                punkt[x, y] = 0

    def hoehe(l: int, o: int, r: int, u: int) -> int:
        reihen = [y for y in range(o, u) if any(punkt[x, y] for x in range(l, r))]
        return reihen[-1] - reihen[0] + 1 if reihen else 0

    def tinte(l: int, o: int, r: int, u: int) -> int:
        return sum(punkt[x, y] for x in range(l, r) for y in range(o, u))

    staub = 10 * mm * mm / (k * k)  # Felder; eine Ziffer von Hand hat mehr

    def schneiden(l: int, o: int, r: int, u: int, spalte: int, zeile: int) -> list[tuple[int, int, int, int]]:
        """Erst nebeneinander liegende Zettel trennen, dann übereinander liegende, und so weiter.

        Nebeneinander wird nur getrennt, was lang und breit ist wie Kassenzettel. So bleibt die
        Betragsspalte am Zettel und auf einem Formular „Betrag:“ bei dem Betrag daneben.
        """
        # Staub neben dem Zettel ist keine Spalte: sonst hängt er sich an den Zettel und macht ihn breit wie das Blatt.
        spalten = [(a, b) for a, b in _bereiche([any(punkt[x, y] for y in range(o, u)) for x in range(l, r)], spalte)
                   if tinte(l + a, o, l + b, u) >= staub]
        spalten = _schmale_anhaengen(spalten, 30 * mm / k)
        gesamt = hoehe(l, o, r, u)
        if len(spalten) == 1 and (spalten[0][1] - spalten[0][0]) * k >= 140 * mm and gesamt * k >= 100 * mm:
            # Breit und hoch wie zwei Kassenzettel, die sich fast berühren: dann reicht eine schmale leere Spalte,
            # wenn beide Teile selbst hoch und breit wie Kassenzettel sind.
            eng = _schmale_anhaengen([(a, b) for a, b in _bereiche([any(punkt[x, y] for y in range(o, u))
                                                                     for x in range(l, r)], 1)
                                      if tinte(l + a, o, l + b, u) >= staub], 30 * mm / k)
            if len(eng) > 1 and all(hoehe(l + a, o, l + b, u) >= 0.4 * gesamt and (b - a) * k >= 45 * mm
                                    for a, b in eng):
                spalten = eng
        if len(spalten) > 1 and gesamt * k >= 30 * mm and \
                all(hoehe(l + a, o, l + b, u) >= 0.4 * gesamt for a, b in spalten):
            return [t for a, b in spalten for t in schneiden(l + a, o, l + b, u, spalte, zeile)]
        # Ein Kassenzettel und daneben, mit viel Abstand, eine kürzere Notiz: Der Zettel ist schmal und lang, die Lücke
        # geht über seine ganze Länge. Auf einem Brief oder Formular reicht immer eine Zeile weiter hinüber.
        if len(spalten) > 1 and all(c - b >= 20 * mm / k for (_, b), (c, _) in zip(spalten, spalten[1:])) and \
                all((b - a) * k >= 30 * mm for a, b in spalten) and \
                any((b - a) * k <= 90 * mm and hoehe(l + a, o, l + b, u) * k >= 120 * mm for a, b in spalten):
            return [t for a, b in spalten for t in schneiden(l + a, o, l + b, u, spalte, zeile)]
        zeilen = _bereiche([any(punkt[x, y] for x in range(l, r)) for y in range(o, u)], zeile)
        if len(zeilen) > 1:
            return [t for a, b in zeilen for t in schneiden(l, o + a, r, o + b, spalte, zeile)]
        if not spalten or not zeilen:
            return []
        return [(l + spalten[0][0], o + zeilen[0][0], l + spalten[-1][1], o + zeilen[-1][1])]  # alles, was dasteht

    spalte, zeile = 2.5 * mm / k, 15 * mm / k  # Mindestabstände in Feldern
    # Zu viele Teile: erst Übereinanderliegendes zusammenlassen, dann erst Zettel nebeneinander.
    nie = w + h
    for fs, fz in [(1, 1), (1, 1.6), (1, 2.6), (1, 4), (1, nie), (1.6, nie), (2.6, nie), (nie, nie)]:
        kaesten = [t for t in schneiden(0, 0, w, h, round(spalte * fs), round(zeile * fz))
                   if (t[2] - t[0]) * (t[3] - t[1]) * k * k > 60 * mm * mm]  # einzelne Flecken zählen nicht
        if len(kaesten) <= hoechstens:
            break
    # Ein gedruckter Brief (Rechnung auf A4) zerfällt an seinen großen Abständen in viele flache Blöcke: Anschrift,
    # Posten, Summen. Alle Blöcke sind niedriger als 40 % des Blatts, mindestens die Hälfte ist flach (breiter als
    # hoch; der Kopf mit Logo und Datum rechts oft nicht), zusammen reichen sie über mehr als die halbe Höhe und
    # 60 % der Breite, und mindestens einer (Anschrift, Bestellzeile, Tabelle) ist breiter als 35 % des Blatts.
    # Kassenzettel sind dagegen schmal. Dann das Blatt als Ganzes lesen, sonst stehen die Summen ohne ihre Rechnung da.
    # Oder: alle Teile sind breiter als das halbe Blatt (Kopf und Rumpf eines Briefs), so breit ist kein Kassenzettel.
    brief = len(kaesten) >= 3 and all(u - o < 0.4 * h for l, o, r, u in kaesten) \
        and 2 * sum(u - o < r - l for l, o, r, u in kaesten) >= len(kaesten) \
        and any(r - l > 0.35 * w for l, o, r, u in kaesten) \
        and max(u for *_, u in kaesten) - min(o for _, o, *_ in kaesten) > 0.5 * h \
        and max(r for _, _, r, _ in kaesten) - min(l for l, *_ in kaesten) > 0.6 * w
    if brief or len(kaesten) >= 2 and all(r - l > 0.5 * w for l, o, r, u in kaesten):
        kaesten = [(min(t[0] for t in kaesten), min(t[1] for t in kaesten),
                    max(t[2] for t in kaesten), max(t[3] for t in kaesten))]
    if not kaesten or len(kaesten) > hoechstens:  # leer oder immer noch zu zerstückelt: nur den Rand weg
        kasten = klein.getbbox()
        if not kasten:
            return [grau]
        kaesten = [kasten]
    rand = round(3 * mm)
    teile = []
    for l, o, r, u in kaesten:
        box = (max(0, l * k - rand), max(0, o * k - rand), min(grau.width, r * k + rand), min(grau.height, u * k + rand))
        teil = grau.crop(box)
        teil.info["hand"] = notiz_in_farbe(bild.crop(box), mm)
        teil.info["kasten"] = box
        teile.append(teil)
    return teile


def notiz_in_farbe(bild: Image.Image, mm: float) -> bool:
    """Eine Notiz in farbigem Kuli: Die dunkle Tinte ist überwiegend farbig (graue Karolinien sind zu hell, um
    mitzuzählen), und die farbigen Zeilen sind hoch wie Handschrift (ab 5 mm). Farbig gedruckte Rechnungen haben
    auch viel Farbe, aber in Zeilen von 2–4 mm."""
    if bild.mode not in ("RGB", "RGBA", "P"):
        return False
    r, g, b = bild.convert("RGB").split()
    hell = ImageChops.lighter(ImageChops.lighter(r, g), b)
    dunkel = ImageChops.darker(ImageChops.darker(r, g), b)
    tinte = dunkel.point(lambda x: 255 if x < 150 else 0)
    farbig = ImageChops.multiply(ImageChops.subtract(hell, dunkel).point(lambda x: 255 if x > 35 else 0), tinte)
    n = tinte.histogram()[255]
    if not n or farbig.histogram()[255] < 0.5 * n:
        return False
    # Höhe der farbigen Zeilen: Läufe von Pixelreihen mit Farbe, kleine Lücken überbrückt
    reihen = [v > 2 for v in farbig.resize((1, bild.height), Image.BOX).get_flattened_data()]
    hoehen = [(e - a) / mm for a, e in _bereiche(reihen, max(1, round(0.6 * mm))) if e - a > mm]
    return len(hoehen) >= 2 and sorted(hoehen)[len(hoehen) // 2] >= 5


def auswerten(mail: Mail, rahmen: rahmen_.Auswahl | None = None) -> Auswertung:
    """rahmen: nur bei Scans, die von Klaus bestätigten Rahmen um die Zettel."""
    aus = Auswertung()
    bloecke = [] if mail.scan else [f"Von: {mail.absender}\nBetreff: {mail.betreff}\n\n{mail.text}"]
    belegtext = ""
    for a in mail.anhaenge:
        texte = _anhang(a, aus, scan=bool(mail.scan), rahmen=rahmen)
        if any(t.strip() for t in texte):
            belegtext += "\n".join(texte) + "\n"
            bloecke.append(f"--- Anhang {a.name} ---\n" + "\n".join(texte))
    belegtext += aus.ocr
    aus.text, aus.belegtext = "\n\n".join(bloecke), belegtext
    aus.mail_ibans = pruefung.ibans_im_text(mail.text)
    aus.beleg_ibans = pruefung.ibans_im_text(belegtext)
    if len(aus.girocodes) > 1:
        aus.warnungen.append("In der Mail stecken mehrere verschiedene GiroCodes. Übernommen wurde der erste.")
    if pruefung.verdaechtig(aus.text + "\n" + aus.ocr):
        aus.warnungen.append("Die Mail erwähnt eine geänderte Bankverbindung. Bitte beim Empfänger nachfragen, "
                             "aber nicht über die Kontaktdaten aus dieser Mail.")
    if mail.unvollstaendig:
        aus.warnungen.append("Die Mail ist in Thunderbird möglicherweise nicht vollständig gespeichert.")
    if mail.logos:
        aus.hinweise.append(f"{mail.logos} kleine eingebettete Bilder (Logos) wurden weggelassen.")
    return aus


def braucht_ki(art: str, aus: Auswertung, name_bekannt: bool) -> bool:
    """Bei sicherer Quelle und bekanntem Namensmuster muss niemand auf die KI warten."""
    return art == "erstattung" or not (aus.girocodes or aus.rechnung) or not name_bekannt


def kollekte_betrag(einzel: list[Decimal]) -> tuple[Decimal, str]:
    """Eine Kollekte wird nur einmal gezählt. Mehrere Seiten oder Ausschnitte sind Gegenprobe oder
    Teilsummen (Scheine, Münzen), keine weiteren Beträge: es gilt der größte. Passen die übrigen
    nicht dazu, kommt ein Hinweis."""
    groesster = max(einzel)
    rest = [b for b in einzel if b != groesster]
    if sum(rest, Decimal(0)) > groesster:
        return groesster, ("Auf dem Kollektenzettel stehen Beträge, die nicht zusammenpassen: "
                           + ", ".join(pruefung.betrag_lesbar(b) for b in einzel) + ". Bitte nachzählen.")
    return groesster, ""


_WERTE = {Decimal(w) for w in ("500", "200", "100", "50", "20", "10", "5", "2", "1", "0.5", "0.2", "0.1",
                                "0.05", "0.02", "0.01")}
_ZAHL = r"(\d{1,5}(?:,\d{1,2})?)"
# Eine Zeile der Zählliste: „10,00 € 7 70,-“ (volle Euro von Hand oft mit Strich statt Nullen, das Komma davor
# übersieht die Texterkennung oft: „10,00 € 7 70 —“)
_ZEILE = re.compile(r"^\D*?(\d{1,3},\d{2})\s*€?\s+(\d{1,4})\s+" + _ZAHL + r"(?:\s*,?\s*[-–—]+)?\s*€?\s*$")
_GESAMT = re.compile(r"(?i)\bgesamt\s*:?\s*" + _ZAHL)


def kollekte_zweck(abschrift: list[str]) -> str:
    """Der von Hand eingetragene Verwendungszweck, etwa „eigene Gemeinde“ oder „Brot für die Welt“.
    Steht in derselben Zeile hinter dem Doppelpunkt oder in der nächsten Zeile."""
    zeilen = [z.strip() for t in abschrift for z in (t or "").splitlines()]
    for i, z in enumerate(zeilen):
        if not (m := re.search(r"(?i)verwendungszweck\s*:?(.*)", z)):
            continue
        for kandidat in [m[1], *zeilen[i + 1:i + 3]]:
            text = re.sub(r"HAND:|GESTRICHEN:|\[unleserlich\]|[.…_|]{2,}", " ", kandidat)
            text = " ".join(text.replace("|", " ").split()).strip(" :.-")
            # keine Sonderzeichen: „Eigene Gemeinde (Spendenbox)“ → „Eigene Gemeinde Spendenbox“ (Klaus, 20.12.2026)
            text = " ".join(re.sub(r"[^\w+\-\s]", " ", text).split()).strip(" -")
            if text and re.search(r"[A-Za-zÄÖÜäöüß]{3}", text) and not re.search(r"(?i)scheine|m[üu]nzen|gezählt", text):
                return text[:40]
    return ""


_TAG = re.compile(r"(?<!\d)(\d{1,2})\s*[.,/-]\s*(\d{1,2})\s*[.,/-]\s*(\d{4}|\d{2})(?!\d)")


def kollekte_datum(abschrift: list[str]) -> date | None:
    """Das Datum der Kollekte hinter „am:“, von Hand oft mit Lücken („06. 12. 2026“). Steht in
    derselben Zeile oder in der nächsten. Ohne „am:“ (ein Zettel frei von Hand): das einzige Datum darauf."""
    zeilen = [re.sub(r"HAND:|\[unleserlich\]|[…_|]", " ", z) for t in abschrift for z in (t or "").splitlines()]

    def lesen(t: re.Match) -> date | None:
        tag, monat, jahr = int(t[1]), int(t[2]), int(t[3])
        try:
            return date(jahr + 2000 if jahr < 100 else jahr, monat, tag)
        except ValueError:
            return None

    for i, z in enumerate(zeilen):
        if not (m := re.search(r"(?i)(?<![A-Za-zÄÖÜäöüß])am\s*:?(.*)", z)):
            continue
        for kandidat in [m[1], *zeilen[i + 1:i + 2]]:
            if (t := _TAG.search(kandidat)) and (tag := lesen(t)):
                return tag
    # Zeitstempel der Kasse oder TSE zählen nicht; mehrere verschiedene Daten: lieber fragen
    alle = {d for z in zeilen if not re.search(r"\d{4}-\d{2}-\d{2}T", z) for t in _TAG.finditer(z) if (d := lesen(t))}
    return alle.pop() if len(alle) == 1 else None


def kollekte_jahr(tag: date, heute: date) -> date:
    """Eine Kollekte ist höchstens ein Jahr alt und nie in der Zukunft. Passt nur das Jahr nicht, ist es verlesen
    („26“ von Hand als „20“): Dann gilt der letzte solche Tag bis heute (Klaus, 26.12.2026)."""
    if 0 <= (heute - tag).days <= 366:
        return tag
    for jahr in (heute.year, heute.year - 1):
        try:
            if (neu := tag.replace(year=jahr)) <= heute:
                return neu
        except ValueError:  # 29.2.
            pass
    return tag


def zweck_wie_frueher(zweck: str, frueher: list[str]) -> str:
    """Von Hand Geschriebenes ist oft um einen Buchstaben verlesen („eine Gemeinde“ statt „eigene Gemeinde“).
    Beginnt ein früherer Zweck fast genauso, gilt seine Schreibweise, sonst ""."""
    norm = pruefung.normalisiert
    wort, kandidaten = norm(zweck), {}
    for f in frueher:
        anfang = " ".join(f.split()[:len(zweck.split())])
        kandidaten.setdefault(norm(anfang), anfang)
    if len(wort) < 8 or wort in kandidaten:
        return ""
    ziffern = re.sub(r"\D", "", wort)
    beste = max(((SequenceMatcher(None, wort, k).ratio(), k) for k in kandidaten if re.sub(r"\D", "", k) == ziffern),
                default=(0, ""))
    return kandidaten[beste[1]] if beste[0] >= 0.85 else ""


# „Den Betrag ziehen wir per SEPA-Lastschrift … zum Fälligkeitstag … ein.“, „wird von Ihrem Konto abgebucht“.
# Nicht: „Kosten bei Nichteinlösung des SEPA-Lastschriftverfahrens“ in den AGB oder „Zahlung per Lastschrift möglich“.
_EINZUG = re.compile(r"(?is)\b(?:ziehen|buchen)\s+wir\b.{0,250}?\b(?:ein|ab)\b"
                     r"|\b(?:wird|werden)\b.{0,150}?\b(?:abgebucht|eingezogen)\b")
_LASTSCHRIFT_WORT = re.compile(r"(?i)lastschrift|einzug|abbuchung|von\s+ihrem\s+konto|mandat")


def lastschrift(text: str) -> str:
    """Zieht der Aussteller den Betrag per Lastschrift ein? Dann den Hinweis dazu, sonst "". Mit Fälligkeit,
    wenn sie im selben Satz steht."""
    for m in _EINZUG.finditer(text or ""):
        satz = m.group()
        if not _LASTSCHRIFT_WORT.search(satz) or re.search(r"(?i)\bnicht\b|rücklastschrift|nichteinlösung", satz):
            continue
        tag = re.search(r"\b\d{1,2}\.\d{1,2}\.(?:\d{4}|\d{2})\b", satz)
        return ("Diese Rechnung wird per Lastschrift eingezogen" + (f" (fällig {tag.group()})" if tag else "")
                + ": keine Überweisung nötig, „Überweisen“ ist deshalb nicht angehakt.")
    return ""


def kollekte_korrigieren(antwort: dict) -> list[str]:
    """Der gezählte Betrag ist von Hand oft verlesen („125“ als „725“). Stehen Scheine und Münzen vorn auf dem
    Zettel und ergibt die Zählliste genau dasselbe, sind das zwei unabhängige Angaben: dann gilt ihre Summe.
    Gibt es nur eine davon und passt sie nicht, bleibt der Betrag, aber es wird rot gefragt. Gefragt wird auch,
    wenn „Gesamt“ in der Zählliste nur mit dem eingetragenen Betrag einer Zeile aufgeht (_gruppe_aufloesen)."""
    einzel = antwort.get("einzelbetraege") or []
    werte = [pruefung.betrag_lesen(x.get("betrag")) for x in einzel]
    if not einzel or None in werte:
        return []
    gezaehlt = kollekte_betrag(werte)[0]
    s_text, m_text, gruppen, zeilen = _zaehlliste(antwort.get("abschrift") or [])
    scheine, muenzen, fragen = gruppen[0].summe, gruppen[1].summe, gruppen[0].fragen + gruppen[1].fragen
    lesbar = pruefung.betrag_lesbar
    vorn = s_text + m_text if s_text is not None and m_text is not None else None
    liste = scheine + muenzen if zeilen else None
    if vorn is not None and liste is not None and s_text == scheine and m_text == muenzen and vorn != gezaehlt:
        neu = str(vorn.quantize(Decimal("0.01")))
        for x, wert in zip(einzel, werte):  # auch eine zweite Lesung desselben verlesenen Betrags
            if wert == gezaehlt:
                x["betrag"] = neu
        # errechnet, nicht abgeschrieben: der Abgleich mit der Abschrift soll ihn nicht „vermutet“ nennen
        antwort.setdefault("berechnet", []).append(str(pruefung.betrag_lesen(neu)))
        # vorn und Zählliste stimmen überein: nur ein Hinweis, keine Rückfrage (Klaus, 25.12.2026)
        unsicher = _unsicher_gelesen(gezaehlt, antwort.get("unsicher") or [])
        antwort.setdefault("info", []).append(
            f"Gelesen war „{lesbar(gezaehlt)} € gezählt“{', vermutlich verlesen' if unsicher else ''}. Scheine "
            f"{lesbar(s_text)} und Münzen {lesbar(m_text)} ergeben vorn und in der Zählliste {lesbar(vorn)}. "
            f"Übernommen ist {lesbar(vorn)}.")
        return fragen
    notiz = _zaehlnotiz_summe(antwort.get("abschrift") or [])
    if vorn is None and not zeilen and notiz is not None and notiz != gezaehlt:
        text = re.sub(r"HAND:|GESTRICHEN:", " ", "\n".join(t or "" for t in antwort.get("abschrift") or []))
        if lesbar(gezaehlt) in text:  # steht so auf dem Zettel: nicht stillschweigend ersetzen
            return [f"Gelesen ist {lesbar(gezaehlt)} €, die Zählung auf dem Zettel ergibt aber {lesbar(notiz)} €. "
                    "Bitte den Betrag mit dem Zettel vergleichen."]
        for x, wert in zip(einzel, werte):
            if wert == gezaehlt:
                x["betrag"] = str(notiz)
        antwort.setdefault("ersetzt", []).append(str(gezaehlt))
        # zwei Angaben stimmen überein: nur ein Hinweis, keine Rückfrage (Klaus, 20.12.2026)
        antwort.setdefault("info", []).append(
            f"Die KI hatte {lesbar(gezaehlt)} € angegeben, das steht so nicht auf dem Zettel. Die gezählten Beträge "
            f"ergeben zusammen {lesbar(notiz)} €, so steht es auch darunter. Übernommen ist {lesbar(notiz)}.")
        return []
    if liste is not None and liste == gezaehlt:
        return fragen  # Zählliste und gezählter Betrag stimmen überein: vorn ist wohl nur anders eingetragen
    andere = vorn if vorn is not None else liste
    if andere is not None and andere != gezaehlt:
        stellen = [f"{name} vorn {lesbar(a)}, in der Zählliste {lesbar(b)}"
                   for name, a, b in (("Scheine", s_text, scheine), ("Münzen", m_text, muenzen)) if a != b] \
            if vorn is not None and zeilen else []
        return [f"Gelesen ist „{lesbar(gezaehlt)} € gezählt“, Scheine und Münzen ergeben aber {lesbar(andere)}"
                + (f" ({'; '.join(stellen)})" if stellen else "") + ". Bitte den Betrag mit dem Zettel vergleichen.", *fragen]
    return fragen


# Frei von Hand gezählt: „5 cent 125 x 0,05 6,25 €“. Stückzahl und Wert sind oft verlesen, die Beträge rechts
# und ihre Summe darunter sind die Angabe, die zählt.
_NOTIZ_ZEILE = re.compile(r"(\d{1,4})\s*[x×*]\s*\d{1,3}(?:,\d{1,2})?\s*€?\s+(\d{1,5},\d{2})\s*€?\s*$")
_NUR_BETRAG = re.compile(r"^\s*(?:summe|gesamt|zusammen|=)?\s*:?\s*(\d{1,5},\d{2})\s*€?\s*$", re.I)


def _zaehlnotiz_summe(abschrift: list[str]) -> Decimal | None:
    """Die Summe einer freien Zählnotiz, wenn mindestens zwei Zeilen „Stück x Wert Betrag“ da sind und ihre
    Beträge zusammen genau den Betrag ergeben, der allein in einer der folgenden Zeilen steht. Sonst None."""
    zeilen = [re.sub(r"HAND:|GESTRICHEN:|\||~~", " ", z).strip() for t in abschrift for z in (t or "").splitlines()]
    summe, anzahl = Decimal(0), 0
    for z in zeilen:
        if m := _NOTIZ_ZEILE.search(z):
            summe += pruefung.betrag_lesen(m[2]) or Decimal(0)
            anzahl += 1
        elif anzahl >= 2 and (m := _NUR_BETRAG.match(z)):
            return summe if pruefung.betrag_lesen(m[1]) == summe else None
    return None


def _unsicher_gelesen(betrag: Decimal, zeilen: list[str]) -> bool:
    """Steht dieser Betrag in einer Zeile, in der die Texterkennung eine Ziffer nicht sicher gelesen hat?"""
    ganz = int(betrag) if betrag == betrag.to_integral_value() else None
    for zeile in zeilen:
        if ganz is not None and re.search(rf"(?<![\d.,]){ganz}(?![\d])", zeile):
            return True
        if pruefung.betrag_lesbar(betrag) in zeile or f"{betrag:.2f}" in zeile:
            return True
    return False


@dataclass
class _Gruppe:
    """Scheine oder Münzen der Zählliste."""
    zeilen: list[tuple[Decimal, int, Decimal]] = field(default_factory=list)  # Wert, Stückzahl, eingetragener Betrag
    gesamt: set[Decimal] = field(default_factory=set)
    summe: Decimal = Decimal(0)
    stimmt: bool = False  # die Summe ist durch „Gesamt“ oder die Angabe vorn bestätigt
    fragen: list[str] = field(default_factory=list)


def _zeile_text(wert: Decimal, anzahl: int, betrag: Decimal) -> str:
    lesbar = pruefung.betrag_lesbar
    return f"{lesbar(wert)} €: {anzahl} Stück sind {lesbar(anzahl * wert)} €, eingetragen ist {lesbar(betrag)} €."


def _gruppe_aufloesen(name: str, g: _Gruppe, vorn: Decimal | None) -> None:
    """Jede Zeile sagt ihren Betrag zweimal: Stückzahl × Wert und eingetragen. Weichen sie ab, entscheidet „Gesamt“,
    sonst die Angabe vorn (Klaus, 25.12.2026). Geht es mit allen Stückzahlen auf, war nur ein Betrag verlesen. Geht es
    nur mit dem eingetragenen Betrag auf, kann sich auch jemand verrechnet haben: dann wird gefragt."""
    g.summe = sum((n * w for w, n, _ in g.zeilen), Decimal(0))
    if not g.zeilen:
        return
    gesamt = next(iter(g.gesamt)) if len(g.gesamt) == 1 else None
    ziele = [z for z in dict.fromkeys((gesamt, vorn)) if z is not None]
    if g.summe in ziele:
        g.stimmt = True
        return
    offen = [z for z in g.zeilen if z[0] * z[1] != z[2]]
    for zahl in range(1, len(offen) + 1):  # möglichst wenige Stückzahlen verwerfen
        for ziel in ziele:
            wege = [w for w in itertools.combinations(offen, zahl)
                    if g.summe + sum(b - n * wert for wert, n, b in w) == ziel]
            if wege:
                g.summe, g.stimmt = ziel, True
                g.fragen = [f"{name}: {_zeile_text(*z)} Nur mit dem eingetragenen Betrag ergeben sich die "
                            f"{pruefung.betrag_lesbar(ziel)} € vom Zettel. Bitte die Stückzahl mit dem Zettel vergleichen."
                            for z in offen if any(z in w for w in wege)]
                return
    if gesamt is not None and gesamt == vorn:  # zweimal derselbe Betrag, die Zeilen sind nicht sicher zu lesen
        lesbar = pruefung.betrag_lesbar
        g.fragen = [f"{name}: Die Zeilen der Zählliste ergeben {lesbar(g.summe)} €, „Gesamt“ und die Angabe vorn sind "
                    f"{lesbar(gesamt)} €. Bitte die Zeilen mit dem Zettel vergleichen."
                    + "".join(" " + _zeile_text(*z) for z in offen)]
        g.summe, g.stimmt = gesamt, True


def _zaehlliste(abschrift: list[str]) -> tuple[Decimal | None, Decimal | None, tuple[_Gruppe, _Gruppe], int]:
    """(Scheine vorn, Münzen vorn, (Scheine, Münzen) der Zählliste, gelesene Zeilen der Zählliste)."""
    text = re.sub(r"HAND:|GESTRICHEN:|\||~~", " ", "\n".join(t or "" for t in abschrift))
    scheine, muenzen = _Gruppe(), _Gruppe()
    laufend = None
    for zeile in text.splitlines():
        if m := _ZEILE.match(zeile.strip()):
            wert, betrag = pruefung.betrag_lesen(m[1]), pruefung.betrag_lesen(m[3])
            if wert in _WERTE and betrag is not None:
                laufend = scheine if wert >= 5 else muenzen
                laufend.zeilen.append((wert, int(m[2]), betrag))
        elif laufend and (m := _GESAMT.search(zeile)) and (g := pruefung.betrag_lesen(m[1])) is not None:
            laufend.gesamt.add(g)  # „Gesamt“ steht jeweils unter den Scheinen und unter den Münzen
    s_text, m_text = _angabe(text, "scheine"), _angabe(text, "m[üu]nzen")
    _gruppe_aufloesen("Scheine", scheine, s_text)
    _gruppe_aufloesen("Münzen", muenzen, m_text)
    return s_text, m_text, (scheine, muenzen), len(scheine.zeilen) + len(muenzen.zeilen)


def _angabe(text: str, wort: str) -> Decimal | None:
    """Der Betrag hinter „Scheine:“ oder „Münzen:“. Steht dort die Stückzahl und der Betrag in Klammern
    („Scheine: 16 (190 €)“), gilt der Betrag in der Klammer."""
    if m := re.search(r"(?i)\b" + wort + r"\s*:\s*\d{1,4}\s*\(\s*" + _ZAHL + r"\s*(?:,\s*[-–—]+)?\s*€?\s*\)", text):
        return pruefung.betrag_lesen(m[1])
    m = re.search(r"(?i)\b" + wort + r"\s*:\s*" + _ZAHL, text)
    return pruefung.betrag_lesen(m[1]) if m else None


def kollekte_pruefen(abschrift: list[str], gezaehlt: Decimal | None) -> list[str]:
    """Gegenprobe zwischen Zählliste (Stück je Schein und Münze) und den Summen auf dem Zettel.

    Was sich nicht sicher lesen lässt, wird übergangen: nur echte Widersprüche werden gemeldet. Zeilen, die „Gesamt“
    schon geklärt hat, stehen nicht hier, nach den übrigen fragt kollekte_korrigieren.
    """
    lesbar = pruefung.betrag_lesbar
    s_text, m_text, gruppen, zeilen = _zaehlliste(abschrift)
    scheine, muenzen = gruppen[0].summe, gruppen[1].summe
    meldungen = [_zeile_text(w, n, b) for g in gruppen if not g.stimmt for w, n, b in g.zeilen if w * n != b]
    if zeilen:
        for name, liste, angegeben in (("Scheine", scheine, s_text), ("Münzen", muenzen, m_text)):
            if angegeben is not None and liste != angegeben:
                meldungen.append(f"{name}: laut Zählliste {lesbar(liste)} €, eingetragen {lesbar(angegeben)} €.")
        text = re.sub(r"HAND:|GESTRICHEN:|\||~~", " ", "\n".join(t or "" for t in abschrift))
        gesamte = {pruefung.betrag_lesen(g) for g in _GESAMT.findall(text)}
        for g in sorted(gesamte - {scheine, muenzen, scheine + muenzen, None}):
            meldungen.append(f"„Gesamt: {lesbar(g)} €“ passt zu keiner Summe der Zählliste "
                             f"(Scheine {lesbar(scheine)} €, Münzen {lesbar(muenzen)} €).")
    teile = (s_text, m_text) if s_text is not None and m_text is not None else \
        (scheine, muenzen) if zeilen else None
    if gezaehlt is not None and teile and sum(teile) != gezaehlt:
        meldungen.append(f"Scheine und Münzen ergeben {lesbar(sum(teile))} €, gezählt sind {lesbar(gezaehlt)} €.")
    return meldungen


def felder(art: str, aus: Auswertung, ki: dict | None) -> dict[str, Feld]:
    """Reihenfolge der Quellen: GiroCode, E-Rechnung, KI.

    Bei Erstattungen kommen Name, IBAN und BIC hier nie vor: die liefert nur
    die Empfängerliste.
    """
    ki = ki or {}
    f = {n: Feld() for n in ("empfaenger", "iban", "bic", "betrag", "waehrung", "angaben", "rechnungsnummer",
                             "kategorie", "kurzzweck")}

    def setze(name: str, wert, quelle: str) -> None:
        if wert not in (None, "") and f[name].wert in (None, ""):
            f[name] = Feld(wert, quelle)

    setze("kurzzweck", pruefung.einzeilig(ki.get("kurzzweck", "")), "KI")

    if art in ("erstattung", "kollekte"):
        einzel = [pruefung.betrag_lesen(e["betrag"]) for e in ki.get("einzelbetraege", [])]
        if einzel and all(b is not None for b in einzel):
            setze("betrag", kollekte_betrag(einzel)[0] if art == "kollekte" else sum(einzel, Decimal(0)), "KI")
        setze("kategorie", ki.get("kategorie", ""), "KI")
        setze("waehrung", pruefung.waehrung_belegt(ki.get("waehrung", ""), aus.text + "\n".join(ki.get("abschrift", []) or [])), "KI")
        return f

    def angaben(nummer: str, kunde: str) -> str:
        return " ".join(t for t in (nummer, f"KD {kunde}" if kunde else "") if t)

    if aus.girocodes:
        g = aus.girocodes[0]
        for name, wert in (("empfaenger", g.name), ("iban", g.iban), ("bic", g.bic), ("betrag", g.betrag),
                           ("angaben", g.zweck), ("waehrung", "EUR")):
            setze(name, wert, "GiroCode")
        if not (aus.rechnung and aus.rechnung["rechnungsnummer"]):
            setze("rechnungsnummer", g.zweck, "GiroCode")
    for daten, quelle in ((aus.rechnung, "E-Rechnung"), (ki, "KI")):
        if not daten:
            continue
        setze("empfaenger", pruefung.einzeilig(daten["empfaenger_name"]), quelle)
        # Eine BIC nur aus derselben Quelle wie die IBAN, sonst passen sie evtl. nicht zusammen.
        if not f["iban"].wert:
            setze("iban", pruefung.iban_kompakt(daten["iban"]), quelle)
            setze("bic", pruefung.iban_kompakt(daten["bic"]), quelle)
        setze("betrag", pruefung.betrag_lesen(daten["betrag"]), quelle)
        w = daten["waehrung"].upper()  # die der KI nur, wenn sie im Text steht
        setze("waehrung", w if quelle != "KI" else
              pruefung.waehrung_belegt(w, aus.text + "\n".join(daten.get("abschrift", []) or [])), quelle)
        setze("rechnungsnummer", pruefung.einzeilig(daten["rechnungsnummer"]), quelle)
        setze("angaben", pruefung.einzeilig(daten.get("zweck") or ""), quelle)  # vorgegeben: geht vor den Nummern
        setze("angaben", angaben(pruefung.einzeilig(daten["rechnungsnummer"]),
                                 pruefung.einzeilig(daten["kundennummer"])), quelle)
    return f


_GELD = r"(?:(?:EUR|€)\s*)?(\d{1,3}(?:\.\d{3})+,\d{2}|\d+,\d{2})(?!\d|\s*%)"
# Nur im selben Satz, und vor dem Betrag steht „von“, „Betrag:“ oder Ähnliches: sonst träfe es auch den ersten Posten
_LUECKE = r"(?:(?!\d,\d\d|\n\s*\n|\.\s+(?-i:[A-ZÄÖÜ]))[^!?;]){0,90}?"
_VOR_GELD = r"\b(?:von|über|noch|nur|sie|betrag|summe|\w*anteil)\s*:?\s*"
_ZAHLEN = r"\b(?:überweisen|bezahlen|zahlen|begleichen|entrichten)\b"
# „Bitte überweisen Sie Ihren Anteil von 12,30 EUR“, „Wir bitten Sie, den Betrag von 12,30 EUR zu überweisen“
_AUFFORDERUNG = (rf"(?:\bbitte\b[^.!?;\d]{{0,40}}?{_ZAHLEN}|{_ZAHLEN}\s+sie\s+bitte\b|"
                 r"\bbitten\b[^.!?;\d]{0,20}?\bum\b[^.!?;\d]{0,30}?(?:überweisung|zahlung|begleichung)\b)")
_BITTE = [re.compile(rf"(?is){_AUFFORDERUNG}{_LUECKE}{_VOR_GELD}{_GELD}"),
          # ohne „von“ davor („bis 10.01. 12,30 EUR“) nur in derselben Zeile und mit Währung
          re.compile(rf"(?i){_AUFFORDERUNG}(?:(?!\d,\d\d|\.\s+(?-i:[A-ZÄÖÜ]))[^!?;\n]){{0,90}}?(?=(?:EUR|€)|[\d.,]+\s*(?:EUR|€)){_GELD}"),
          re.compile(rf"(?is)\bbitten?\b{_LUECKE}{_VOR_GELD}{_GELD}{_LUECKE}{_ZAHLEN}")]
# „Versichertenanteil: 10 % EUR 12,30“
# nicht „Kein Versichertenanteil … 47,21“: das zahlt die Kasse ganz
_ANTEIL = re.compile(rf"(?im)^(?!.*\b(?:keine?n?|ohne)\s+(?:versicherten|patienten|eigen)anteil).*\b(?:versicherten|patienten|eigen)anteil\b[^\n]*?{_GELD}\s*(?:EUR|€)?[ \t\r]*$")
_BEDINGT = re.compile(r"(?i)skonto|abz[üu]glich|mahn|verzug|\brate\b|\braten\b|bereits")


# „Skonto“ oder „abzüglich 3 %“: dann fragt die KI nach Beträgen und Frist, für Mails und Scans gleich
SKONTO = re.compile(r"(?i)skonto|abz[üu]glich\s*\d+(?:[.,]\d+)?\s*%")


# Anzahlung jetzt, Rest später (Klaus, 25.12.2026): dann fragt die KI nach den Beträgen
ANZAHLUNG = re.compile(r"(?i)\banzahlung")
# „abzüglich geleisteter Anzahlung“: die ist schon bezahlt, zu wählen gibt es nichts mehr
ANZAHLUNG_BEZAHLT = re.compile(r"(?i)(?:abz[üu]glich|abzgl|geleistete|erhaltene|gezahlte|bezahlte|bereits|minus)[^.\n]{0,40}\banzahlung|"
                               r"\banzahlung[^.\n]{0,40}\b(?:erhalten|geleistet|eingegangen|verrechnet|abgezogen)\b")
# Der Beleg gibt vor, was im Verwendungszweck stehen soll (Klaus, 25.12.2026)
ZWECK = re.compile(r"(?i)(?:verwendungs|zahlungs|[üu]berweisungs)zweck|\b(?:zahlungs)?referenz\b")


def betrag_im_text(betrag: Decimal, text: str) -> bool:
    """Steht dieser Betrag im Text, als „1.234,50“, „1234,50“ oder „1234.50“?"""
    lesbar = pruefung.betrag_lesbar(betrag)
    return any(re.search(rf"(?<![\d.,]){re.escape(s)}(?!\d)", text) for s in (lesbar, lesbar.replace(".", ""), f"{betrag:.2f}"))


def ist_anzahlung(betrag: Decimal, text: str) -> bool:
    """Steht der Betrag beim Wort „Anzahlung“: als erster danach oder direkt davor? Sonst könnte es der Rest sein."""
    for m in ANZAHLUNG.finditer(text):
        danach = re.search(_GELD, text[m.end():m.end() + 90])
        davor = re.search(_GELD + r"\s*(?:EUR|€)?\s*(?:als\s+)?$", text[max(0, m.start() - 30):m.start()])
        if any(g and pruefung.betrag_lesen(g[1]) == betrag for g in (danach, davor)):
            return True
    return False


def zweck_geprueft(zweck: str, text: str) -> str:
    """Der Verwendungszweck, den der Beleg vorgibt, aber nur, wenn er wörtlich dasteht. „Bitte Rechnungsnummer angeben“
    ist keiner, dann gelten Rechnungs- und Kundennummer."""
    zweck = re.sub(r"(?i)^\s*(?:(?:verwendungs|zahlungs|[üu]berweisungs)zweck|(?:zahlungs)?referenz)\s*:?\s*", "", pruefung.einzeilig(zweck))
    glatt = re.sub(r"[\W_]", "", zweck).lower()
    if len(glatt) < 3 or glatt not in re.sub(r"[\W_]", "", text).lower():
        return ""
    if not re.search(r"\d", zweck) and re.search(r"(?i)nummer|\bnr\b|-nr|\bnamen?\b|datum|angabe|angeben", zweck):
        return ""
    return zweck


def zweck_frage(angaben: str) -> list[str]:
    """Rückfrage, wenn außer der Belegnummer nichts im Verwendungszweck steht."""
    return [] if pruefung.ohne_beleg(angaben) else ["Auf dem Beleg wurde kein Verwendungszweck gefunden. Bitte prüfen."]


def geforderter_betrag(text: str) -> Decimal | None:
    """Der Betrag, um den die Rechnung ausdrücklich bittet, auch wenn der Gesamtbetrag höher ist: bei Ärzten zahlt die
    Kasse einen Teil (Klaus, 23.12.2026). None, wenn nichts oder Verschiedenes dasteht oder es um Skonto, Raten oder
    Mahnungen geht."""
    gebeten, anteile = set(), set()
    for muster, werte in (*((b, gebeten) for b in _BITTE), (_ANTEIL, anteile)):
        for m in muster.finditer(text):
            if _BEDINGT.search(text[max(0, m.start() - 60):m.end() + 60]):
                return None
            werte.add(pruefung.betrag_lesen(m[1]))
    # Mehrere Anteile (je Abschnitt einer): es gilt der, um den die Rechnung bittet
    alle = gebeten if len(gebeten) == 1 and gebeten <= anteile else gebeten | anteile
    wert = next(iter(alle)) if len(alle) == 1 else None
    return wert if wert and wert > 0 else None


def betrag_frage(betrag: Decimal | None, gefordert: Decimal | None) -> list[str]:
    """Rückfrage, wenn der Text um einen anderen Betrag bittet. Entscheiden tut die KI, eingetragen wird hier nichts
    (Klaus, 23.12.2026)."""
    if not gefordert or betrag == gefordert:
        return []
    return [(f"Eingetragen ist {pruefung.betrag_lesbar(betrag)} €, die Rechnung bittet aber um " if betrag else
             "Es ist kein Betrag eingetragen, die Rechnung bittet um ") + f"{pruefung.betrag_lesbar(gefordert)} €. Bitte prüfen."]


def warnungen(art: str, aus: Auswertung, f: dict[str, Feld]) -> list[str]:
    """Warnungen, die sich aus dem Vergleich der Quellen ergeben."""
    liste = list(aus.warnungen)
    if art in ("erstattung", "kollekte"):
        return liste
    iban = f["iban"].wert
    if aus.girocodes and aus.rechnung and aus.rechnung["iban"] and aus.rechnung["iban"] != aus.girocodes[0].iban:
        liste.append("GiroCode und E-Rechnung nennen verschiedene IBANs.")
    bekannt = aus.beleg_ibans or aus.mail_ibans
    if iban and f["iban"].quelle == "KI" and iban not in aus.beleg_ibans + aus.mail_ibans:
        liste.append("Die von der KI gelesene IBAN steht so nicht im Text. Bitte Zeichen für Zeichen prüfen.")
    elif iban and f["iban"].quelle != "KI" and bekannt and iban not in bekannt:
        liste.append(f"Die IBAN aus der Quelle {f['iban'].quelle} steht nicht im Text der Rechnung.")
    if len(set(aus.beleg_ibans)) > 1 and f["iban"].quelle == "KI":
        liste.append("Auf der Rechnung stehen mehrere IBANs. Bitte prüfen, ob die richtige gewählt ist.")
    return liste
