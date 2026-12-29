"""Dateinamen bilden und umbenannte Kopien ablegen. Die Originale werden nie verändert."""

from __future__ import annotations

import csv
import hashlib
import os
import re
from datetime import datetime
from pathlib import Path

from . import kategorien
from .erkennen import ANDERE, EXCEL, LAEDEN, Vorschlag, normal

DATUM = "%y.%m.%d"  # 5. April 2023 -> 23.04.05
PRUEFEN = "_Bitte prüfen"
KUERZEL = {"deutsches rotes kreuz": "DRK", "deutsche rentenversicherung": "DRV", "arbeiterwohlfahrt": "AWO",
           "technische krankenkasse": "TK", "technischer überwachungsverein": "TÜV",
           "allgemeine ortskrankenkasse": "AOK", "ing-diba": "ING", "deutsche kreditbank": "DKB", "landesbausparkasse": "LBS",
           "allgemeiner deutscher automobil": "ADAC", "vereinigte lohnsteuerhilfe": "VLH"}  # hier weitere ergänzen
_RECHTSFORM = re.compile(r"(?i)[\s,]+(?:gemeinnützige\s+)?(?:g?gmbh(?:\s*&\s*co\.?\s*kg)?|e\.\s*v\.?|ev|ag|kg|ohg|gbr|ug|se|eg|mbh)\s*$")
# Gleiches soll immer gleich heißen; hier weitere ergänzen
ARTEN = {"jahressteuerbescheinigung": "Steuerbescheinigung", "zuwendungsbestätigung": "Spendenbescheinigung", "spendenquittung": "Spendenbescheinigung", "spendenbestätigung": "Spendenbescheinigung"}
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


_NICHTSSAGEND = re.compile(r"(?i)img|image|scans?|gescannt|dokumente?|document|doc|datei|file|fotos?|photo|bild|pic|picture|neue?s?|new|unbenannt|untitled|whatsapp|screenshot|"
                           r"pdf|jpe?g|png|kopie|copy|seite|page|dsc|pxl|camscanner|adobe|test|sonstiges|unterlagen?|anhang|upload|download|at|um|uhr|von|vom|der|die|das|und|nr")
_ALLGEMEIN = re.compile(r"(?i)rechnung(?:en)?|belege?|bescheinigung|bestätigung|bestaetigung|quittung|bon|kassen(?:zettel|bon|beleg)|mitteilung|schreiben|brief|nachweis|vertrag|bescheid|"
                        r"auszug|steuer|finanzamt|januar|februar|maerz|april|mai|juni|juli|august|september|oktober|november|dezember")


def laden(absender: str) -> str:
    for wort in re.findall(r"\w+", absender.lower().replace("media markt", "mediamarkt")):
        if wort in LAEDEN:
            return LAEDEN[wort]
    return kurz(absender) if absender else ""


def ohne_endung(name: str) -> str:
    return re.sub(r"(?i)\.(pdf|jpe?g|png|tiff?|bmp|webp|heic|xls[xmb]?|xltx?|ods|csv|docx?|txt)$", "", name.strip())


def nur_zahlen(name: str) -> bool:
    return not re.search(r"[^\W\d_]{2}", name)


def sinnvoll(bisher: str, v: Vorschlag) -> bool:
    """Sagt der bisherige Name schon, was es ist? „Rechnung Maler Schmidt“ ja, „IMG_0815“ und „Rechnung 12“ nein.

    Mindestens ein aussagekräftiges Wort muss auch im Beleg vorkommen, sonst könnte der Name zu etwas anderem gehören.
    """
    worte = [w for w in re.findall(r"[a-z]+", normal(ohne_endung(bisher).replace("_", " "))) if len(w) >= 2 and not _NICHTSSAGEND.fullmatch(w)]
    eigene = [w for w in worte if len(w) >= 3 and not _ALLGEMEIN.fullmatch(w) or w in {k.lower() for k in KUERZEL.values()} | set(LAEDEN)]
    beleg = v.worte | set(normal(f"{v.art} {v.absender} {kurz(v.absender) if v.absender else ''}").split())
    if not any(w in beleg for w in eigene):
        return False
    return len(worte) >= 2 or bool(re.search(r"(?:bescheinigung|rechnung|bescheid|vertrag|versicherung|abrechnung|beitraege|nachweis|auszug)$", eigene[0]))


