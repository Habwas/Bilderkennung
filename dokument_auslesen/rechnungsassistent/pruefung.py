"""Prüfungen und Textregeln für Zahlungsdaten."""

from __future__ import annotations

import re
import unicodedata
from decimal import Decimal, InvalidOperation

from stdnum import iban as _iban

MAX_NAME = 70
MAX_ZWECK = 140

_IBAN_IM_TEXT = re.compile(r"\b[A-Z]{2}[ \xa0]?\d{2}(?:[ \xa0]?[A-Z0-9]){11,30}\b")
_VERDAECHTIG = re.compile(
    r"(neue|geänderte|aktualisierte|andere)[nrs]?\s+(bankverbindung|kontoverbindung|bankdaten|iban|kontonummer|konto)\b"
    r"|(bankverbindung|kontoverbindung|bankdaten|iban|kontonummer)\s+(\w+\s+){0,4}(geändert|gewechselt|aktualisiert)"
    r"|(new|changed|updated)\s+(bank|account)\s+(details|account|information)",
    re.I,
)


def iban_kompakt(text: str) -> str:
    return re.sub(r"[\s\-.]", "", text or "").upper()


def iban_gueltig(text: str) -> bool:
    return bool(text) and _iban.is_valid(iban_kompakt(text))


def iban_lesbar(text: str) -> str:
    kompakt = iban_kompakt(text)
    return " ".join(kompakt[i:i + 4] for i in range(0, len(kompakt), 4))


def iban_entwertet(text: str) -> str:
    """Für Papier, das herausgegeben wird: die letzten 6 Stellen unkenntlich („DE12 3456 7890 1234 XXXX XX“)."""
    kompakt = iban_kompakt(text)
    return iban_lesbar(kompakt[:-6] + "X" * 6) if len(kompakt) >= 12 else "…"


def iban_gekuerzt(text: str) -> str:
    kompakt = iban_kompakt(text)
    return f"{kompakt[:4]} … {kompakt[-4:]}" if len(kompakt) >= 12 else "…"


def ibans_im_text(text: str) -> list[str]:
    """Alle IBANs mit gültiger Prüfsumme, in der Reihenfolge im Text."""
    gefunden: list[str] = []
    for m in _IBAN_IM_TEXT.finditer(text.upper()):
        kompakt = iban_kompakt(m.group())
        # Nach der IBAN kann direkt weiterer Text folgen, deshalb von hinten kürzen.
        for laenge in range(len(kompakt), 14, -1):
            if iban_gueltig(kompakt[:laenge]):
                if kompakt[:laenge] not in gefunden:
                    gefunden.append(kompakt[:laenge])
                break
    return gefunden


def betrag_lesen(wert) -> Decimal | None:
    """Versteht 1234.5, '1.234,56', '1234,56 €' und 'EUR 12.30'."""
    if wert is None or isinstance(wert, bool):
        return None
    if isinstance(wert, (Decimal, int, float)):
        zahl = Decimal(str(wert))
        return zahl if zahl.is_finite() else None
    text = re.sub(r"(?i)eur|€|\s|\xa0", "", str(wert))
    if not re.fullmatch(r"-?[\d.,]+", text):
        return None
    if "," in text and "." in text:
        dezimal = max(text.rfind(","), text.rfind("."))
        text = re.sub(r"[.,]", "", text[:dezimal]) + "." + text[dezimal + 1:]
    elif "," in text:
        text = text.replace(",", ".")
    elif re.fullmatch(r"-?\d{1,3}(\.\d{3})+", text):
        text = text.replace(".", "")
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def betrag_mit_punkt(text: str) -> Decimal | None:
    """Für GiroCode und XML: der Punkt ist dort immer das Dezimalzeichen."""
    text = (text or "").strip()
    if not re.fullmatch(r"-?\d+(\.\d+)?", text):
        return None
    zahl = Decimal(text)
    gerundet = zahl.quantize(Decimal("0.01"))
    return gerundet if gerundet == zahl else zahl


