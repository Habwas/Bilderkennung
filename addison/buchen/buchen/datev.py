"""Buchungsstapel im DATEV-Format (EXTF 700, Buchungsstapel Fassung 13), ein Stapel je Monat."""

from __future__ import annotations

import calendar
import re
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from .kontieren import Kontenplan
from .lesen import tag

_PAARE = lambda name, n: [f"{name} - {t} {i}" for i in range(1, n + 1) for t in ("Art", "Inhalt")]
SPALTEN = ["Umsatz (ohne Soll/Haben-Kz)", "Soll/Haben-Kennzeichen", "WKZ Umsatz", "Kurs", "Basisumsatz", "WKZ Basisumsatz", "Konto",
           "Gegenkonto (ohne BU-Schlüssel)", "BU-Schlüssel", "Belegdatum", "Belegfeld 1", "Belegfeld 2", "Skonto", "Buchungstext", "Postensperre",
           "Diverse Adressnummer", "Geschäftspartnerbank", "Sachverhalt", "Zinssperre", "Beleglink", *_PAARE("Beleginfo", 8),
           "KOST1 - Kostenstelle", "KOST2 - Kostenstelle", "Kost-Menge", "EU-Land u. UStID", "EU-Steuersatz", "Abw. Versteuerungsart",
           "Sachverhalt L+L", "Funktionsergänzung L+L", "BU 49 Hauptfunktionstyp", "BU 49 Hauptfunktionsnummer", "BU 49 Funktionsergänzung",
           *_PAARE("Zusatzinformation", 20), "Stück", "Gewicht", "Zahlweise", "Forderungsart", "Veranlagungsjahr", "Zugeordnete Fälligkeit",
           "Skontotyp", "Auftragsnummer", "Buchungstyp", "USt-Schlüssel (Anzahlungen)", "EU-Mitgliedstaat (Anzahlungen)",
           "Sachverhalt L+L (Anzahlungen)", "EU-Steuersatz (Anzahlungen)", "Erlöskonto (Anzahlungen)", "Herkunft-Kz", "Leerfeld", "KOST-Datum",
           "SEPA-Mandatsreferenz", "Skontosperre", "Gesellschaftername", "Beteiligtennummer", "Identifikationsnummer", "Zeichnernummer",
           "Postensperre bis", "Bezeichnung SoBil-Sachverhalt", "Kennzeichen SoBil-Buchung", "Festschreibung", "Leistungsdatum",
           "Datum Zuord. Steuerperiode", "Fälligkeit", "Generalumkehr (GU)", "Steuersatz", "Land", "Abrechnungsreferenz", "BVV-Position",
           "EU-Mitgliedstaat u. UStID (Ursprung)", "EU-Steuersatz (Ursprung)", "Abw. Skontokonto"]


def _text(wert: str, laenge: int) -> str:
    wert = "".join(c if c.isprintable() else " " for c in wert)
    return '"' + " ".join(wert.encode("cp1252", "ignore").decode("cp1252").split())[:laenge].replace('"', '""') + '"'


def belegfeld(nummer: str) -> str:
    return re.sub(r"[^A-Za-z0-9$&%*+\-/]", "", nummer)[:36]


def buchungen(v: dict, plan: Kontenplan) -> list[dict]:
    """Die Buchungssätze eines geprüften Vorschlags."""
    verkauf = v["art"] == "ausgangsrechnung"
    saetze = []
    for z in v["zeilen"]:
        bu, fehler = plan.schluessel(z["konto"], Decimal(z["satz"]), verkauf)
        if fehler:
            raise ValueError(fehler)
        konto, gegen = (v["gegenkonto"], z["konto"]) if verkauf else (z["konto"], v["gegenkonto"])
        betrag, satz = Decimal(z["betrag"]), Decimal(z["satz"])
        saetze.append({"betrag": betrag, "sh": "H" if v["art"] == "eingangsgutschrift" else "S", "konto": konto, "gegenkonto": gegen, "bu": bu,
                       "datum": tag(v["datum"]), "beleg": belegfeld(v["nummer"]), "text": v["text"],
                       "steuer": (betrag - betrag / (1 + satz / 100)).quantize(Decimal("0.01"))})
    return saetze


def schreiben(ziel: Path, saetze: list[dict], plan: Kontenplan, mandant: int, berater: int, name: str, jetzt: datetime | None = None) -> None:
    monat = {(s["datum"].year, s["datum"].month) for s in saetze}
    if len(monat) != 1:
        raise ValueError("Ein Stapel darf nur einen Monat enthalten.")
    j, m = monat.pop()
    stellen = max(4, *(len(k["nr"].lstrip("0")) for k in plan.sach))
    jetzt = jetzt or datetime.now()
    kopf = ['"EXTF"', "700", "21", '"Buchungsstapel"', "13", jetzt.strftime("%Y%m%d%H%M%S") + "000", "", '"RE"', '""', '""', str(berater), str(mandant),
            f"{plan.beginn:%Y%m%d}", str(stellen), f"{j}{m:02}01", f"{j}{m:02}{calendar.monthrange(j, m)[1]}", _text(name, 30), '""', "1", "0", "0", '"EUR"',
            "", '""', "", "", '""', "", "", '""', '""']
    zeilen = [";".join(kopf), ";".join(SPALTEN)]
    for s in saetze:
        f = [""] * len(SPALTEN)
        f[0], f[1], f[2] = f"{s['betrag']:.2f}".replace(".", ","), f'"{s["sh"]}"', '"EUR"'
        f[6], f[7], f[8], f[9] = s["konto"], s["gegenkonto"], f'"{s["bu"]}"', f"{s['datum']:%d%m}"
        f[10], f[13] = _text(s["beleg"], 36), _text(s["text"], 60)
        f[113] = "0"  # nicht festschreiben
        zeilen.append(";".join(f))
    ziel.parent.mkdir(parents=True, exist_ok=True)
    with ziel.open("x", encoding="cp1252", newline="") as d:  # nie eine vorhandene Datei überschreiben
        d.write("\r\n".join(zeilen) + "\r\n")


def abgleich(saetze: list[dict], stapel: list[dict]) -> list[str]:
    """Vergleicht, was gebucht werden sollte, mit dem, was ADDISON im Stapel zeigt."""
    if not stapel:
        return ["Der Stapel ließ sich nicht zur Kontrolle lesen. Bitte in ADDISON ansehen."]
    ohne_null = lambda nr: nr.lstrip("0")
    rest, meldungen = list(stapel), []
    for s in saetze:
        soll = {ohne_null(s["konto"]), ohne_null(s["gegenkonto"])}
        passt = [x for x in rest if {ohne_null(x["konto"]), ohne_null(x["gegenkonto"])} == soll and x["beleg"].strip() == s["beleg"]
                 and abs(Decimal(x["betrag"] or 0)) in (s["betrag"], s["betrag"] - s["steuer"])]
        if not passt:
            meldungen.append(f"Beleg {s['beleg'] or '(ohne Nummer)'} über {s['betrag']} steht so nicht im Stapel")
            continue
        rest.remove(passt[0])
        if abs(abs(Decimal(passt[0]["steuer"] or 0)) - s["steuer"]) > Decimal("0.02"):
            meldungen.append(f"Beleg {s['beleg'] or '(ohne Nummer)'}: Steuer {passt[0]['steuer']} statt {s['steuer']}")
    return meldungen
