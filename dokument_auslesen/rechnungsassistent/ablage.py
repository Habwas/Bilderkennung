"""Belegnummer, Dateiname und die eine PDF je Beleg."""

from __future__ import annotations

import io
import os
import re
from datetime import date, datetime
from pathlib import Path

import pypdf
from fpdf import FPDF
from PIL import Image, ImageOps

from . import girocode, pruefung
from .postfach import Anhang, Mail

_RECHTSFORMEN = {"gmbh", "ag", "kg", "ohg", "ug", "gbr", "mbh", "ev", "eg", "se", "co", "und", "inh", "haftungsbeschraenkt"}


class AblageFehler(Exception):
    pass


# --- Nummer und Name ---------------------------------------------------------


def vergebene(namen: list[str], muster: re.Pattern) -> set[int]:
    return {int(m.group(1)) for n in namen if (m := muster.match(n))}


def naechste_nummer(namen: list[str], muster: re.Pattern) -> int:
    nummer = max(vergebene(namen, muster), default=0) + 1
    if nummer > 999:
        raise AblageFehler("Für dieses Jahr sind alle dreistelligen Belegnummern vergeben.")
    return nummer


def namensteil(text: str) -> str:
    """'Bäckerei Müller / Brötchen' -> 'Bäckerei.Müller.Brötchen'. Erlaubt sind nur Buchstaben, Ziffern und
    + - _ (Klaus, 20.12.2026); Klammern, Komma, & usw. fallen weg. Ein gleich doppeltes Wort steht nur einmal
    („Kollekte Kollekte Sonntag“)."""
    text = re.sub(r"[^\w+\-.\s]|[\x00-\x1f]", " ", text or "")
    woerter = [w for w in re.split(r"[\s.]+", text) if w]
    return ".".join(w for i, w in enumerate(woerter) if not i or w.lower() != woerter[i - 1].lower())


def nummer_von(name: str) -> str:
    """Die Belegnummer vorn im Dateinamen, leer bei Belegen ohne Nummer."""
    m = re.match(r"(\d{3})\.", name)
    return m[1] if m else ""


def dateiname(nummer: int | None, tag: date, mitte: str) -> str:
    """Ohne Nummer beginnt der Name mit dem Datum (Klaus, 22.12.2026)."""
    mitte = namensteil(mitte)
    if not mitte:
        raise AblageFehler("Der mittlere Teil des Dateinamens fehlt.")
    if len(mitte) > 150:
        raise AblageFehler("Der Dateiname ist zu lang.")
    return f"{f'{nummer:03d}.' if nummer else ''}{tag:%y%m%d}.{mitte}.pdf"


def tag_lesen(text: str) -> date | None:
    """Datum für den Dateinamen: „261206“ wie im Namen oder „06.12.2026“."""
    text = re.sub(r"\s+", "", text or "")
    if not re.fullmatch(r"\d{6}|\d{1,2}\.\d{1,2}\.(\d{2}|\d{4})", text):
        return None  # strptime nähme sonst auch „26126“
    for form in ("%y%m%d", "%d.%m.%Y", "%d.%m.%y"):
        try:
            return datetime.strptime(text, form).date()
        except ValueError:
            pass
    return None


def fruehere_mitten(namen: list[str], muster: re.Pattern, wer: str, art: str) -> list[str]:
    """Mittlere Namensteile früherer Belege desselben Lieferanten oder derselben Person.

    `namen` muss mit den neuesten Belegen beginnen.
    """
    woerter = [w for w in pruefung.normalisiert(wer).split() if len(w) > 1 and w not in _RECHTSFORMEN]
    if not woerter:
        return []
    mitten: list[str] = []
    for name in namen:
        m = muster.match(name)
        if not m or not name.lower().endswith(".pdf"):
            continue
        mitte = name[m.end():-4]
        if not pruefung.normalisiert(mitte).startswith(pruefung.normalisiert(art)):
            continue
        if set(woerter) <= set(pruefung.normalisiert(mitte).split()) and mitte not in mitten:
            mitten.append(mitte)
    return mitten


def neueste_zuerst(je_jahr: list[list[str]], muster: re.Pattern) -> list[str]:
    """Je Jahr nach Nummer absteigend; das neueste Jahr muss vorn stehen."""
    return [n for namen in je_jahr for n in sorted((n for n in namen if muster.match(n)), reverse=True)]


