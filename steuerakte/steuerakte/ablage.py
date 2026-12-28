"""Dateinamen bilden und umbenannte Kopien ablegen. Die Originale werden nie verändert."""

from __future__ import annotations

import csv
import hashlib
import os
import re
from datetime import datetime
from pathlib import Path

from . import kategorien
from .erkennen import Vorschlag

DATUM = "%y.%m.%d"  # 5. April 2023 -> 23.04.05
PRUEFEN = "_Bitte prüfen"
KUERZEL = {"deutsches rotes kreuz": "DRK", "deutsche rentenversicherung": "DRV", "arbeiterwohlfahrt": "AWO",
           "technische krankenkasse": "TK", "technischer überwachungsverein": "TÜV",
           "allgemeine ortskrankenkasse": "AOK", "ing-diba": "ING", "deutsche kreditbank": "DKB", "landesbausparkasse": "LBS",
           "allgemeiner deutscher automobil": "ADAC", "vereinigte lohnsteuerhilfe": "VLH"}  # hier weitere ergänzen
_RECHTSFORM = re.compile(r"(?i)[\s,]+(?:gemeinnützige\s+)?(?:g?gmbh(?:\s*&\s*co\.?\s*kg)?|e\.\s*v\.?|ev|ag|kg|ohg|gbr|ug|se|eg|mbh)\s*$")
# Gleiches soll immer gleich heißen; hier weitere ergänzen
ARTEN = {"zuwendungsbestätigung": "Spendenbescheinigung", "spendenquittung": "Spendenbescheinigung", "spendenbestätigung": "Spendenbescheinigung"}
_ANHANG = re.compile(r"(?i)^(\w{6,}?)s?(?:bescheinigung|bestätigung)$")
# Vorspann ohne Aussage: „Mitteilung über Rentenleistung“ -> „Rentenleistung“
_VORSPANN = re.compile(r"(?i)^(?:(?:ausdruck|mitteilung|bescheinigung|bestätigung|schreiben|information|nachweis|kopie|elektronische[rn]?|jährliche[rn]?)\s+"
                       r"(?:(?:über|zu[rm]?|für|von|der|des|die|das|ihre[rn]?|gezahlte[rn]?)\s+)*)+(?=\w{4})")
# Art des Betriebs vor dem Namen: „Zahnarztpraxis Dr. Weber“ -> „Dr. Weber“
_BETRIEB = re.compile(r"(?i)^(?:\w*(?:praxis|betrieb|meister|werkstatt|kanzlei|verwaltung)|fa\.|firma|praxis für \w+)\s+(?=\S*\w{2})")
_RESERVIERT = {"con", "prn", "aux", "nul", *(f"{n}{i}" for n in ("com", "lpt") for i in range(1, 10))}


def sauber(text: str, laenge: int = 100) -> str:
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", text or "")
    text = " ".join(text.split())[:laenge].strip(" .")
    return f"{text}_" if text.split(".")[0].lower() in _RESERVIERT else text


def kurz(absender: str) -> str:
    """„Deutsches Rotes Kreuz e.V.“ -> „DRK“, „Malerbetrieb Schmidt GmbH“ -> „Malerbetrieb Schmidt“."""
    for lang, kuerzel in KUERZEL.items():
        if lang in absender.lower():
            return kuerzel
    name = _RECHTSFORM.sub("", absender.split(",")[0]).strip() or absender
    return _kuerzen(_BETRIEB.sub("", name), 28)


def _kuerzen(text: str, laenge: int) -> str:
    """Kürzt nur an Wortgrenzen und lässt kein „und“ oder „für“ am Ende stehen."""
    if len(text) <= laenge:
        return text
    worte = text[: laenge + 1].rsplit(" ", 1)[0].split() if " " in text[: laenge + 1] else [text.split()[0]]
    while len(worte) > 1 and worte[-1].lower() in ("und", "für", "der", "die", "das", "des", "von", "zur", "zum", "im", "in", "&", "-"):
        worte.pop()
    return " ".join(worte)


def dateiname(v: Vorschlag) -> str:
    """„Spendenbescheinigung DRK 23.04.05“, ohne Endung. Fehlt das Datum, steht das Steuerjahr da."""
    if not v.art:
        return sauber(v.datei.stem) or "Dokument"
    art = _VORSPANN.sub("", v.art)
    art = ARTEN.get(art.lower(), art)
    if len(art) > 24:  # „Krankenversicherungsbescheinigung“ -> „Krankenversicherung“
        art = _ANHANG.sub(r"\1", art)
    art = _kuerzen(art[:1].upper() + art[1:], 32)
    # Was die Art schon sagt, steht nicht noch einmal im Absender
    absender = " ".join(w for w in kurz(v.absender).split() if w.lower() not in re.split(r"[\s-]+", art.lower()))
    absender = "" if absender.lower() in art.lower() else absender
    return sauber(" ".join(t for t in (art, absender, v.datum.strftime(DATUM) if v.datum else v.jahr) if t))


def zielordner(v: Vorschlag) -> tuple[str, ...]:
    k = kategorien.NACH_SCHLUESSEL.get(v.kategorie)
    if not k or (k.je in ("kind", "konto", "objekt") and not v.wer):
        return (PRUEFEN,)
    return kategorien.pfad(k, v.wer)


def pruefsumme(datei: Path) -> str:
    return hashlib.sha256(datei.read_bytes()).hexdigest()


def doppelte(dateien: list[Path]) -> dict[Path, Path]:
    """Inhaltlich gleiche Dateien: {Wiederholung: erste Datei}."""
    erste: dict[str, Path] = {}
    ergebnis = {}
    for d in dateien:
        vorher = erste.setdefault(pruefsumme(d), d)
        if vorher != d:
            ergebnis[d] = vorher
    return ergebnis


def ablegen(datei: Path, name: str, ordner: tuple[str, ...], ziel: Path) -> Path:
    """Kopiert, überschreibt nie: Gibt es den Namen schon, kommt „ (2)“ dahinter."""
    wohin = ziel.joinpath(*(sauber(t, 80) for t in ordner))
    wohin.mkdir(parents=True, exist_ok=True)
    inhalt, stamm = datei.read_bytes(), sauber(name) or "Dokument"
    for i in range(1, 1000):
        pfad = wohin / f"{stamm}{f' ({i})' if i > 1 else ''}{datei.suffix.lower()}"
        try:
            with pfad.open("xb") as f:
                f.write(inhalt)
        except FileExistsError:
            if pfad.read_bytes() == inhalt:
                return pfad  # schon abgelegt, z. B. nach einem zweiten Lauf
            continue
        zeit = datei.stat()
        os.utime(pfad, (zeit.st_atime, zeit.st_mtime))
        return pfad
    raise OSError("Zu viele Dateien mit demselben Namen.")


def protokoll(ziel: Path, zeilen: list[tuple[str, str, str]]) -> Path:
    """Was wohin kam, als CSV für Excel: Originalname, neuer Ort, Hinweise."""
    datei = ziel / f"Protokoll {datetime.now():%Y-%m-%d %H%M%S}.csv"
    with datei.open("x", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(("Original", "Abgelegt unter", "Hinweise"))
        # Ein führendes = + - @ würde Excel als Formel ausführen; die Namen stammen von Mandanten.
        w.writerows([f"'{t}" if t[:1] in ("=", "+", "-", "@") else t for t in z] for z in zeilen)
    return datei
