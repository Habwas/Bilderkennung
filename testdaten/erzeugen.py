"""Erzeugt erfundene Testdaten: Posteingang mit Index, Empfängerliste und Belegordner.

Aufruf aus dem Projektordner:  python -m testdaten.erzeugen
Alle Namen, IBANs und Beträge sind ausgedacht.
"""

from __future__ import annotations

import io
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from email.message import EmailMessage
from pathlib import Path

from fpdf import FPDF
from PIL import Image, ImageDraw, ImageFont

from rechnungsassistent import girocode


def test_iban(nummer: int) -> str:
    """Erfundene deutsche IBAN mit gültiger Prüfsumme (Bankleitzahl 99999999 gibt es nicht)."""
    konto = f"99999999{nummer:010d}"
    return f"DE{98 - int(konto + '131400') % 97:02d}{konto}"


BAECKEREI = test_iban(1001)
TECHNIK = test_iban(1002)
DRUCKEREI = test_iban(1003)
GESCHAEFT = test_iban(1004)
ERIKA = test_iban(2001)
MAX = test_iban(2002)
ERIKA_ANDERE = test_iban(2999)

SCHRIFT = r"C:\Windows\Fonts\arial.ttf"


def rechnung_pdf(zeilen: list[str], code: girocode.Zahlung | None = None) -> bytes:
    pdf = FPDF()
    pdf.add_font("Text", "", SCHRIFT)
    pdf.add_page()
    pdf.set_font("Text", "", 12)
    for zeile in zeilen:
        pdf.multi_cell(0, 8, zeile, new_x="LMARGIN", new_y="NEXT")
    if code:
        pdf.image(io.BytesIO(girocode.als_png(code)), w=45)
    return bytes(pdf.output())


def bon_bild(zeilen: list[str]) -> bytes:
    bild = Image.new("RGB", (700, 120 + 48 * len(zeilen)), "white")
    stift, schrift = ImageDraw.Draw(bild), ImageFont.truetype(SCHRIFT, 32)
    for i, zeile in enumerate(zeilen):
        stift.text((40, 50 + 48 * i), zeile, fill="black", font=schrift)
    puffer = io.BytesIO()
    bild.save(puffer, "JPEG", quality=88)
    return puffer.getvalue()


@dataclass
class Fall:
    kennung: str
    von: str
    betreff: str
    text: str
    anhaenge: list[tuple[str, str, bytes]] = field(default_factory=list)
    flags: int = 0x80  # offline vorhanden, ungelesen
    mbox_status: int = 0
    im_mbox: bool = True
    html: str = ""

    def als_mail(self, datum: datetime) -> bytes:
        m = EmailMessage()
        m["Message-ID"] = f"<{self.kennung}>"
        m["From"], m["To"], m["Subject"] = self.von, "Kasse <kasse@example.org>", self.betreff
        m["Date"] = datum
        m.set_content(self.text)
        if self.html:
            m.add_alternative(self.html, subtype="html")
        for name, typ, inhalt in self.anhaenge:
            haupt, unter = typ.split("/")
            m.add_attachment(inhalt, maintype=haupt, subtype=unter, filename=name)
        return m.as_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")


