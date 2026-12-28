"""GiroCode (EPC-QR-Code nach EPC069-12) erzeugen, finden und lesen."""

from __future__ import annotations

import io
from dataclasses import dataclass
from decimal import Decimal

import segno
import zxingcpp
from PIL import Image

from . import pruefung

MAX_BYTE = 331
_ZEICHENSATZ = {
    "1": "utf-8", "2": "iso-8859-1", "3": "iso-8859-2", "4": "iso-8859-4",
    "5": "iso-8859-5", "6": "iso-8859-7", "7": "iso-8859-10", "8": "iso-8859-15",
}


@dataclass(frozen=True)
class Zahlung:
    name: str
    iban: str
    betrag: Decimal | None
    zweck: str
    bic: str = ""


def inhalt(z: Zahlung) -> str:
    """Text des GiroCodes. Ungültige Daten ergeben einen ValueError."""
    iban, bic = pruefung.iban_kompakt(z.iban), pruefung.iban_kompakt(z.bic)
    name, zweck = pruefung.einzeilig(z.name), pruefung.einzeilig(z.zweck)
    probleme = pruefung.fehler(name, iban, bic, z.betrag, zweck)
    if probleme:
        raise ValueError(" ".join(probleme))
    text = "\n".join(
        ["BCD", "002", "1", "SCT", bic, name, iban, f"EUR{z.betrag:.2f}", "", "", zweck]
    )
    if len(text.encode("utf-8")) > MAX_BYTE:
        raise ValueError("Name und Verwendungszweck sind zusammen zu lang für einen GiroCode.")
    return text


def als_png(z: Zahlung, scale: int = 10) -> bytes:
    """Erzeugt den Code und liest ihn zur Kontrolle sofort wieder ein."""
    text = inhalt(z)
    code = segno.make(text, error="m", encoding="utf-8", micro=False, boost_error=False)
    puffer = io.BytesIO()
    code.save(puffer, kind="png", scale=scale, border=4)
    png = puffer.getvalue()
    erwartet = lesen(text.encode("utf-8"))
    with Image.open(io.BytesIO(png)) as bild:
        if erwartet is None or suchen(bild) != [erwartet]:
            raise ValueError("Der GiroCode ließ sich zur Kontrolle nicht wieder einlesen.")
    return png


def lesen(roh: bytes) -> Zahlung | None:
    """Deutet den Inhalt eines QR-Codes, None wenn es kein GiroCode ist."""
    kopf = roh.replace(b"\r\n", b"\n").split(b"\n")
    if len(kopf) < 7 or kopf[0].strip() != b"BCD" or kopf[3].strip() != b"SCT":
        return None
    satz = _ZEICHENSATZ.get(kopf[2].strip().decode("latin-1"), "utf-8")
    try:
        zeilen = [z.decode(satz).strip() for z in kopf]
    except UnicodeDecodeError:
        zeilen = [z.decode("latin-1").strip() for z in kopf]
    zeilen += [""] * (12 - len(zeilen))
    betrag = zeilen[7]
    return Zahlung(
        name=zeilen[5],
        iban=pruefung.iban_kompakt(zeilen[6]),
        betrag=pruefung.betrag_mit_punkt(betrag[3:]) if betrag.startswith("EUR") else None,
        zweck=zeilen[10] or zeilen[9],
        bic=zeilen[4],
    )


def suchen(bild: Image.Image) -> list[Zahlung]:
    """Alle verschiedenen GiroCodes auf einem Bild."""
    gefunden: list[Zahlung] = []
    for code in zxingcpp.read_barcodes(bild.convert("RGB"), formats=zxingcpp.BarcodeFormat.QRCode):
        z = lesen(bytes(code.bytes))
        if z and z not in gefunden:
            gefunden.append(z)
    return gefunden