# --- PDF ---------------------------------------------------------------------


def _schriften() -> tuple[str, str]:
    ordner = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    return str(ordner / "arial.ttf"), str(ordner / "arialbd.ttf")


def _neues_pdf() -> FPDF:
    pdf = FPDF(format="A4")
    normal, fett = _schriften()
    pdf.add_font("Text", "", normal)
    pdf.add_font("Text", "B", fett)
    pdf.set_margins(20, 18, 20)
    pdf.set_auto_page_break(True, 18)
    pdf.add_page()
    return pdf


def _druckbar(text: str) -> str:
    """Emojis und Steuerzeichen fehlen in der Schrift und würden nur stören."""
    return "".join("□" if ord(c) > 0xFFFF else c for c in text if c in "\n\t" or ord(c) >= 32).replace("\t", "    ")


def _zeile(pdf: FPDF, name: str, wert: str, breite: int = 38) -> None:
    pdf.set_font("Text", "B", 10.5)
    pdf.cell(breite, 6.5, name)
    pdf.set_font("Text", "", 10.5)
    pdf.multi_cell(0, 6.5, _druckbar(wert) or "–", new_x="LMARGIN", new_y="NEXT", align="L")


def mailseiten(mail: Mail) -> bytes:
    pdf = _neues_pdf()
    _zeile(pdf, "Von:", mail.absender, 22)
    _zeile(pdf, "An:", mail.an, 22)
    _zeile(pdf, "Datum:", f"{mail.datum:%d.%m.%Y %H:%M}" if mail.datum else "", 22)
    _zeile(pdf, "Betreff:", mail.betreff, 22)
    pdf.ln(2)
    pdf.line(20, pdf.get_y(), 190, pdf.get_y())
    pdf.ln(4)
    pdf.set_font("Text", "", 10)
    pdf.multi_cell(0, 5, _druckbar(mail.text) or "(Mail ohne Text)", align="L")
    return bytes(pdf.output())


def hinweisseite(name: str, grund: str) -> bytes:
    pdf = _neues_pdf()
    pdf.set_font("Text", "B", 14)
    pdf.cell(0, 10, "Anhang", new_x="LMARGIN", new_y="NEXT")
    _zeile(pdf, "Datei:", name, 22)
    pdf.ln(3)
    pdf.multi_cell(0, 6, grund, align="L")
    return bytes(pdf.output())


def bildseite(inhalt: bytes) -> bytes:
    """Ein Bild auf einer eigenen A4-Seite, richtig herum gedreht."""
    with Image.open(io.BytesIO(inhalt)) as roh:
        bild = ImageOps.exif_transpose(roh)
        if bild.mode in ("RGBA", "LA", "P"):
            bild = bild.convert("RGBA")
            grund = Image.new("RGB", bild.size, "white")
            grund.paste(bild, mask=bild.getchannel("A"))
            bild = grund
        bild = bild.convert("RGB")
    bild.thumbnail((2600, 2600))
    quer = bild.width > bild.height
    pdf = FPDF(format="A4", orientation="L" if quer else "P")
    pdf.add_page()
    pdf.image(bild, x=10, y=10, w=pdf.w - 20, h=pdf.h - 20, keep_aspect_ratio=True)
    return bytes(pdf.output())