def faelle() -> list[Fall]:
    giro = girocode.Zahlung("Bäckerei Müller GmbH", BAECKEREI, Decimal("48.60"), "RE-2026-0815 KD 4711")
    rechnung1 = rechnung_pdf(
        ["Bäckerei Müller GmbH", "Rechnung RE-2026-0815", "Kundennummer 4711", "Brötchen Gemeindefest",
         "Endbetrag: 48,60 EUR", f"IBAN {BAECKEREI}"], giro)
    rechnung2 = rechnung_pdf(
        ["Tontechnik Beispiel KG", "Rechnung Nr. T-2026-77", "Kundennummer: 310", "Rechnungsdatum 10.12.2026",
         "Reparatur Mischpult", "Nettobetrag 1.000,00 EUR", "MwSt. 19 % 190,00 EUR",
         "Zu zahlender Endbetrag 1.190,00 EUR", f"Bitte überweisen an IBAN {TECHNIK}"])
    lang = "Rechnung 2026-5555 " + "Gemeindebriefe Sonderausgabe Advent " * 4
    rechnung7 = rechnung_pdf(
        ["Druckerei Schöndruck", lang, "Endbetrag: 210,00 EUR"],
        girocode.Zahlung("Druckerei Schöndruck", DRUCKEREI, Decimal("210.00"), lang.strip()[:140]))
    bon = bon_bild(["SUPERMARKT BEISPIEL", "Saft 6 x 1,50", "Kuchen 14,40", "SUMME EUR 23,40", "Datum 12.12.2026"])
    bon2 = bon_bild(["BAUMARKT MUSTER", "Schrauben 7,10", "SUMME EUR 7,10", "Datum 13.12.2026"])
    bon_iban = bon_bild(["BLUMENLADEN TEST", "Gesteck", "SUMME EUR 35,00", "Konto des Ladens:", GESCHAEFT])
    jpg, pdf = "image/jpeg", "application/pdf"
    erika, max_ = "Erika Mustermann <erika@example.org>", "Max Beispiel <max@example.org>"
    return [
        Fall("fall01@test", "Bäckerei Müller <info@baeckerei.example>", "Rechnung RE-2026-0815",
             "Guten Tag,\n\nanbei die Rechnung.\n", [("Rechnung.pdf", pdf, rechnung1)]),
        Fall("fall02@test", "Tontechnik <post@tontechnik.example>", "Ihre Rechnung T-2026-77",
             "Anbei unsere Rechnung.\nFrom hier an folgt nur noch Text.\n", [("T-2026-77.pdf", pdf, rechnung2)]),
        Fall("fall03@test", erika, "Auslagen Jugendabend",
             f"Hallo, ich habe Getränke gekauft. Meine IBAN: {ERIKA}\nViele Grüße, Erika\n", [("bon.jpg", jpg, bon)]),
        Fall("fall04@test", max_, "Zwei Bons", "Hallo, anbei zwei Bons zur Erstattung.\n",
             [("bon1.jpg", jpg, bon), ("bon2.jpg", jpg, bon2)]),
        Fall("fall05@test", erika, "Erstattung", f"Bitte diesmal auf {ERIKA_ANDERE} überweisen.\n",
             [("bon.jpg", jpg, bon)]),
        Fall("fall06@test", max_, "Blumen", "Anbei der Beleg vom Blumenladen.\n", [("beleg.jpg", jpg, bon_iban)]),
        Fall("fall07@test", "Druckerei <info@druckerei.example>", "Rechnung 2026-5555", "Anbei.\n",
             [("Rechnung.pdf", pdf, rechnung7)]),
        Fall("fall08@test", "Bäckerei Müller <info@baeckerei.example>", "Nochmal: Rechnung RE-2026-0815",
             "Anbei noch einmal die Rechnung.\n", [("Rechnung.pdf", pdf, rechnung1)]),
        Fall("fall11@test", "Café <cafe@example.org>", "Rechnung: Süßes/Salziges", "Rechnung über Süßes: 12,00 EUR\n"),
        Fall("fall12@test", "Verschoben <x@example.org>", "Gelöschte Mail", "Weg.\n", mbox_status=0x8, flags=0x88),
        Fall("fall13@test", "Gelesen <x@example.org>", "Schon gelesene Rechnung", "Alt.\n",
             [("Rechnung.pdf", pdf, rechnung1)], flags=0x81),
        Fall("fall14@test", "Newsletter <news@example.org>", "Angebote (nur heute) $$ im Dezember", "Werbung",
             html="<html><style>p{color:red}</style><p>Nur heute!<br>Alles billig.</p></html>"),
        Fall("fall16@test", "Nur Kopf <x@example.org>", "Nicht offline gespeichert", "", flags=0, im_mbox=False),
        Fall("fall17@test", "Firma <firma@example.org>", "Wichtig: neue Bankverbindung",
             "Bitte beachten Sie unsere neue Bankverbindung.\n"),
    ]


def _mork(text: str) -> str:
    aus = ""
    for b in text.encode("utf-8"):
        aus += "\\" + chr(b) if chr(b) in "\\)$" else chr(b) if 32 <= b < 127 else f"${b:02X}"
    return aus