# Was Handy und Scanner in den Namen schreiben, samt Nummer: „IMG_0815“, „Scan (3)“
_TECHNIK = re.compile(r"(?i)(?<![^\W_])(?:img|image|scan|dsc|pxl|whatsapp|screenshot|camscanner|foto|unbenannt|kopie|copy)(?![^\W\d_])[\W_]*(?:\d{1,8}(?![\d.])[\W_]*)*")
# Steht das schon im Namen eines Kassenzettels, bleibt der Name genau so
_LASSEN = re.compile(r"(?i)rechnung|quittung|invoice|receipt|(?<![^\W_])rg(?![^\W\d_])")
_BELEGWORT = re.compile(r"(?i)zettel|bon\b|beleg|quittung|rechnung")


def bon_name(alt: str, v: Vorschlag) -> str:
    """Hat jemand den Kassenzettel schon benannt, bleibt der Sinn: „fachbuch_steuer (1)“ -> „Kassenzettel Fachbuch steuer Lesewelt“.

    Die Wörter müssen nicht auf dem Zettel stehen, dort heißt der Artikel oft anders. Leer, wenn der Name nichts sagt oder einen anderen Laden nennt.
    """
    name = _TECHNIK.sub(" ", re.sub(r"\s*\(\d+\)\s*$", "", alt).replace("_", " "))
    name = " ".join(name.split()).strip(" -,")
    worte = [normal(w) for w in re.findall(r"[^\W\d_]+", " ".join(w for w in re.split(r"[\s-]+", name) if not re.search(r"\d[^\W\d_]|[^\W\d_]\d.*[^\W\d_]", w)))]
    eigene = [w for w in worte if w in LAEDEN or len(w) >= 3 and re.search(r"[aeiouy]", w) and not _NICHTSSAGEND.fullmatch(w) and not _ALLGEMEIN.fullmatch(w)]
    if not eigene:
        return ""
    sicher = v.absender and not any(h.startswith("Absender") for h in v.hinweise)
    geschaeft = laden(v.absender) if sicher else ""
    genannt = {LAEDEN[w] for w in worte if w in LAEDEN}
    if geschaeft in LAEDEN.values() and genannt and geschaeft not in genannt:
        return ""
    name = name[:1].upper() + name[1:]
    if not _BELEGWORT.search(name):
        name = f"Kassenzettel {name}"
    if geschaeft and not genannt and not set(normal(geschaeft).split()) & set(worte):
        name = f"{name} {geschaeft}"
    return sauber(name)


# „Abrechnung“ und „Berechnung“ sind etwas anderes
_RECHNUNG = re.compile(r"(?i)(?<!ab)(?<!be)rechnung")


def dateiname(v: Vorschlag, bisher: str = "") -> str:
    """Wie _dateiname. Stand im bisherigen Namen schon „Rechnung“, steht es auch im neuen."""
    neu, alt = _dateiname(v, bisher), ohne_endung(bisher or v.datei.name)
    if not _RECHNUNG.search(alt) or _RECHNUNG.search(neu):
        return neu
    erstes, _, rest = neu.partition(" ")
    # „Beleg Weber“ -> „Rechnung Weber“, aber „Zahnreinigung Weber“ -> „Rechnung Zahnreinigung Weber“
    return sauber(f"Rechnung {rest if rest and _ALLGEMEIN.fullmatch(normal(erstes)) else neu}")


def _dateiname(v: Vorschlag, bisher: str = "") -> str:
    """„Spendenbescheinigung DRK 23.04.05“, ohne Endung. Fehlt das Datum, steht das Steuerjahr da.

    bisher: der jetzige Name. Ist er schon sinnvoll, bleibt er. Nie kommt ein Name nur aus Zahlen heraus.
    """
    bisher = bisher or v.datei.name
    if v.bleibt or {Path(bisher).suffix.lower(), v.datei.suffix.lower()} & (EXCEL | ANDERE):
        return ohne_endung(bisher)
    alt = sauber(ohne_endung(bisher))
    if v.kassenzettel and _LASSEN.search(alt):
        return alt
    if v.kassenzettel:
        return bon_name(alt, v) or sauber(f"Kassenzettel {laden(v.absender)}")
    if v.art and sinnvoll(alt, v):
        return alt
    if not v.art:
        return sauber(f"Dokument {kurz(v.absender) if v.absender else ''} {alt}") if nur_zahlen(alt) else alt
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