def betrag_lesbar(betrag: Decimal | None) -> str:
    if betrag is None:
        return ""
    if betrag.as_tuple().exponent > -2:
        betrag = betrag.quantize(Decimal("0.01"))
    return f"{betrag:,f}".replace(",", "_").replace(".", ",").replace("_", ".")


def einzeilig(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f]", " ", text or "")).strip()


def normalisiert(text: str) -> str:
    """Für Vergleiche: klein, Umlaute ausgeschrieben, nur Buchstaben und Ziffern."""
    text = (text or "").lower()
    for alt, neu in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        text = text.replace(alt, neu)
    text = unicodedata.normalize("NFKD", text)
    return re.sub(r"[^a-z0-9]+", " ", "".join(c for c in text if not unicodedata.combining(c))).strip()


_RECHTSFORM = re.compile(r"\b(gmbh|ggmbh|mbh|co|kg|kgaa|ag|se|ohg|gbr|ug|haftungsbeschraenkt|ev|ek|eg|e [vkg]|und)\b")


def namenskern(text: str) -> str:
    """Der Name ohne Rechtsform und Leerzeichen: „Muster GmbH & Co. KG“ und „Muster“ sind derselbe Empfänger."""
    name = normalisiert(text)
    return (re.sub(r"\s+", "", _RECHTSFORM.sub(" ", name)) or name.replace(" ", ""))


# Bekannte Ketten. In manchen Logos ist ein Buchstabe ein Zeichen (die Raute im I von LIDL), die KI liest dann
# „LDL“. Fehlt dem gelesenen Namen genau ein Buchstabe zu einer dieser Ketten, gilt die Kette.
GESCHAEFTE = ["LIDL", "ALDI", "NETTO", "PENNY", "REWE", "EDEKA", "KAUFLAND", "NORMA", "GLOBUS", "MARKTKAUF",
              "ROSSMANN", "MÜLLER", "OBI", "HORNBACH", "BAUHAUS", "TOOM", "HAGEBAU", "JAWOLL", "SELGROS", "METRO",
              "ACTION", "TEDI", "WOOLWORTH", "KIK", "DEPOT", "THOMAS PHILIPPS", "TAKKO"]


# Buchstaben, die die KI auf Kassenzetteln leicht verwechselt: „Seigros“ ist „Selgros“.
_VERWECHSELT = [{"i", "l", "1", "j"}, {"o", "0"}, {"e", "c"}, {"u", "v"}]


def _fast_gleich(roh: str, k: str) -> bool:
    """Ein Buchstabe fehlt („LDL“ zu „LIDL“) oder ist mit einem ähnlichen verwechselt („Seigros“)."""
    if len(k) == len(roh) + 1:
        return any(k[:i] + k[i + 1:] == roh for i in range(len(k)))
    if len(k) == len(roh) >= 4:
        anders = [(a, b) for a, b in zip(roh, k) if a != b]
        return len(anders) == 1 and any(set(anders[0]) <= g for g in _VERWECHSELT)
    return False


def geschaeft(name: str) -> str:
    """„LDL“ → „LIDL“, „Seigros Zwickau“ → „Selgros Zwickau“. Alles andere bleibt, wie die KI es gelesen hat."""
    gelesen = einzeilig(name)
    roh = normalisiert(gelesen).replace(" ", "")
    if 3 <= len(roh) <= 15:  # der ganze Name, wie er im Logo steht
        for kette in GESCHAEFTE:
            if _fast_gleich(roh, normalisiert(kette).replace(" ", "")):
                return kette
    # Sonst Wort für Wort: „Seigros Zwickau“
    woerter = gelesen.split(" ")
    for i, wort in enumerate(woerter):
        w = normalisiert(wort).replace(" ", "")
        if len(w) < 4:
            continue
        for kette in GESCHAEFTE:
            k = normalisiert(kette)
            # Wort für Wort nur verwechselte Buchstaben: „Nett“ in einem Namen soll nicht NETTO werden
            if " " not in k and len(w) == len(k) and w != k and _fast_gleich(w, k):
                woerter[i] = kette if wort.isupper() else kette.capitalize()
                break
    return " ".join(woerter)