def _posten(pdf: FPDF, posten: list[tuple[str, str]], summe) -> None:
    """Die Einzelbeträge untereinander, Beträge rechtsbündig, darunter die Summe."""
    pdf.ln(4)
    pdf.set_font("Text", "B", 12)
    pdf.cell(0, 8, "Einzelbeträge", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Text", "", 10.5)
    breite = pdf.w - pdf.l_margin - pdf.r_margin
    for name, betrag in posten:
        text = _druckbar(pruefung.einzeilig(name)) or "–"
        while len(text) > 3 and pdf.get_string_width(text) > breite - 40:
            text = text[:-2].rstrip() + "…"
        pdf.cell(breite - 35, 6.5, text)
        pdf.cell(35, 6.5, f"{betrag} EUR" if betrag else "–", align="R", new_x="LMARGIN", new_y="NEXT")
    pdf.line(pdf.l_margin, pdf.get_y() + 1, pdf.l_margin + breite, pdf.get_y() + 1)
    pdf.ln(2.5)
    pdf.set_font("Text", "B", 10.5)
    pdf.cell(breite - 35, 6.5, "Summe")
    pdf.cell(35, 6.5, f"{pruefung.betrag_lesbar(summe)} EUR", align="R", new_x="LMARGIN", new_y="NEXT")


def ueberweisungsseite(z: girocode.Zahlung, nummer: int | None, posten: list[tuple[str, str]] | None = None,
                       code: bytes | None = None, iban_voll: bool = False) -> bytes:
    """posten: Einzelbeträge (Beleg, Betrag wie im Formular), stehen unter den Zahlungsdaten.

    Belege werden manchmal herausgegeben: kein GiroCode und die IBAN nur teilweise (Klaus, 22.12.2026). Den Code
    gibt es im Programm unter „Archiv“. Wer mag, stellt beides um (code: der GiroCode als PNG, Klaus, 23.12.2026)."""
    pdf = _neues_pdf()
    pdf.set_font("Text", "B", 16)
    pdf.cell(0, 12, "Überweisung", new_x="LMARGIN", new_y="NEXT")
    _zeile(pdf, "Empfänger:", z.name)
    _zeile(pdf, "IBAN:", pruefung.iban_lesbar(z.iban) if iban_voll else pruefung.iban_entwertet(z.iban))
    if z.bic:
        _zeile(pdf, "BIC:", z.bic)
    _zeile(pdf, "Betrag:", f"{pruefung.betrag_lesbar(z.betrag)} EUR")
    _zeile(pdf, "Zweck:", z.zweck)
    if nummer:
        _zeile(pdf, "Belegnummer:", f"{nummer:03d}")
    pdf.ln(4)
    pdf.set_font("Text", "", 9)
    if code:
        pdf.cell(0, 6, "GiroCode, zum Scannen mit der Banking-App:", new_x="LMARGIN", new_y="NEXT")
        pdf.image(io.BytesIO(code), w=50)
    else:
        pdf.cell(0, 6, f"GiroCode{'' if iban_voll else ' und vollständige IBAN'}: im Rechnungs-Assistenten unter „Archiv“.",
                 new_x="LMARGIN", new_y="NEXT")
    if posten:
        _posten(pdf, posten, z.betrag)
    return bytes(pdf.output())


def pdf_anhaengen(ziel: pypdf.PdfWriter, inhalt: bytes) -> None:
    leser = pypdf.PdfReader(io.BytesIO(inhalt))
    if leser.is_encrypted and not leser.decrypt(""):
        raise AblageFehler("verschlüsselt")
    if not leser.pages:
        raise AblageFehler("leer")
    ziel.append(leser, import_outline=False)


def beleg_pdf(mail: Mail, zahlung: girocode.Zahlung | None, nummer: int | None,
              posten: list[tuple[str, str]] | None = None,
              liegt: str = "Sie steckt nur in der Originalmail.", **seite) -> tuple[bytes, list[Anhang]]:
    """Baut die ganze PDF im Speicher. seite: code und iban_voll für ueberweisungsseite.

    Liefert auch die Anhänge, die nicht als Seiten hineinpassen: die gibt es nur in der Mail.
    """
    schreiber = pypdf.PdfWriter()
    pdf_anhaengen(schreiber, mailseiten(mail))
    extra: list[Anhang] = []
    for anhang in mail.anhaenge:
        grund = f"Diese Datei lässt sich nicht als PDF-Seite darstellen. {liegt}"
        try:
            if anhang.typ == "pdf":
                # Erst probeweise, damit eine kaputte PDF keine halben Seiten hinterlässt.
                probe = pypdf.PdfWriter()
                pdf_anhaengen(probe, anhang.inhalt)
                pdf_anhaengen(schreiber, anhang.inhalt)
                continue
            if anhang.typ == "bild":
                pdf_anhaengen(schreiber, bildseite(anhang.inhalt))
                continue
        except Exception:
            grund = f"Diese Datei ist beschädigt, verschlüsselt oder hat ein unbekanntes Format. {liegt}"
        extra.append(anhang)
        pdf_anhaengen(schreiber, hinweisseite(anhang.name, grund))
    if zahlung:
        pdf_anhaengen(schreiber, ueberweisungsseite(zahlung, nummer, posten, **seite))
    puffer = io.BytesIO()
    schreiber.write(puffer)
    return puffer.getvalue(), extra