def posteingang(ordner: Path, liste: list[Fall]) -> None:
    """Schreibt INBOX und INBOX.msf so, wie Thunderbird sie anlegt."""
    ordner.mkdir(parents=True)
    spalten = {"80": "ns:msg:db:row:scope:msgs:all", "81": "ns:msg:db:table:kind:msgs", "82": "subject",
               "83": "sender", "84": "message-id", "85": "flags", "86": "date", "87": "storeToken",
               "88": "offlineMsgSize"}
    mbox, werte, zeilen = b"", [], []
    beginn = datetime(2026, 12, 14, 9, 0, tzinfo=timezone.utc)
    for i, fall in enumerate(liste, start=1):
        datum, stelle = beginn + timedelta(hours=i), len(mbox)
        if fall.im_mbox:
            roh = fall.als_mail(datum)
            mbox += (f"From - {datum:%a %b %d %H:%M:%S %Y}\r\nX-Mozilla-Status: {fall.mbox_status:04x}\r\n"
                     "X-Mozilla-Status2: 00000000\r\n").encode() + roh + b"\r\n"
        a, b, c = (f"{0x100 + 3 * i + n:X}" for n in range(3))
        werte += [f"({a}={_mork(fall.betreff)})", f"({b}={_mork(fall.von)})", f"({c}={_mork(fall.kennung)})"]
        # Der Index entsteht zuerst mit "ungelesen", die Merker kommen unten als Änderung.
        zeilen.append(f"[{i:X}(^82^{a})(^83^{b})(^84^{c})(^85=80)(^86={int(datum.timestamp()):x})(^87={stelle})]")
    msf = '// <!-- <mdb:mork:z v="1.4"/> -->\n< <(a=c)> // (f=iso-8859-1)\n  '
    msf += "".join(f"({k}={v})" for k, v in spalten.items()) + ">\n"
    msf += "<" + "\n  ".join(werte) + ">\n"
    msf += "{1:^80 {(k^81:c)(s=9)} \n  " + "\n  ".join(zeilen) + "}\n"
    msf += "@$${1{@\n" + "".join(f"[{i:X}:^80(^85={f.flags:x})]\n" for i, f in enumerate(liste, 1)) + "@$$}1}@\n"
    # Eine abgebrochene Änderung darf nicht zählen.
    msf += "@$${2{@\n[1:^80(^85=81)]\n@$$}~abort~2}@\n"
    (ordner / "INBOX").write_bytes(mbox)
    (ordner / "INBOX.msf").write_bytes(msf.encode("ascii"))


def alles(ziel: Path) -> Path:
    """Legt alle Testdaten in einem neuen Ordner an und liefert die Freigabedatei."""
    ziel.mkdir(parents=True)  # bricht ab, wenn es den Ordner schon gibt
    posteingang(ziel / "profil" / "ImapMail" / "mail.example.org", faelle())
    for jahr, namen in {
        2025: ["411.251220.Rechnung.Tontechnik.Beispiel.Wartung.Anlage.pdf"],
        2026: ["001.260105.Rechnung.Stadtwerke.Strom.pdf",
               "002.260113.Erstattung.Auslagen.Max.Beispiel.Material.Deko.pdf",
               "180.261201.Rechnung.Bäckerei.Müller.Brötchen.Gemeindefest.pdf", "Thumbs.db", "Notizen.txt"],
    }.items():
        ordner = ziel / "Belege.Zahlungsverkehr" / str(jahr) / "Mit.Belegnummer"
        ordner.mkdir(parents=True)
        for name in namen:
            (ordner / name).write_bytes(b"Platzhalter")
    daten = ziel / "daten"
    daten.mkdir()
    (daten / "empfaenger.csv").write_text(
        f"name;iban;bic\nErika Mustermann;{ERIKA};\nMax Beispiel;{MAX};\n", encoding="utf-8")
    vorlage = (Path(__file__).parent.parent / "freigabe.beispiel.ini").read_text(encoding="utf-8")
    datei = ziel / "freigabe.ini"
    datei.write_text(vorlage.replace("testdaten\\ausgabe", str(ziel.resolve())), encoding="utf-8")
    # Ohne gemeinsamen Ordner auf der NAS: die Tests dazu richten ihn selbst ein
    (daten / "einrichtung.json").write_text('{"gemeinsam": ""}', encoding="utf-8")
    return datei


if __name__ == "__main__":
    ziel = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent / "ausgabe"
    try:
        print(f"Testdaten angelegt, Freigabedatei: {alles(ziel)}")
    except FileExistsError:
        sys.exit(f"{ziel} gibt es schon. Bitte einen anderen Ordner angeben oder den alten selbst löschen.")
