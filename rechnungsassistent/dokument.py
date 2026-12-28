"""Der eigene Scan-Ordner (Klaus, 23.12.2026): was ist das für ein Papier, und muss es noch bezahlt werden?

Dort liegt alles durcheinander: Rechnungen, Ankündigungen von Abbuchungen, Bescheide, Einkaufsbelege. Die KI ordnet die
Abschrift ein, das Programm prüft ihre Antwort am Text. Im Zweifel fragt es, ob noch zu bezahlen ist.
"""

from __future__ import annotations

import re
from datetime import date

from . import auswertung, pruefung, scans

ORDNER = 0  # steht bei Mail.scan statt des Jahres: der Scan liegt im Scan-Ordner, nicht im Belegordner
SORTEN = {"bezahlt": "Schon bezahlt", "abbuchung": "Wird abgebucht", "dokument": "Dokument"}  # alles ohne Überweisung

_ZAHLEN = re.compile(r"(?i)zahlbar|(?:bitte|zu)\s+(?:\S+\s+){0,6}?überweisen|überweisen\s+sie|zahlungsziel|zahlungserinnerung|\bmahnung\b|"
                     r"offene[rn]?\s+(?:betrag|posten|forderung)|zahlen\s+sie|fällig\s+(?:am|bis|zum)|zahlungsfrist")
_BEZAHLT = re.compile(r"(?i)bezahlt|dankend\s+erhalten|betrag\s+erhalten|beglichen|girocard|kartenzahlung|kreditkarte|maestro|"
                      r"mastercard|\bvisa\b|\bpaypal\b|\bbar\b|gegeben|r[üu]ckgeld|ec-?cash")
_EINZUG = re.compile(r"(?i)lastschrift|abbuch|abgebucht|einzug|eingezogen|einziehen|sepa-?\s?mandat|mandatsreferenz")


def _wort_im_text(name: str, text: str) -> bool:
    """Steht mindestens ein kennzeichnendes Wort des Absenders wirklich auf dem Papier?"""
    eng = pruefung.normalisiert(text).replace(" ", "")
    return any(w in eng for w in pruefung.normalisiert(name).split() if len(w) >= 3 and w not in ("gmbh", "der", "die", "und"))


def deuten(antwort: dict | None, text: str, kassenzettel: bool, heute: date) -> dict:
    """{"sorte", "absender", "stichwort", "datum", "faellig", "betrag"}. sorte: "zu_bezahlen", eine aus SORTEN oder
    "unklar". Was nicht im Text steht, bleibt leer."""
    a = {n: pruefung.einzeilig(str((antwort or {}).get(n) or "")) for n in ("sorte", "absender", "stichwort", "datum", "faellig", "betrag")}
    sorte = a["sorte"] if a["sorte"] in ("zu_bezahlen", *SORTEN) else "unklar"
    zahlen, einzug = bool(_ZAHLEN.search(text)), bool(auswertung.lastschrift(text))
    bezahlt = kassenzettel or bool(_BEZAHLT.search(text))
    if einzug and sorte != "bezahlt":
        sorte = "abbuchung"
    elif sorte == "abbuchung" and not _EINZUG.search(text) or sorte == "bezahlt" and (not bezahlt or zahlen and not kassenzettel) or sorte == "dokument" and zahlen:
        sorte = "unklar"
    tage = {n: t for n in ("datum", "faellig") if (t := scans.datum_lesen(a[n])) and scans._tag_im_text(t, text)}
    if tage.get("datum") and tage["datum"] > heute:
        del tage["datum"]
    betrag = pruefung.betrag_lesen(a["betrag"])
    return {"sorte": sorte, "absender": a["absender"] if _wort_im_text(a["absender"], text) else "",
            "stichwort": pruefung.ohne_sonderzeichen(a["stichwort"])[:60], "datum": tage.get("datum"), "faellig": tage.get("faellig"),
            "betrag": betrag if betrag in scans.betraege_im_text(text) else None}