def ohne_sonderzeichen(text: str) -> str:
    """Für den Verwendungszweck nur Buchstaben, Ziffern, Leerzeichen und + - _ / . (Klaus, 20.12.2026), damit
    Rechnungsnummern wie „RE/2026/0042“ bleiben. Andere Zeichen werden zu Leerzeichen. Im Dateinamen sind / und .
    nicht erlaubt, das regelt ablage.namensteil."""
    return " ".join(re.sub(r"[^\w+\-/.\s]", " ", einzeilig(text)).split())


_FUELLWORT = re.compile(r"(?i)\w*erstattung(en)?|auslagen?|rechnung(en)?|belege?|quittung(en)?|kassenbons?|kassenzettel")
_BINDEWORT = {"für", "fuer", "von", "vom", "der", "die", "das", "den", "des", "und", "laut", "zur", "zum", "aus"}


def thema(kurzzweck: str, kategorie: str) -> str:
    """Worum es bei einer Erstattung geht, ohne das, was in Dateiname und Zweck schon davor steht: „Rechnungserstattung
    Heizung“ wird „Heizung“."""
    schon = set(normalisiert(kategorie).split())
    worte = [w for w in ohne_sonderzeichen(kurzzweck).split() if not _FUELLWORT.fullmatch(w) and normalisiert(w) not in schon]
    while worte and worte[0].lower() in _BINDEWORT:
        worte.pop(0)
    while worte and worte[-1].lower() in _BINDEWORT:
        worte.pop()
    return " ".join(worte)


# Was im Verwendungszweck nur eine Nummer oder ein Datum ankündigt. Dieselben Listen stehen in app.js (nameAusZweck).
_KENNWORT = re.compile(r"\w*(?:nummer|nummern|nr)|(?:akten|kassen|kunden|geschäfts|buchungs)zeichen|\w*datum|"
                       r"(?:kunden|kd|rechnungs|re|auftrags|bestell)?id|rechnung(?:en|s)?|rg|re|kd|kunden?|az|ref|referenz|belege?|"
                       r"laut|verwendungszweck|zweck|betreff|eur|euro")
_ZAHLUNGSTEIL = re.compile(r"(?:an|rest|schluss)zahlung(?:en)?|rest(?:betrag|summe)?")
MAX_NAMENSWORTE = 60


def namensworte(text: str, wer: str = "", ohne_teil: bool = False) -> str:
    """Was vom Verwendungszweck einer Rechnung in den Dateinamen kommt: nur Wörter, keine Zahlen, Rechnungs- oder
    Kundennummern (Klaus, 25.12.2026), und nicht noch einmal der Empfänger. ohne_teil: auch „Anzahlung“ und „Rest“
    weg, das bestimmt dann die Auswahl beim Betrag."""
    schon = {w.strip("-+_") for w in re.split(r"[\s./]+", ohne_sonderzeichen(wer).lower())}
    worte = []
    for w in re.split(r"[\s./]+", ohne_sonderzeichen(text)):
        w = w.strip("-+_")
        k = w.lower().replace("-", "")
        if len(k) < 2 or re.search(r"\d", k) or _KENNWORT.fullmatch(k) or w.lower() in schon or ohne_teil and _ZAHLUNGSTEIL.fullmatch(k):
            continue
        worte.append(w)
    while worte and worte[0].lower() in _BINDEWORT:
        worte.pop(0)
    while worte and (worte[-1].lower() in _BINDEWORT or len(" ".join(worte)) > MAX_NAMENSWORTE):
        worte.pop()
    return " ".join(worte)


def ohne_beleg(zweck: str) -> str:
    return re.sub(r"\s*Beleg \d{3}$", "", (zweck or "").strip())


def verwendungszweck(art: str, nummer: int | None, angaben: str = "", kategorie: str = "") -> str:
    """Gekürzt werden nur die Angaben des Lieferanten, die Belegnummer bleibt am Ende. Unterwegs gibt es noch keine
    (None): dann ohne (Klaus, 22.12.2026)."""
    if art == "erstattung":  # angaben: worum es geht, steht genauso im Dateinamen (Klaus, 24.12.2026)
        ende = f" laut Beleg {nummer:03d}" if nummer else ""
        return ohne_sonderzeichen(f"Erstattung {kategorie} {angaben}")[:MAX_ZWECK - len(ende)].strip() + ende
    if not nummer:
        return ohne_sonderzeichen(angaben)[:MAX_ZWECK].strip()
    ende = f"Beleg {nummer:03d}"
    platz = MAX_ZWECK - len(ende) - 1
    return f"{ohne_sonderzeichen(angaben)[:platz].strip()} {ende}".strip()


def verdaechtig(text: str) -> bool:
    return bool(_VERDAECHTIG.search(einzeilig(text)))


_FREMD = re.compile(r"(?<![A-Za-z])[A-Z]{3}(?![A-Za-z])|[$£¥₣₤₺₽₹]|(?i:franken|dollar|pfund|kron|zloty|forint)")


def ist_euro(waehrung: str | None) -> bool:
    """Euro, wenn nichts dasteht oder nichts eindeutig auf eine andere Währung deutet.

    Die KI schreibt Euro mal als „€“, „Eur.“ oder „EUR (Euro)“: das darf den GiroCode nicht verhindern.
    """
    rest = re.sub(r"(?i)euro?|€", " ", einzeilig(waehrung or ""))
    return not _FREMD.search(rest)


def waehrung_belegt(waehrung: str | None, text: str) -> str:
    """Die Währung, die die KI gelesen hat, aber eine fremde nur, wenn sie auch im Text steht.

    Die KI erfindet manchmal „CHF“ auf einem deutschen Kassenzettel. Ohne Beleg im Text gilt Euro.
    """
    if ist_euro(waehrung):
        return "EUR"
    w = einzeilig(waehrung or "")
    return w if w and w.casefold() in (text or "").casefold() else "EUR"


def fehler(name: str, iban: str, bic: str, betrag: Decimal | None, zweck: str, waehrung: str = "EUR") -> list[str]:
    """Gründe, aus denen kein GiroCode entstehen darf."""
    liste = []
    if not einzeilig(name):
        liste.append("Der Empfänger fehlt.")
    elif len(einzeilig(name)) > MAX_NAME:
        liste.append(f"Der Empfängername ist länger als {MAX_NAME} Zeichen.")
    if not iban:
        liste.append("Die IBAN fehlt.")
    elif not iban_gueltig(iban):
        liste.append("Die IBAN ist ungültig (Prüfsumme oder Länge stimmt nicht).")
    if bic and not re.fullmatch(r"[A-Z]{6}[A-Z0-9]{2}([A-Z0-9]{3})?", bic):
        liste.append("Die BIC ist ungültig. Das Feld darf auch leer bleiben.")
    if betrag is None:
        liste.append("Der Betrag fehlt oder ist nicht lesbar.")
    elif betrag <= 0:
        liste.append("Der Betrag muss größer als 0 sein.")
    elif betrag > Decimal("999999999.99"):
        liste.append("Der Betrag ist zu groß für einen GiroCode.")
    elif betrag != betrag.quantize(Decimal("0.01")):
        liste.append("Der Betrag hat mehr als zwei Nachkommastellen.")
    if not ist_euro(waehrung):
        liste.append(f"Die Währung ist nicht Euro, sondern „{einzeilig(waehrung)[:20]}“. Ein GiroCode geht nur mit Euro.")
    if not einzeilig(zweck):
        liste.append("Der Verwendungszweck fehlt.")
    elif len(einzeilig(zweck)) > MAX_ZWECK:
        liste.append(f"Der Verwendungszweck ist länger als {MAX_ZWECK} Zeichen.")
    return liste
