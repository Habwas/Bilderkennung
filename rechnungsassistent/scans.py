"""Gescannte Belege: finden, Person zuordnen, Doppelte finden, PDF ergänzen."""

from __future__ import annotations

import copy
import difflib
import hashlib
import io
import itertools
import logging
import re
import threading
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

import pypdf
import pypdfium2 as pdfium

from . import ablage, auswertung, girocode, ki, pruefung
from .freigabe import Freigabe, FreigabeFehler
from .postfach import Anhang, Mail
from .zustand import Person

log = logging.getLogger(__name__)
KENNUNG = "scan:"
ART_KOLLEKTE = "Kollekte"
MAX_VERGLEICH = 200  # so viele Belege werden höchstens nach Doppelten durchsucht
OHNE_DATUM = timedelta(days=120)  # ohne Belegdatum nur so weit zurück suchen
MAX_GLEICHER_NAME = 3  # passt ein Name zu mehr Belegen, zählt er für „gleicher Betrag und gleicher Name“ nicht


# --- Finden und laden --------------------------------------------------------


def finden(f: Freigabe, jahr: int) -> list[Mail]:
    """Alle PDFs ohne Belegnummer aus diesem und dem letzten Jahr, neueste zuerst. Öffnet sie nicht."""
    liste = [Mail(kennung=f"{KENNUNG}{j}:{name}:{groesse}", betreff=name, scan=(j, name),
                  datum=datetime.fromtimestamp(zeit).astimezone())
             for j in (jahr, jahr - 1) for name, groesse, zeit in f.scans(j)]
    return sorted(liste, key=lambda m: m.datum, reverse=True)


def finden_ordner(f: Freigabe, fehlt: list[str] | None = None) -> list[Mail]:
    """Die PDFs in den eigenen Scan-Ordnern. Die Zeit gehört zur Kennung: Scanner vergeben Namen wie Scan_0001 mehrmals.
    Ab dem zweiten Ordner auch der Ordner, dieselbe Datei kann in beiden liegen. fehlt: sammelt, was nicht erreichbar ist."""
    liste = []
    for i, ordner in enumerate(f.scanordner_alle):
        wo = f":{hashlib.sha256(str(ordner).lower().encode()).hexdigest()[:8]}" if i else ""
        try:
            gefunden = f.ordner_scans(ordner)
        except OSError:
            if fehlt is not None:
                fehlt.append(str(ordner))
            continue
        liste += [Mail(kennung=f"{KENNUNG}0:{name}:{groesse}:{int(zeit)}{wo}", betreff=name, scan=(0, name, str(ordner)),
                       datum=datetime.fromtimestamp(max(zeit, 200_000)).astimezone()) for name, groesse, zeit in gefunden]
    return sorted(liste, key=lambda m: m.datum, reverse=True)


def laden(f: Freigabe, mail: Mail) -> None:
    mail.original = f.beleg_lesen(*mail.scan)
    mail.anhaenge = [Anhang(mail.scan[1], "pdf", mail.original)]


# --- Antwort der KI deuten ---------------------------------------------------


def datum_lesen(text: str) -> date | None:
    text = (text or "").strip()
    for form in ("%Y-%m-%d", "%d.%m.%Y", "%d.%m.%y"):
        try:
            return datetime.strptime(text[:10], form).date()
        except ValueError:
            pass
    return None


def antwort_fuer(art: str, antwort: dict | None) -> dict | None:
    """Bringt die Antwort zu einem Scan in die Form, die es für Mails schon gibt."""
    if not antwort:
        return None
    einzel = []
    for x in antwort["einzelbetraege"]:
        tag = datum_lesen(x["datum"])
        name = pruefung.einzeilig(x["beleg"])
        einzel.append({"beleg": f"{name}, {tag:%d.%m.%Y}" if tag else name, "betrag": x["betrag"],
                       "posten": x.get("posten", []), "posten_netto": x.get("posten_netto", False),
                       "posten_faktor": x.get("posten_faktor", ""), "posten_voll": x.get("posten_voll", False)})
    gemeinsam = {"waehrung": antwort["waehrung"], "kurzzweck": antwort["kurzzweck"]}
    if art == "rechnung":
        # Bei mehreren Beträgen ist unklar, welcher zu zahlen ist: lieber fragen.
        return {**gemeinsam, "betrag": einzel[0]["betrag"] if len(einzel) == 1 else "",
                **{n: antwort[n] for n in ("empfaenger_name", "iban", "bic", "rechnungsnummer", "kundennummer")},
                "zweck": antwort.get("zweck", "")}
    return {**gemeinsam, "einzelbetraege": einzel, "kategorie": antwort["kategorie"] if art == "erstattung" else ""}


def handschrift(antwort: dict) -> str:
    zeilen = [z.split("HAND:", 1)[1].strip() for t in antwort.get("abschrift", []) for z in t.splitlines() if "HAND:" in z]
    return " / ".join(z for z in zeilen if z)


# „SUMNE“, „SUNME“: so verliest die Texterkennung die Summe auf Thermopapier oft
_SUMMENZEILE = re.compile(r"(?i)su[mn][mn]e|zu zahlen|gesamt|total|endbetrag|rechnungsbetrag|\bbar\b|karte|girocard|"
                          r"ec-?cash|maestro|gegeben|r[üu]e?ckgeld|zahlung|mwst|netto|brutto")
_ZAHL = r"\d{1,5}[.,]\d{2}"
_MENGE = re.compile(rf"(?:({_ZAHL})\s*[x×*]\s*(\d{{1,3}})(?![\d.,])|(?<![\d.,])(\d{{1,3}})\s*[x×*]\s*({_ZAHL}))", re.I)
_NETTO = re.compile(r"(?i)zzgl|zuz[üu]gl|\+\s*mwst|summe\s+netto|netto\s*summe|warenwert\s+netto")
_NACHLASS = re.compile(r"(?i)rabatt|vorteil|nachlass|coupon|gutschein|ersparnis|abzug")
_HANDMENGE = re.compile(r"(?i)(?<![\d.,])(\d{1,3})\s*[x×*]|[x×*]\s*(\d{1,3})(?![\d.,])")
_GROSSMARKT = re.compile(r"\s+(?P<menge>\d{1,3})\s+\d{1,4}\s+[A-Z]{1,3}(?:\s+[A-Z])?\s+(?P<preis>\d{1,4}[.,]\d{3})\s*$")
_STEUERZEILE = re.compile(r"\s*(?:[A-Z1-9]\s+)?\d{1,2}(?:[.,]\d{1,2})?\s*%")
# Gewicht mit drei Nachkommastellen, wahlweise Artikelnummer, Preis je kg; am Ende des Namens
_GEWICHT = re.compile(r"(?<![\d.,])(?P<kg>\d{1,3}[.,]\d{3})\s+(?:\d{2,6}\s+)?(?:kg\s*)?(?P<preis>\d{1,4}[.,]\d{2})"
                      r"\s*(?:€\s*/\s*kg)?\s*$", re.I)


def gewicht_passt(q: dict) -> bool | None:
    """Gewicht mal Preis je kg gleich Betrag? Prüft, ob die KI Gewicht, Preis und Betrag richtig gelesen hat."""
    if q.get("kg") is None or q.get("kilopreis") is None:
        return None
    soll = (q["kg"] * q["kilopreis"]).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return abs(soll - abs(q["betrag"])) <= Decimal("0.01")


def posten_lesen(text: str) -> dict:
    """Zerlegt die Abschrift eines Kassenzettels in seine Posten, ohne KI.

    Ein Posten ist eine Zeile vor der ersten Summenzeile, die mit einem Betrag endet. „GESTRICHEN:“ davor heißt
    durchgestrichen, „HAND: 2x“ dahinter eine Menge von Hand. Eine Zeile „2 x 4,69“ ohne Endbetrag gehört zur
    nächsten. Liefert die Posten, die gedruckte Summe und eine Summe von Hand an der Summenzeile.
    """
    posten, gedruckt, hand, offen, netto, vorbei = [], None, None, None, False, False
    etikett = vor_hand = None  # Beschriftung ohne Betrag („Preisvorteil“), Menge von Hand in eigener Zeile („HAND: 2x“)
    # „Zwischensumme 499,01“, darunter Abzüge („5% Rabatt 24,95-“) und erst dann die Endsumme
    zwischen, abzuege = None, Decimal(0)
    for roh in (text or "").splitlines():
        # „HAND: 2x Wurst 4,79 x 3 14,37“: die KI schreibt die Zeile von Hand, weil links eine Menge von Hand steht
        if (v := re.match(r"\s*HAND:\s*(\d{1,2}\s*[x×]\s+[A-Za-zÄÖÜäöü].*\d[.,]\d\d.*)$", roh)) and "HAND:" not in v.group(1):
            roh = v.group(1)
        zeile, _, von_hand = roh.partition("HAND:")
        gestrichen = bool(re.match(r"\s*(GESTRICHEN:|~~)", zeile))
        zeile = re.sub(r"GESTRICHEN:|~~", "", zeile).strip()
        # Großmarkt: Posten ohne MwSt, die Steuer kommt erst unter der Summe dazu
        # Unter einer Zwischensumme ist eine Netto-Zeile nur die Steuerübersicht, die Posten sind brutto
        if zwischen is not None:
            pass
        # („Steuersatz Nettobetrag Steuerbetrag Bruttobetrag“ ist nur der Kopf der Steuertabelle: kein Netto)
        elif gedruckt is not None and _NETTO.search(zeile) or gedruckt is None and posten and \
                _SUMMENZEILE.search(zeile) and re.search(r"(?i)netto|ohne\s+mwst", zeile) \
                and not re.search(r"(?i)brutto", zeile) or \
                not posten and re.search(r"(?i)ohne\s+mw\.?\s*st", zeile):  # „*ohne MwSt.“ über der Tabelle
            netto = True
        if not zeile:  # nur Handschrift: ein Betrag unter der Summe ist eine Summe von Hand
            if gedruckt is None and (m := re.fullmatch(r"\s*(\d{1,2})\s*[x×]\s*", von_hand)):
                vor_hand = m.group(1)  # steht links neben der nächsten gedruckten Zeile
            elif gedruckt is not None and hand is None and (b := _HANDBETRAG.search(von_hand)):
                hand = pruefung.betrag_lesen(b.group())
            continue
        if gedruckt is not None or vorbei:  # nach der ersten Summe kommen keine Posten mehr
            continue
        if posten and re.search(r"(?i)\banzahl\s+(artikel|positionen|pos\b)", zeile):
            vorbei = True  # „Anzahl Artikel: 6“: die Posten sind vorbei, darunter steht die Steuerübersicht
            continue
        if _SUMMENZEILE.search(zeile) and re.search(r"(?i)\bmw\.?\s*st\b", zeile) and re.search(_ZAHL, zeile) \
                and not re.search(r"(?i)inkl|incl|brutto|zu\s+zahlen", zeile):
            continue  # „MwSt gesamt 1,65“: die Steuer, nicht die Summe
        if _SUMMENZEILE.search(zeile):
            if zwischen is None and etikett and len(posten) > 1:
                _namen_darunter(posten, etikett)
            offen = etikett = vor_hand = None
            if posten and zwischen is None and re.search(r"(?i)zwischen|\bzws\b", zeile) \
                    and not re.search(r"(?i)netto", zeile) and (b := re.findall(_ZAHL, zeile)):
                zwischen = pruefung.betrag_lesen(b[-1])
                continue
            if zwischen is not None and (not re.search(r"(?i)summe|zu zahlen|gesamt|total|endbetrag|rechnungsbetrag|"
                                                       r"\bbar\b|karte|girocard|ec-?cash|maestro", zeile)
                                         or re.search(r"(?i)netto|mwst|steuer|zws|zwischen", zeile)):
                continue  # Netto, MwSt oder Brutto unter der Zwischensumme ist keine Endsumme
            if posten and (b := re.findall(_ZAHL, zeile)):
                gedruckt = pruefung.betrag_lesen(b[-1])
                if h := _HANDBETRAG.search(von_hand):
                    hand = pruefung.betrag_lesen(h.group())
            elif posten:  # „MwSt-Satz Ware Leergut Wa-Wert MwSt Gesamt“: Kopf der Steuerübersicht, Posten sind vorbei
                vorbei = True
            continue
        # Großmarkt: hinten der Steuersatz („2,19 7,0 %“), vorn Position und GTIN („1 4028900004702 …“)
        zeile = re.sub(r"\s+\d{1,2}(?:[.,]\d{1,2})?\s*%\s*$", "", zeile)
        zeile = re.sub(r"^\d{1,3}\s+\d{8,14}\s+", "", zeile)
        # „2x Wurst 4,79 x 3 14,37“: vorn eine Menge von Hand, wenn auch eine gedruckte dasteht
        # Auch ohne Leerzeichen („2xWurst“) und mit unleserlicher Zahl („xWurst“), dann vor einem großen Buchstaben
        vorn = re.match(r"(\d{1,2})\s*[x×]\s*(?=[A-Za-zÄÖÜäöü])|[x×](?=[A-ZÄÖÜ][a-zäöü])", zeile)
        if vorn and _MENGE.search(zeile[vorn.end():]):
            zeile, von_hand = zeile[vorn.end():], f"{vorn.group(1) or '?'}x {von_hand}"
        # Unter der Zwischensumme zählen nur Abzüge („5% heyOBI News 5,00 % 24,95-“), auch wenn sie mit % beginnen
        abzug = zwischen is not None and re.search(rf"(?:{_ZAHL}\s*-|-\s?{_ZAHL})\s*(?:€|EUR)?\s*$", zeile)
        if zwischen is not None and not abzug:
            if re.search(r"[A-Za-zÄÖÜäöü]{3}", zeile) and not re.search(_ZAHL, zeile):
                etikett = zeile  # „HeyOBI Rabatt 1 %“, der Betrag steht in der nächsten Zeile
            continue
        if not abzug and (_STEUERZEILE.match(zeile) or re.search(r"(?i)\bmw\.?\s*st\b", zeile)):
            continue  # MwSt-Tabelle oder -Zeile, kein Posten
        if re.search(r"(?i)(abgesichert|versichert)\w*\s+wert|versicherungswert|gerätewert", zeile):
            continue  # „Abgesicherter Wert: 369,99 EUR“ bei einer Garantie: Angabe, kein Posten
        if re.match(r"(?i)\s*(alter|früherer|bisheriger|regulärer|statt)\s+preis\b|\s*uvp\b", zeile):
            continue  # „Alter Preis: 12,90“ unter einem reduzierten Artikel: nur zur Info
        if re.match(r"(?i)\s*(datum|uhrzeit)\b", zeile) or re.search(r"(?<![\d.,])\d{1,2}\.\d{1,2}\.\d{2}\s*$", zeile):
            continue  # „Datum: 19.2.25“: kein Posten über 2,25
        menge = _MENGE.search(zeile)
        # „-3,50“ oder „3,50-“; dahinter „€“ und die Steuerklasse als Buchstabe oder Ziffer („8,25 € 1“)
        ende = re.search(rf"(-\s?)?({_ZAHL})(\s*-)?\s*(?:€|EUR)?\s*\*?\s*(?:[A-Z]|\d)?\s*$", zeile)
        if not ende or (menge and menge.start() <= ende.start(2) < menge.end()):
            if menge:  # „2 x 4,69“ in eigener Zeile, der Betrag steht in der nächsten
                offen = menge
            elif re.search(r"[A-Za-zÄÖÜäöü]{3}", zeile):
                etikett = zeile
            continue
        betrag = pruefung.betrag_lesen(ende.group(2))
        if betrag is None:
            continue
        if ende.group(1) and " " in ende.group(1) and re.search(rf"{_ZAHL}\s*$", zeile[:ende.start()]):
            # „PFANDWERT 0,25 - 1,50“: der Strich trennt Preis und Betrag, er ist kein Minus
            ende = re.search(rf"()({_ZAHL})(\s*-)?\s*(?:€|EUR)?\s*\*?\s*(?:[A-Z]|\d)?\s*$", zeile)
        name = zeile[:min(menge.start() if menge else len(zeile), ende.start())]
        # Waage: „Röstzwiebelbraten 1.412 1125 9.49 13,40“ ist Gewicht, Artikelnummer, Preis je kg, Betrag
        kg = kilopreis = None
        if not menge and (w := _GEWICHT.search(name)):
            name, kg, kilopreis = name[:w.start()], Decimal(w["kg"].replace(",", ".")), pruefung.betrag_lesen(w["preis"])
        # Großmarkt: „SAHNEJOGHURT 1 1 EI A 2,190“ ist Name, Menge, Inhalt, Verpackung, Einzelpreis mit drei Stellen
        gross = None if menge else _GROSSMARKT.search(name)
        if gross:
            name = name[:gross.start()]
        if re.fullmatch(r"(?i)\s*(ware|wa-?wert|warenwert|netto|brutto|mwst)\s*:?\s*", name) and not etikett \
                or re.fullmatch(r"(?i)\s*leergut\s*:?\s*", name) and not betrag:
            continue  # Spalten der Steuerübersicht, untereinander abgeschrieben; Leergut zurück ist ein Posten
        if posten and not etikett and not menge and not gross and not re.search(r"\w", re.sub(r"(?i)\b(eur|euro)\b", "", name)):
            # ein Betrag ganz allein (oder nur mit „EUR“) nach den Posten: die Summe, ihr „zu zahlen“ fehlt in der Abschrift
            gedruckt = betrag
            continue
        if abzug:
            betrag = -abs(betrag)
            abzuege += betrag
            name = etikett or name  # „HeyOBI Rabatt 1 %“ über „von 474,06 = 4,74-“
        name = re.sub(r"\s+", " ", name).strip(" -*")
        ohne_namen = not re.search(r"[^\W\d_]{2}", name)
        name = name or re.sub(r"\s+", " ", etikett or "").strip(" -*") or "Posten"
        etikett = None
        if menge and ende.group(1) and zeile[:menge.start()].rstrip().endswith("-") and not _NACHLASS.search(name):
            gestrichen = True  # „Ketchup -1,85 x 2 -3,70“: der Strich durch die Zeile, als Minus gelesen
        elif ende.group(1) or ende.group(3) or _NACHLASS.search(name):
            betrag = -abs(betrag)
        if vor_hand and not _HANDMENGE.search(von_hand or ""):
            von_hand = f"{vor_hand}x {von_hand}"
        vor_hand = None
        menge, offen = menge or offen, None
        preis = anzahl = None
        if menge:
            preis = pruefung.betrag_lesen(menge.group(1) or menge.group(4))
            anzahl = int(menge.group(2) or menge.group(3))
        elif gross and int(gross["menge"]) >= 1:
            anzahl = int(gross["menge"])
            stueck = Decimal(gross["preis"].replace(",", "."))
            preis = stueck.quantize(Decimal("0.01")) if stueck * anzahl == abs(betrag) else None
            if preis is None:
                anzahl = None  # Menge und Preis passen nicht zum Betrag: lieber nicht damit rechnen
        elif (z := re.fullmatch(r"(.*[A-Za-zÄÖÜäöü.)]+)\s+(\d{1,2})", name)) and int(z.group(2)) > 1 \
                and (betrag * 100) % int(z.group(2)) == 0:
            # „Suppe 2 3,18“: der Preis je Stück ist beim Abschreiben verloren gegangen, die Menge nicht
            name, anzahl = z.group(1), int(z.group(2))
            preis = betrag / anzahl
        neue = _HANDMENGE.search(von_hand or "")
        neue_menge = _handmenge(int(neue.group(1) or neue.group(2)), anzahl) if neue and preis else None
        neuer_betrag = _HANDBETRAG.search(von_hand or "")
        posten.append({"name": name, "menge": anzahl, "preis": preis, "betrag": betrag, "gestrichen": gestrichen,
                       "neue_menge": neue_menge, "hand_unklar": bool(neue) and neue_menge is None or "?x" in (von_hand or ""),
                       "neuer_betrag": pruefung.betrag_lesen(neuer_betrag.group()) if neuer_betrag else None,
                       "kg": kg, "kilopreis": kilopreis, "ohne_namen": ohne_namen})
    if gedruckt is None and zwischen is not None:  # keine Endsumme mehr gelesen
        gedruckt = zwischen + abzuege
    return {"posten": posten, "gedruckt": gedruckt, "hand": hand, "netto": netto}


_KOPFZEILE = re.compile(r"(?i)\d{5}|kasse|\bbon\b|beleg|datum|uhr|filiale|\btel|www\.|steuer|ust|^posten$")


def _namen_darunter(posten: list[dict], letzte: str) -> None:
    """Manche Kassen drucken den Namen unter den Preis („1x 25.00 *25.00“, darunter „Bücher“). Dann hat jeder Posten den
    Namen des vorigen, der erste eine Zeile aus dem Kopf des Bons, und vor der Summe bleibt ein Name übrig (letzte)."""
    if all(q["ohne_namen"] for q in posten) and _KOPFZEILE.search(posten[0]["name"]) \
            and not any(q["name"] == "Posten" for q in posten[1:]):
        namen = [q["name"] for q in posten[1:]] + [re.sub(r"\s+", " ", letzte).strip(" -*")]
        for q, name in zip(posten, namen):
            q["name"] = name


def _handmenge(von_hand: int, gedruckt: int | None) -> int | None:
    """Von Hand wird die Menge nur verringert. Eine 7 bei weniger Stück ist eine 1 mit Strich."""
    if gedruckt is None or von_hand < gedruckt:
        return von_hand
    if von_hand == 7 and gedruckt > 1:
        return 1
    return None


def posten_wert(p: dict) -> Decimal:
    """Was ein Posten nach Streichung, Betrag oder Menge von Hand noch kostet."""
    if p["gestrichen"]:
        return Decimal(0)
    if p.get("neuer_betrag") is not None:
        return p["neuer_betrag"]
    if p["neue_menge"] is not None and p["preis"] is not None:
        return p["preis"] * p["neue_menge"]
    return p["betrag"]


def _schreibweisen(betrag: Decimal) -> list[str]:
    formen = [pruefung.betrag_lesbar(betrag), pruefung.betrag_lesbar(betrag).replace(".", ""), f"{betrag:.2f}"]
    if betrag == betrag.to_integral_value():  # „130€“, „130 €“, „130,-“, „130 EUR“
        formen += [f"{int(betrag)}{e}" for e in ("€", " €", ",-", ",–", " EUR", " Euro")]
    return formen


def von_hand(antwort: dict, name: str) -> bool:
    """Steht dieser Name in einer von Hand geschriebenen Zeile der Abschrift? Die KI nennt auch gedruckte Namen."""
    woerter = pruefung.normalisiert(name).split()
    hand = f" {pruefung.normalisiert(' '.join(z.split('HAND:', 1)[1] for t in antwort.get('abschrift', []) for z in (t or '').splitlines() if 'HAND:' in z))} "
    return bool(woerter) and all(f" {w} " in hand for w in woerter)


def _ort(antwort: dict, i: int) -> str:
    """Wo Ausschnitt i (ab 0) liegt, für Meldungen: „Seite 5“, bei mehreren Zetteln auf der Seite mit dem Laden dazu.
    Ohne bekannte Seite „Ausschnitt 6“. Die Seiten setzt Werkstatt._scan_deuten aus Auswertung.ki_seiten."""
    seiten = antwort.get("seiten") or []
    if i >= len(seiten):
        return f"Ausschnitt {i + 1}"
    if seiten.count(seiten[i]) == 1:
        return f"Seite {seiten[i]}"
    laden = next((x.get("beleg", "") for x in antwort.get("einzelbetraege", []) if i in x.get("teile", [])), "")
    return f"Seite {seiten[i]} (bei „{pruefung.einzeilig(laden)}“)" if laden else f"Seite {seiten[i]}"


def _auf_seite(antwort: dict, x: dict) -> str:
    """„ auf Seite 5“ für den ersten Ausschnitt eines Belegs, sonst leer (Seite unbekannt)."""
    seiten, teile = antwort.get("seiten") or [], x.get("teile") or []
    return f" auf Seite {seiten[teile[0]]}" if teile and teile[0] < len(seiten) else ""


def _einfuegen(einzel: list[dict], neu: dict, i: int) -> None:
    """Einen dazugenommenen Bon gleich hinter die Belege desselben Ausschnitts stellen, nicht ans Ende der Liste."""
    nach = max((k for k, x in enumerate(einzel) if i in x.get("teile", [])), default=len(einzel) - 1)
    einzel.insert(nach + 1, neu)


def _teile_von(x: dict, abschrift: list[str]) -> list[str] | None:
    """Die Abschriften der Ausschnitte, aus denen ein Zettel besteht. None, wenn das nicht sicher ist."""
    if x.get("teile") and all(i < len(abschrift) for i in x["teile"]):
        if x.get("bereich") and len(x["teile"]) == 1:  # einer von mehreren Bons im Ausschnitt (bons_trennen)
            von, bis = x["bereich"]
            return ["\n".join((abschrift[x["teile"][0]] or "").splitlines()[von:bis])]
        return [abschrift[i] or "" for i in x["teile"]]
    wort = next((w for w in pruefung.normalisiert(x["beleg"]).split() if len(w) > 2), "")
    teile = [t for t in abschrift if wort and wort in pruefung.normalisiert(t)]
    return teile if len(teile) == 1 else None


def _summenzeilen(teile: list[str]) -> set[frozenset[Decimal]]:
    """Je gedruckter Summenzeile die Beträge darin. Abzüge mit Minus und Ersparnisse zählen nicht."""
    summen = set()
    for t in teile:
        zeilen = [z.split("HAND:", 1)[0] for z in t.splitlines()]
        for i, z in enumerate(zeilen):
            if not re.search(r"(?i)summe|gesamt|endbetrag|zu zahlen", z) or _NACHLASS.search(z) \
                    or re.search(r"(?i)gespart|erspart", z):
                continue
            if b := betraege_ohne_abzug(z):
                # Nur aus derselben Zeile: in der nächsten steht oft schon das gegebene Bargeld.
                summen.add(frozenset(b))
            elif re.search(r"(?i)(summe|gesamt|endbetrag)\s*$", z) and len(z.split()) >= 3 and i + 1 < len(zeilen):
                # Tabelle: „Gesamt“ ist die letzte von mehreren Spalten, der Betrag steht darunter ganz rechts.
                # „SUMME EUR“ mit einem Betrag darunter ist keine Tabelle: das ist oft das gegebene Geld.
                werte = _BETRAG.findall(_ohne_abzug(zeilen[i + 1]))
                if len(werte) >= 3:
                    summen.add(frozenset({pruefung.betrag_lesen(werte[-1])}) - {None})
    summen.discard(frozenset())
    return summen


_RUECKGELD = re.compile(r"(?i)r[üu]e?ckgeld|wechselgeld|zur[üu]ck")
_ZAHLUNG = re.compile(r"(?i)\bbar\b|gegeben|beglichen|bezahlt")


def rueckgeld_abziehen(antwort: dict) -> list[str]:
    """Hat die KI das gegebene Geld statt der Summe genommen, gilt die gedruckte Summe: aber nur, wenn
    Summe plus Rückgeld genau den gelesenen Betrag ergibt (Bar 17,60, Zurück 0,01, Gesamt 17,59)."""
    hinweise, lesbar = [], pruefung.betrag_lesbar
    for x in antwort.get("einzelbetraege", []):
        b = pruefung.betrag_lesen(x["betrag"])
        teile = _teile_von(x, antwort.get("abschrift", []))
        if b is None or not teile:
            continue
        summen = {s for gruppe in _summenzeilen(teile) for s in gruppe}
        zeilen = [z.split("HAND:", 1)[0] for t in teile for z in t.splitlines()]
        # Steht das Rückgeld in seiner eigenen Zeile („Rückgeld -37,01“), gilt nur das; die Zeile darunter nur,
        # wenn die KI den Betrag dorthin geschrieben hat
        rueck = {r for i, z in enumerate(zeilen) if _RUECKGELD.search(z)
                 for nah in (zeilen[i:i + 1] if betraege_im_text(z) else zeilen[i:i + 2]) for r in betraege_im_text(nah)}
        # „Der Rechnungsbetrag wurde beglichen: Bar 17,60“: Dann steht das gegebene Geld in einer Zeile mit
        # „Rechnungsbetrag“ und zählt nicht als Summe. Die Summe darf dann irgendwo stehen (etwa in der Steuertabelle).
        bezahlt = any(_ZAHLUNG.search(z) and b in betraege_im_text(z) for z in zeilen)
        kandidaten = summen | (betraege_ohne_abzug("\n".join(zeilen)) if bezahlt else set())
        passend = sorted({s for s in kandidaten for r in rueck if 0 < r < b and s + r == b and s != b})
        rueck_echt = {r for r in rueck if 0 < r < b}
        if not passend and bezahlt and len(rueck_echt) == 1:
            passend = [b - rueck_echt.pop()]  # gegeben − zurück = Summe, auch wenn die Summe nicht lesbar ist
        if len(passend) == 1 and (b not in summen or bezahlt):
            x["betrag"] = str(passend[0])
            antwort.setdefault("ersetzt", []).append(str(b))
            hinweise.append(f"Bei „{pruefung.einzeilig(x['beleg'])}“ hatte die KI {lesbar(b)} gelesen. Das ist das gegebene "
                            f"Geld, {lesbar(b - passend[0])} gab es zurück. Übernommen ist {lesbar(passend[0])}. "
                            "Bitte mit dem Beleg vergleichen.")
    return hinweise


_DATUMSFORMEN = ("%d.%m.%Y", "%d.%m.%y", "%Y-%m-%d", "%d/%m/%Y")


def datum_tauschen(antwort: dict) -> list[str]:
    """Hat die KI Tag und Monat vertauscht (01.06. als 6. Januar), gilt das Datum, das so auf dem Beleg steht:
    nur wenn das gelesene Datum nicht in der Abschrift steht, das vertauschte aber schon."""
    hinweise = []
    for x in antwort.get("einzelbetraege", []):
        tag = datum_lesen(x.get("datum", ""))
        if not tag or tag.day > 12 or tag.day == tag.month:
            continue
        text = "\n".join(_teile_von(x, antwort.get("abschrift", []))) or "\n".join(t or "" for t in antwort.get("abschrift", []))
        text = re.sub(r"\d{4}-\d{2}-\d{2}T[\d:.]+Z?", " ", text)  # Zeitstempel der TSE: oft verlesen, kein Belegdatum
        getauscht = date(tag.year, tag.day, tag.month)
        if not any(f"{tag:{f}}" in text for f in _DATUMSFORMEN) and any(f"{getauscht:{f}}" in text for f in _DATUMSFORMEN):
            x["datum"] = getauscht.isoformat()
            hinweise.append(f"Bei „{pruefung.einzeilig(x['beleg'])}“ hatte die KI Tag und Monat vertauscht ({tag:%d.%m.%Y}). "
                            f"Auf dem Beleg steht {getauscht:%d.%m.%Y}, das ist übernommen. Bitte mit dem Beleg vergleichen.")
    return hinweise


_DATUM_IM_TEXT = r"\b\d{1,2}\.\d{1,2}\.(?:\d{4}|\d{2})\b"
_DATUM_KOPF = r"(?i)^(?:rechnungs)?datum:?$"


def _rechnungsdatum(text: str) -> date | None:
    """Das Datum unter der Überschrift „Datum“/„Rechnungsdatum“: hinter ihr in derselben Zeile oder, in einer
    Kopfzeile aus lauter Überschriften, an derselben Stelle in der Zeile darunter."""
    zeilen = text.splitlines()
    for k, z in enumerate(zeilen):
        woerter = z.split()
        stellen = [i for i, w in enumerate(woerter) if re.match(_DATUM_KOPF, w)]
        if not stellen:
            continue
        hinter = re.findall(_DATUM_IM_TEXT, " ".join(woerter[stellen[0] + 1:stellen[0] + 3]))
        if hinter:
            return datum_lesen(hinter[0])
        if k + 1 < len(zeilen) and all(w[0].isupper() or not w[0].isalpha() for w in woerter):
            unten = zeilen[k + 1].split()
            if stellen[0] < len(unten) and re.fullmatch(_DATUM_IM_TEXT, unten[stellen[0]]):
                return datum_lesen(unten[stellen[0]])
    return None


def druckdatum_ersetzen(antwort: dict) -> None:
    """Hat die KI das Druckdatum genommen (unten auf der Seite, mit Uhrzeit: „25.11.2026, 09:11“), gilt das
    Rechnungsdatum aus dem Kopf. Nur wenn das gelesene Datum auf dem Beleg nirgends ohne Uhrzeit steht."""
    for x in antwort.get("einzelbetraege", []):
        tag = datum_lesen(x.get("datum", ""))
        text = "\n".join(_teile_von(x, antwort.get("abschrift", [])))
        if not tag or not text:
            continue
        stellen = [m for m in re.finditer(_DATUM_IM_TEXT, text) if datum_lesen(m.group()) == tag]
        if not stellen or any(not re.match(r",?\s*\d{1,2}:\d{2}", text[m.end():]) for m in stellen):
            continue
        neu = _rechnungsdatum(text)
        if neu and neu < tag and (tag - neu).days <= 90:
            x["datum"] = neu.isoformat()


def summen_ergaenzen(antwort: dict) -> list[str]:
    """Liefert das Modell statt eines Betrags Unsinn, kommt er aus der Summenzeile seiner Abschrift."""
    hinweise = []
    for x in antwort.get("einzelbetraege", []):
        if pruefung.betrag_lesen(x["betrag"]) is not None:
            continue
        teile = _teile_von(x, antwort.get("abschrift", []))
        if not teile:
            continue
        summen = _summenzeilen(teile)
        if len(summen) == 1 and len(next(iter(summen))) == 1:
            x["betrag"] = str(next(iter(next(iter(summen)))))
            hinweise.append(f"Den Betrag für „{pruefung.einzeilig(x['beleg'])}“ hat das Programm aus der Summenzeile "
                            "übernommen. Bitte mit dem Beleg vergleichen.")
    return hinweise


_AUSZAHLUNG = re.compile(r"(?i)auszahlung|cash\s*-?\s*back")


def _auszahlungen(text: str) -> set[Decimal]:
    """Bargeld, das an der Kasse abgehoben wurde: Beträge in oder direkt unter einer Zeile „Barauszahlung“."""
    zeilen = text.splitlines()
    return {b for i, z in enumerate(zeilen) if _AUSZAHLUNG.search(z.split("HAND:", 1)[0])
            for nah in zeilen[i:i + 2] for b in betraege_im_text(nah.split("HAND:", 1)[0])}


def barauszahlung_abziehen(antwort: dict) -> None:
    """Mit Karte bezahlt und Bargeld abgehoben: die Gesamtsumme ist kein Einkauf.

    Steht der Betrag ohne das abgehobene Geld auch auf dem Zettel, gilt der. Einkauf, Bargeld und Kartenzahlung stehen
    alle da und gehen auf: das ist sicher, also ein grauer Hinweis und keine Rückfrage (Klaus, 23.12.2026). Er kommt
    auch, wenn die KI gleich den Einkauf gelesen hat.
    """
    for x in antwort.get("einzelbetraege", []):
        b = pruefung.betrag_lesen(x["betrag"])
        if b is None:
            continue
        for teil in antwort.get("abschrift", []):
            alle, bar = betraege_im_text(teil), _auszahlungen(teil)
            paare = sorted((b - y, y) for y in bar if b in alle and b - y > 0 and b - y in alle) or \
                sorted((b, y) for y in bar if y > 0 and b != y and b in alle and b + y in alle)
            if paare:
                einkauf, y = paare[-1]
                if einkauf != b:
                    x["betrag"] = str(einkauf)
                antwort.setdefault("info", []).append(
                    f"Bei „{pruefung.einzeilig(x['beleg'])}“ wurden {pruefung.betrag_lesbar(y)} € Bargeld abgehoben. "
                    f"Eingetragen ist nur der Einkauf, {pruefung.betrag_lesbar(einkauf)} €.")
                break


_HANDBETRAG = re.compile(r"(?<![\d.,])\d{1,5},\d{2}(?!\d)")  # nur mit Komma: „15.12.“ ist ein Datum


def _mwst_betraege(text: str) -> set[Decimal]:
    """Beträge, die als MwSt ausgewiesen sind: in Zeilen mit „MwSt“ und in der Zeile darunter (Steuertabelle),
    bei mehreren Steuersätzen auch in den weiteren Zeilen, die mit einem Satz beginnen („7,0 % 125,64 … 8,79“)."""
    zeilen, betraege = text.splitlines(), set()
    for i, z in enumerate(zeilen):
        if re.search(r"(?i)mw\.?\s*st", z):
            nah = zeilen[i:i + 2]
            for weiter in zeilen[i + 2:i + 6]:
                if not _STEUERZEILE.match(weiter):
                    break
                nah.append(weiter)
            for n in nah:
                betraege |= set(betraege_im_text(n.split("HAND:", 1)[0]))
    return betraege


def _netto_summen(text: str, posten: Decimal, betrag: Decimal | None) -> tuple[Decimal, Decimal, Decimal] | None:
    """(Ware, MwSt, Endbetrag), wenn auf dem Beleg Ware + ausgewiesene MwSt = Endbetrag steht, alle eindeutig.
    Die Ware darf fehlen, wenn sie genau die Summe der Posten ist (nur „MwSt gesamt“ und „Gesamt“ gedruckt)."""
    da = set(betraege_im_text(text))
    treffer = {(n, m, n + m) for m in _mwst_betraege(text) for n in da | {posten}
               if n > 0 and Decimal("0.05") <= m / n <= Decimal("0.2") and n + m in da}
    # Mehrere Steuersätze: je Satz eine Zeile Ware + MwSt = Gesamt, der Beleg ist ihre Summe
    zeilen = sorted(treffer)
    summen = {tuple(sum(t[i] for t in auswahl) for i in range(3))
              for r in range(2, min(len(zeilen), 4) + 1) for auswahl in itertools.combinations(zeilen, r)
              if len({t[0] for t in auswahl}) == r and len({t[1] for t in auswahl}) == r}
    for wahl in ({t for t in treffer if t[2] == betrag}, {t for t in summen if t[2] == betrag},
                 {t for t in treffer if t[0] == posten}, {t for t in summen if t[0] == posten}, treffer):
        if len(wahl) == 1:
            return wahl.pop()
    # Steuertabelle so abgeschrieben, dass die MwSt nicht neben „MwSt“ steht (etwa Spalte für Spalte): dann drei
    # beliebige Beträge Ware + MwSt = Endbetrag, aber nur, wenn der Endbetrag (fast) der Betrag des Belegs ist.
    if betrag is not None and not treffer:
        lose = {(n, m, n + m) for n in da for m in da if n > 0 and Decimal("0.05") <= m / n <= Decimal("0.2")
                and n + m in da and abs(n + m - betrag) <= Decimal("0.05")}
        if len(lose) == 1:
            return lose.pop()
    return None


def striche_vormerken(antwort: dict, bilder: list[bytes]) -> None:
    """Die Texterkennung übersieht kurze Kuli-Striche durch einzelne Beträge. Hier wird das Bild eines
    Kassenzettels selbst angesehen (auswertung.betragsspalte) und je Posten vermerkt, ob sein Betrag oder sein
    Einzelpreis gestrichen ist; posten_pruefen rechnet es dann ein.

    Zugeordnet wird von unten: über der Summe (die höchste Zeile, große Schrift) stehen die Posten. Nur wenn es
    genau so viele Zeilen wie gelesene Posten gibt und die Abschrift selbst nichts Gestrichenes kennt."""
    for x in antwort.get("einzelbetraege", []):
        text = _einziger_text(x, antwort, bilder)
        if text is None or re.search(r"GESTRICHEN:|~~", text):
            continue
        gefunden = _posten_zeilen(x, antwort, bilder)
        if gefunden and any(z["betrag"] or z["preis"] for z in gefunden[1]):
            x["striche"] = [[z["betrag"], z["preis"]] for z in gefunden[1]]


def striche_nachlesen(antwort: dict, bilder: list[bytes], lesen) -> list[str]:
    """Wie striche_vormerken, wenn sich die Zeilen im Bild den Posten nicht einfach zuordnen lassen: weniger als drei
    Posten oder Steuerzeilen zwischen Posten und Summe (Klaus, 25.12.2026). Den Strich findet das Bild, die Texterkennung
    liest nur diese Zeile noch einmal (lesen: Liste von PNG-Ausschnitten → Liste von Texten oder None). Gestrichen ist
    ein Posten nur, wenn sein Betrag dort steht."""
    from PIL import Image

    hinweise = []
    for x in antwort.get("einzelbetraege", []):
        text = _einziger_text(x, antwort, bilder)
        if not text or "striche" in x or re.search(r"GESTRICHEN:|~~", text) or _posten_zeilen(x, antwort, bilder):
            continue
        p = posten_lesen(text)
        posten = p["posten"]
        if len(posten) < 2 or p["hand"] is not None or sum(q["betrag"] for q in posten) != p["gedruckt"] \
                or any(q["neue_menge"] is not None or q["neuer_betrag"] is not None for q in posten):
            continue
        try:
            bild = Image.open(io.BytesIO(bilder[x["teile"][0]]))
            zeilen = auswertung.betragsspalte(bild)
        except (OSError, ValueError) as fehler:
            log.warning("Zeilen des Kassenzettels nicht gefunden (%s)", type(fehler).__name__)
            continue
        mitte = sorted(z["hoehe"] for z in zeilen)[len(zeilen) // 2] if zeilen else 0
        # niedrige Zeilen sind gedruckte Trennlinien, viel höhere Handschrift oder ein Rand
        stellen = [z for z in zeilen[1:] if z["strich"] and 0.7 * mitte <= z["hoehe"] <= 1.6 * mitte]
        if not stellen or len(stellen) > 6:
            continue
        stuecke = []
        for z in stellen:
            rand = z["hoehe"] // 4
            stueck = bild.crop((0, max(0, z["oben"] - rand), bild.width, min(bild.height, z["oben"] + z["hoehe"] + rand)))
            puffer = io.BytesIO()
            stueck.convert("RGB").resize((stueck.width * 2, stueck.height * 2)).save(puffer, "PNG")
            stuecke.append(puffer.getvalue())
        texte = lesen(stuecke)
        if not texte or len(texte) != len(stuecke):
            hinweise.append(f"Bei „{pruefung.einzeilig(x.get('beleg', ''))}“ ist wohl ein Betrag durchgestrichen. Bitte mit dem "
                            "Beleg vergleichen und unter „Posten“ den Haken wegnehmen.")
            continue
        weg: set[int] = set()
        for t in texte:
            zahlen = [] if _SUMMENZEILE.search(t or "") else re.findall(_ZAHL, t or "")
            betrag = pruefung.betrag_lesen(zahlen[-1]) if zahlen else None
            weg |= set([i for i, q in enumerate(posten) if i not in weg and betrag and q["betrag"] == betrag][:1])
        if weg and len(weg) < len(posten):  # alles gestrichen: dann wäre es kein Beleg
            x["striche"] = [[i in weg, False] for i in range(len(posten))]
    return hinweise


def _einziger_text(x: dict, antwort: dict, bilder: list[bytes]) -> str | None:
    """Die Abschrift eines Kassenzettels, der genau einen Ausschnitt hat (zu dem es ein Bild gibt), sonst None."""
    abschrift, teile = antwort.get("abschrift", []), x.get("teile", [])
    if x.get("typ") != "kassenzettel" or len(teile) != 1 or teile[0] >= min(len(bilder), len(abschrift)) \
            or x.get("bereich"):  # mehrere Bons in einem Bild (bons_trennen): Zeilen im Bild nicht sicher zuzuordnen
        return None
    return abschrift[teile[0]] or ""


def _posten_zeilen(x: dict, antwort: dict, bilder: list[bytes]):
    """(gelesene Posten, Zeile im Bild je Posten, Bild) oder None, wenn die Zuordnung nicht sicher ist.

    Zugeordnet wird von unten: über der Summe (die höchste Zeile, große Schrift) stehen die Posten. Nur wenn es
    genau so viele Zeilen wie gelesene Posten gibt."""
    from PIL import Image  # erst hier: nur gescannte Kassenzettel brauchen es

    text = _einziger_text(x, antwort, bilder)
    if text is None:
        return None
    p = posten_lesen(text)
    n = len(p["posten"])
    if n < 3 or p["gedruckt"] is None:
        return None
    try:
        bild = Image.open(io.BytesIO(bilder[x["teile"][0]]))
        zeilen = auswertung.betragsspalte(bild)
    except (OSError, ValueError) as fehler:
        log.warning("Zeilen des Kassenzettels nicht gefunden (%s)", type(fehler).__name__)
        return None
    if len(zeilen) <= n:
        return None
    hoehen = sorted(z["hoehe"] for z in zeilen)
    mitte = hoehen[len(hoehen) // 2]
    summe = next((i for i, z in enumerate(zeilen) if i >= n and z["hoehe"] >= 1.8 * mitte), None)
    if summe is None or any(z["hoehe"] > 1.5 * mitte for z in zeilen[summe - n:summe]):
        return None
    return p["posten"], zeilen[summe - n:summe], bild


_RANDMENGE = re.compile(r"(?<![\d,.])(\d{1,2})\s*[x×]")


def randnotizen_pruefen(antwort: dict, bilder: list[bytes], fragen) -> list[str]:
    """Steht auf einem Kassenzettel eine Summe von Hand, die nicht zu den Posten passt, ist oft eine Randnotiz wie
    „1x“ an einer Zeile mit mehreren Stück übersehen: die Texterkennung übergeht sie. Dann wird die KI je solcher
    Zeile gefragt (fragen: Liste von PNG-Ausschnitten → Liste von {"hand", "was"} oder None, etwa ohne Server).

    Eine gefundene kleinere Menge gilt nur, wenn der nachgerechnete Betrag damit näher an der Summe von Hand liegt.
    posten_pruefen rechnet sie dann ein (x["randnotizen"]). Vor posten_pruefen aufrufen, nach striche_vormerken."""
    hinweise = []
    for xi, x in enumerate(antwort.get("einzelbetraege", [])):
        text = _einziger_text(x, antwort, bilder)
        if not text:
            continue
        hand = posten_lesen(text)["hand"] or _hand_unter_der_summe(x, antwort)
        gefunden = _posten_zeilen(x, antwort, bilder)
        if hand is None or not gefunden:
            continue
        posten, zeilen, bild = gefunden
        kandidaten = [i for i, q in enumerate(posten) if q["menge"] and q["menge"] >= 2 and q["preis"] is not None
                      and not q["gestrichen"] and q["neue_menge"] is None and q["neuer_betrag"] is None]
        if not kandidaten or _nachgerechnet(antwort, xi, {}) == hand:
            continue
        stuecke = []
        for i in kandidaten:
            z = zeilen[i]
            h = z["hoehe"]
            # nur diese Zeile, etwas mehr nach unten (Unterstreichung): die Zeile darüber gehört nicht dazu
            stueck = bild.crop((0, max(0, z["oben"] - h // 4), bild.width, min(bild.height, z["oben"] + h + h // 2)))
            puffer = io.BytesIO()
            stueck.convert("RGB").save(puffer, "PNG")
            stuecke.append(puffer.getvalue())
        antworten = fragen(stuecke)
        if not antworten or len(antworten) != len(kandidaten):
            continue
        mengen = {}
        for i, a in zip(kandidaten, antworten):
            m = _RANDMENGE.search(str(a.get("was") or "")) if a.get("hand") else None
            if m and 1 <= int(m[1]) < posten[i]["menge"]:
                mengen[i] = int(m[1])
        if not mengen:
            continue
        vorher, nachher = _nachgerechnet(antwort, xi, {}), _nachgerechnet(antwort, xi, mengen)
        if vorher is None or nachher is None or abs(nachher - hand) >= abs(vorher - hand):
            continue
        x["randnotizen"] = mengen
        lesbar = pruefung.betrag_lesbar
        teile = " und ".join(f"„{posten[i]['name'].strip()}“ nur {n} Stück" for i, n in mengen.items())
        hinweise.append(f"Bei „{pruefung.einzeilig(x.get('beleg', ''))}“ steht am Rand von Hand eine Menge: "
                        f"{teile}. Eingerechnet, das ergibt {lesbar(nachher)} statt {lesbar(vorher)}. "
                        "Bitte mit dem Beleg vergleichen.")
    return hinweise


def _nachgerechnet(antwort: dict, xi: int, mengen: dict[int, int]) -> Decimal | None:
    """Der Betrag des Belegs nach posten_pruefen, wenn diese Mengen von Hand gälten (an einer Kopie)."""
    probe = copy.deepcopy(antwort)
    x = probe["einzelbetraege"][xi]
    if mengen:
        x["randnotizen"] = mengen
    probe["einzelbetraege"] = [x]
    posten_pruefen(probe)
    return pruefung.betrag_lesen(x.get("betrag"))


def posten_pruefen(antwort: dict) -> list[str]:
    """Zerlegt jeden Kassenzettel in Posten (für die Ansicht) und rechnet Änderungen von Hand ein.

    Eine Summe von Hand am Zettel gilt. Gestrichene oder geänderte Posten zählen nur dann automatisch, wenn
    die gelesenen Posten genau die gedruckte Summe ergeben, sonst fehlt wohl einer: dann nur nachfragen.
    """
    abschrift, hinweise, lesbar = antwort.get("abschrift", []), [], pruefung.betrag_lesbar
    for x in antwort.get("einzelbetraege", []):
        teile = [i for i in x.get("teile", []) if i < len(abschrift)]
        if x.get("typ") not in ("kassenzettel", "rechnung") or not teile:
            continue
        texte = _teile_von(x, abschrift) if x.get("bereich") else [abschrift[i] or "" for i in teile]
        p = posten_lesen("\n".join(texte))
        striche = x.pop("striche", None)
        if striche and len(striche) == len(p["posten"]) and not any(
                q["gestrichen"] or q["neue_menge"] is not None or q["neuer_betrag"] is not None for q in p["posten"]):
            # im Bild gefundene Striche (striche_vormerken), wenn die Abschrift keine kennt
            for q, (weg, preis) in zip(p["posten"], striche):
                if weg:
                    q["gestrichen"] = True
                elif preis and q["menge"] == 2 and q["preis"] is not None:
                    q["neue_menge"] = 1  # Einzelpreis gestrichen: nur eins
        for i, menge in (x.pop("randnotizen", None) or {}).items():  # randnotizen_pruefen: „1x“ am Rand
            if i < len(p["posten"]) and not p["posten"][i]["gestrichen"] and p["posten"][i]["neue_menge"] is None \
                    and p["posten"][i]["preis"] is not None:
                p["posten"][i]["neue_menge"] = menge
        betrag_x = pruefung.betrag_lesen(x["betrag"])
        text = "\n".join(z.split("HAND:", 1)[0] for t in texte for z in t.splitlines())
        s = sum(q["betrag"] for q in p["posten"])
        # Netto auch ohne „ohne MwSt“ in der Abschrift: Steht genau das, was zur Summe fehlt, als MwSt-Betrag auf
        # dem Beleg (in einer MwSt-Zeile oder in der Zeile unter dem Kopf der Steuertabelle), ist die Lücke die
        # Steuer und kein fehlender Posten. Gemischte Sätze (7 % und 19 %) gehen so auch.
        if not p["netto"] and (p["gedruckt"] or betrag_x) and p["posten"]:
            luecke = (p["gedruckt"] or betrag_x) - s
            if s > 0 and Decimal("0.05") <= luecke / s <= Decimal("0.2") and luecke in _mwst_betraege(text):
                p["netto"], p["gedruckt"] = True, s
        # Umgekehrt: „Nettosumme 67,18“ unter den Posten, aber die Posten ergeben schon den Endbetrag 79,94, und die
        # Lücke ist die ausgewiesene Steuer. Dann enthalten die Preise die MwSt, die Netto-Zeile ist nur die Übersicht.
        if p["netto"] and p["posten"] and p["gedruckt"] and betrag_x and s == betrag_x and p["gedruckt"] < s \
                and s - p["gedruckt"] in _mwst_betraege(text) | {b for z in text.splitlines() if re.search(r"(?i)steuer|\bust\b", z)
                                                                  for b in betraege_im_text(z)}:
            p["netto"], p["gedruckt"] = False, s
        mwst = None
        if p["netto"] and p["posten"]:
            # Großmarkt: Ware + ausgewiesene MwSt = Endbetrag, alle drei gedruckt. Dann gilt die Ware als Summe der
            # Posten: Fehlt einer, zeigt ihn „Nicht gelesen“. Die MwSt steht als eigene Zeile darunter.
            ware, mwst, endbetrag = _netto_summen(text, s, betrag_x) or (None, None, None)
            if ware is not None:
                p["gedruckt"] = ware
                if betrag_x != endbetrag:  # etwa das gegebene Geld 17,60 statt 17,59
                    x["betrag"] = str(endbetrag)
                    if betrag_x is not None:
                        antwort.setdefault("ersetzt", []).append(str(betrag_x))
                    # Ware + MwSt = Endbetrag, alle drei gedruckt: sicher, nur zur Kenntnis (Klaus, 20.12.2026)
                    antwort.setdefault("info", []).append(f"Bei „{pruefung.einzeilig(x['beleg'])}“ hatte die KI "
                                    f"{lesbar(betrag_x) if betrag_x is not None else 'keinen Betrag'} gelesen. Gedruckt "
                                    f"stehen Ware {lesbar(ware)} und MwSt {lesbar(mwst)}, zusammen {lesbar(endbetrag)}. "
                                    f"Übernommen ist {lesbar(endbetrag)}. Bitte mit dem Beleg vergleichen.")
            else:  # Ohne lesbare Steuerübersicht wird nichts geraten: Die Lücke könnte auch ein fehlender Posten sein.
                hinweise.append(f"Bei „{pruefung.einzeilig(x['beleg'])}“ stehen die Posten ohne MwSt da, aber Ware, MwSt "
                                "und Gesamt sind in der Abschrift nicht zusammen lesbar. Ob ein Posten fehlt, ist so nicht "
                                "zu prüfen: bitte Betrag und Posten mit dem Beleg vergleichen.")
        # Was zur gedruckten Summe fehlt, ist ein Posten, den die KI nicht lesbar abgeschrieben hat (oft ein
        # Rabatt). Als eigene Zeile gezeigt, stimmen die Posten wieder mit dem Bon überein.
        fehlt = p["gedruckt"] - sum(q["betrag"] for q in p["posten"]) if p["posten"] and p["gedruckt"] else Decimal(0)
        # Ein gestrichener Posten mit negativem Betrag ist kein Artikel: Die KI hat den Rabatt aus der Zeile darüber
        # („Preisvorteil -3,50“) an die gestrichene Zeile gehängt, deren eigener Betrag dann fehlt. Also gilt der
        # Rabatt, und gestrichen ist der Artikel mit dem fehlenden Betrag.
        minus = [q for q in p["posten"] if q["gestrichen"] and q["betrag"] < 0]
        if len(minus) == 1 and fehlt > 0 and fehlt < p["gedruckt"]:
            q = minus[0]
            p["posten"].append(q | {"betrag": fehlt, "preis": None, "menge": None, "neue_menge": None,
                                    "neuer_betrag": None, "hand_unklar": False})
            q.update(name="Rabatt o. Ä.", gestrichen=False, neue_menge=None, neuer_betrag=None, menge=None, preis=None)
            hinweise.append(f"Bei „{pruefung.einzeilig(x['beleg'])}“ hatte die KI dem gestrichenen Posten "
                            f"„{p['posten'][-1]['name'].strip()}“ den Betrag {lesbar(q['betrag'])} gegeben. Gestrichen ist "
                            f"jetzt {lesbar(fehlt)}, {lesbar(q['betrag'])} gilt als Rabatt. Bitte mit dem Beleg vergleichen.")
            fehlt = Decimal(0)
        if fehlt and abs(fehlt) < p["gedruckt"]:
            p["posten"].append({"name": "Nicht gelesen" + (" (Rabatt o. Ä.)" if fehlt < 0 else ""), "menge": None,
                                "preis": None, "betrag": fehlt, "gestrichen": False, "neue_menge": None,
                                "hand_unklar": False, "neuer_betrag": None, "fehlt": True})
        # Für die Ansicht: was jeder Posten nach den Änderungen von Hand noch kostet, gestrichene abgewählt
        x["posten"] = [{"name": q["name"], "menge": q["neue_menge"] if q["neue_menge"] is not None else q["menge"],
                        "preis": lesbar(q["preis"]) if q["preis"] is not None else "",
                        "betrag": lesbar(posten_wert(q) if not q["gestrichen"] else q["betrag"]),
                        "an": not q["gestrichen"],
                        "von_hand": q["gestrichen"] or q["neue_menge"] is not None or q["neuer_betrag"] is not None
                                    or q["hand_unklar"], "fehlt": q.get("fehlt", False),
                        "waage": f"{str(q['kg']).replace('.', ',')} kg × {lesbar(q['kilopreis'])} €/kg"
                                 if gewicht_passt(q) is not None else "",
                        "waage_falsch": gewicht_passt(q) is False}
                       for q in p["posten"]]
        betrag, name = pruefung.betrag_lesen(x["betrag"]), pruefung.einzeilig(x["beleg"])
        for q in p["posten"]:
            if gewicht_passt(q) is False:
                soll = (q["kg"] * q["kilopreis"]).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                hinweise.append(f"Bei „{name}“ passt „{q['name']}“ nicht: {str(q['kg']).replace('.', ',')} kg × "
                                f"{lesbar(q['kilopreis'])} €/kg sind {lesbar(soll)}, gelesen ist {lesbar(abs(q['betrag']))}. "
                                "Gewicht, Preis oder Betrag ist falsch gelesen. Bitte mit dem Beleg vergleichen.")
        geaendert = [q for q in p["posten"] if q["gestrichen"] or q["neue_menge"] is not None or q["neuer_betrag"] is not None
                     or q["hand_unklar"]]
        vollstaendig = bool(p["posten"]) and sum(q["betrag"] for q in p["posten"]) == p["gedruckt"]
        # Was ein Euro in den Posten am Ende kostet: 1 mit MwSt im Preis. Stehen die Posten ohne MwSt da,
        # das Verhältnis von Endbetrag zu Nettosumme. Bei 7 % und 19 % gemischt ist das ein Mittelwert.
        faktor = Decimal(1)
        if p["netto"]:
            faktor = betrag / p["gedruckt"] if vollstaendig and betrag and p["gedruckt"] else None
            faktor = faktor if faktor and 1 < faktor <= Decimal("1.2") else None
        x["posten_netto"], x["posten_faktor"] = p["netto"], str(faktor) if faktor else ""
        x["posten_voll"] = vollstaendig  # dann ist der Betrag einfach die Summe der angehakten Posten
        if p["netto"] and faktor:  # die MwSt als eigene Zeile: Posten + MwSt = Betrag des Belegs
            ware_an = sum((posten_wert(q) for q in p["posten"]), Decimal(0))
            x["posten"].append({"name": "MwSt" + (" laut Beleg" if mwst is not None else " (anteilig gerechnet)"),
                                "menge": None, "preis": "", "an": True, "von_hand": False, "fehlt": False, "waage": "",
                                "waage_falsch": False, "mwst": True,
                                "betrag": lesbar((ware_an * faktor).quantize(Decimal("0.01")) - ware_an)})
        if p["hand"] is not None and p["hand"] != betrag:
            neu, grund = p["hand"], "steht die Summe von Hand korrigiert"
        elif geaendert and vollstaendig and faktor and (p["netto"] or betrag == p["gedruckt"]) \
                and not any(q["hand_unklar"] for q in p["posten"]):
            neu = (sum((posten_wert(q) for q in p["posten"]), Decimal(0)) * faktor).quantize(Decimal("0.01"))
            grund = "sind Posten von Hand gestrichen oder geändert" + \
                (" (die Posten stehen ohne MwSt da, sie ist anteilig eingerechnet)" if p["netto"] else "")
            antwort.setdefault("berechnet", []).append(str(neu))
        else:
            if geaendert:
                hinweise.append(f"Bei „{name}“ ist von Hand etwas an den Posten geändert. Bitte unter „Posten“ prüfen.")
            continue
        if betrag is not None:
            antwort.setdefault("ersetzt", []).append(str(betrag))
        x["betrag"] = str(neu)
        hinweise.append(f"Bei „{name}“ {grund}: übernommen ist {lesbar(neu)}"
                        f"{f' statt {lesbar(betrag)}' if betrag is not None else ''}. Bitte mit dem Beleg vergleichen.")
    return hinweise


def posten_abgleichen(antwort: dict) -> list[str]:
    """Passt der Betrag eines Belegs (etwa von Hand korrigiert) nicht zu seinen Posten, sucht das Programm die
    Posten, die dann wohl gestrichen sind: die kleinste Auswahl, deren Wegfall genau passt. Nur wenn es genau eine
    gibt, werden sie abgewählt. Die KI übersieht Streichungen oft, die Rechnung nicht."""
    hinweise, lesbar = [], pruefung.betrag_lesbar
    for x in antwort.get("einzelbetraege", []):
        posten, ziel = x.get("posten") or [], pruefung.betrag_lesen(x["betrag"])
        faktor = pruefung.betrag_lesen(x.get("posten_faktor", ""))
        posten = [q for q in posten if not q.get("mwst")]  # die MwSt-Zeile rechnet sich aus den Posten
        werte = [pruefung.betrag_lesen(q["betrag"]) for q in posten]
        if not posten or ziel is None or not faktor or None in werte or x.get("posten_geklaert"):
            continue
        # auf Cent: der Faktor (Endbetrag / Ware) ist ein langer Bruch, ohne Runden bliebe ein Rest wie 1E-25
        zuviel = (sum(w for q, w in zip(posten, werte) if q["an"]) * faktor).quantize(Decimal("0.01")) - ziel
        if zuviel <= 0:
            continue
        # Je Posten die Möglichkeiten: ganz weg, oder bei Menge und Stückpreis um 1, 2, … Stück weniger.
        wahl = []
        for i, q in enumerate(posten):
            if not q["an"] or werte[i] <= 0 or q.get("fehlt"):
                continue
            preis, menge = pruefung.betrag_lesen(q["preis"]), q["menge"]
            wahl.append((i, 0, werte[i]))
            if preis and menge and preis * menge == werte[i]:
                wahl += [(i, menge - weniger, preis * weniger) for weniger in range(1, menge)]
        if len(wahl) > 60:  # sonst zu viele Möglichkeiten zum Durchprobieren
            hinweise.append(f"Bei „{pruefung.einzeilig(x['beleg'])}“ ergeben die Posten mehr als {lesbar(ziel)}. Bitte unter "
                            "„Posten“ Haken wegnehmen oder Mengen ändern.")
            continue
        # Alle Lösungen mit bis zu drei Änderungen. Nur eine einzige gilt: zwei ganz gestrichene Posten können
        # zufällig genauso viel ausmachen wie drei Mengen von Hand.
        treffer = [w for anzahl in (1, 2, 3) for w in itertools.combinations(wahl, anzahl)
                   if len({i for i, _, _ in w}) == anzahl and abs(sum(b for _, _, b in w) * faktor - zuviel) < Decimal("0.005")]
        name = pruefung.einzeilig(x["beleg"])
        if len(treffer) == 1:
            teile = []
            for i, rest, b in treffer[0]:
                q = posten[i]
                if rest:  # weniger Stück
                    q |= {"menge": rest, "betrag": lesbar(werte[i] - b), "von_hand": True, "vermutet": True}
                    teile.append(f"{q['name']} nur {rest} Stück")
                else:
                    q |= {"an": False, "von_hand": True, "vermutet": True}
                    teile.append(f"{q['name']} wegfällt")
            hinweise.append(f"Bei „{name}“ passt der Betrag {lesbar(ziel)} genau, wenn {' und '.join(teile)}. "
                            "Das ist wohl von Hand so geändert und unter „Posten“ eingetragen. Bitte mit dem Beleg vergleichen.")
        else:
            hinweise.append(f"Bei „{name}“ ergeben die Posten mehr als {lesbar(ziel)}. Welche gestrichen oder weniger "
                            "sind, ist nicht eindeutig: bitte unter „Posten“ Haken wegnehmen oder Mengen ändern.")
    return hinweise


_NUR_EURO = re.compile(r"^\s*(\d{1,4},\d{2})\s*(?:€|eur|euro)\s*$", re.I)
_BEZAHLT = re.compile(r"(?i)su[mn][mn]e|zu\s+zahlen|gesamt|total|\belv\b|\bbar\b|ec-?cash|girocard|karte|maestro|visa|gegeben")


def _hand_unter_der_summe(x: dict, antwort: dict) -> Decimal | None:
    """Der allein stehende Betrag mit €-Zeichen unter Summe und Zahlart (siehe betrag_unter_der_summe)."""
    lesbar = pruefung.betrag_lesbar
    betrag, teile = pruefung.betrag_lesen(x.get("betrag")), _teile_von(x, antwort.get("abschrift", []))
    if betrag is None or not teile:
        return None
    zeilen = [z.split("HAND:", 1)[-1] for t in teile for z in t.splitlines()]
    # die gedruckte Summe: der Betrag selbst, oder, wenn posten_pruefen gestrichene Posten schon abgezogen hat,
    # die Summe laut Bon
    gedruckt = posten_lesen("\n".join(teile))["gedruckt"] or betrag
    summe_bei = [i for i, z in enumerate(zeilen) if _BEZAHLT.search(z) and lesbar(gedruckt) in z]
    if not summe_bei:
        return None
    kandidaten = {b for z in zeilen[summe_bei[0] + 1:summe_bei[0] + 5] if (m := _NUR_EURO.match(z))
                  and (b := pruefung.betrag_lesen(m[1])) is not None and Decimal("0.5") * gedruckt <= b < gedruckt}
    # steht der Wert noch woanders (etwa in der Steuertabelle), ist er gedruckt
    anderswo = "\n".join(z for z in zeilen if not _NUR_EURO.match(z))
    kandidaten = {b for b in kandidaten if lesbar(b) not in anderswo}
    return kandidaten.pop() if len(kandidaten) == 1 else None


def betrag_unter_der_summe(antwort: dict) -> list[str]:
    """Unter Summe und Zahlart eines Kassenzettels steht allein ein kleinerer Betrag mit €-Zeichen („60,50€“).
    Gedruckt ist das kaum: Kassen schreiben dort kein €. Es ist der von Hand ausgerechnete Betrag ohne die
    gestrichenen Posten, auch wenn die Texterkennung ihn nicht als Handschrift markiert. Er wird übernommen,
    aber rot gefragt."""
    hinweise, lesbar = [], pruefung.betrag_lesbar
    for x in antwort.get("einzelbetraege", []):
        betrag, teile = pruefung.betrag_lesen(x.get("betrag")), _teile_von(x, antwort.get("abschrift", []))
        if betrag is None or not teile:
            continue
        gedruckt = posten_lesen("\n".join(teile))["gedruckt"] or betrag
        hand = _hand_unter_der_summe(x, antwort)
        if hand is None:
            continue
        beleg = pruefung.einzeilig(x.get("beleg", ""))
        if betrag != gedruckt:  # die Posten sind schon nachgerechnet: der tatsächliche Betrag gilt (Klaus, 20.12.2026)
            if hand != betrag:
                hinweise.append(f"Bei „{beleg}“ steht von Hand {lesbar(hand)} €, die nicht gestrichenen Posten ergeben "
                                f"aber {lesbar(betrag)}. Übernommen ist {lesbar(betrag)}. Bitte die Posten mit dem Beleg "
                                "vergleichen: ist etwas verrechnet oder ein Strich übersehen?")
            continue
        x["betrag"] = str(hand)
        antwort.setdefault("ersetzt", []).append(str(betrag))
        hinweise.append(f"Unter der Summe {lesbar(betrag)} von „{beleg}“ steht {lesbar(hand)} €, wohl von Hand ohne "
                        f"gestrichene Posten. Übernommen ist {lesbar(hand)}. Bitte mit dem Beleg vergleichen.")
    return hinweise


def _aufstellung(antwort: dict) -> tuple[list[Decimal], Decimal] | None:
    """Eine Liste von Hand auf einem beigelegten Zettel („Obi 15,25“, „NeHo 7,99“, …), mindestens drei Zeilen mit je
    einem Betrag, und irgendwo auf den Zetteln ohne Kassenbon ihre Summe („insgesamt 209,57“). Ohne die Summe ist
    es keine sichere Aufstellung."""
    abschrift = antwort.get("abschrift", [])
    belegt = {i for x in antwort.get("einzelbetraege", []) for i in x.get("teile", [])}
    frei = [(t or "").splitlines() for i, t in enumerate(abschrift) if i not in belegt]
    for zeilen in frei:
        posten = [(z, b[0]) for z in zeilen if "HAND:" in z
                  and len(b := [w for t in _HANDBETRAG.findall(z.split("HAND:", 1)[1]) if (w := pruefung.betrag_lesen(t))]) == 1]
        if len(posten) < 3:
            continue
        liste = [b for _, b in posten]
        if len(liste) >= 4 and liste[-1] == sum(liste[:-1]):
            return liste[:-1], liste[-1]  # die Summe als letzte Zeile der Liste
        listenzeilen = {z for z, _ in posten}
        uebrig = {w for z2 in frei for z in z2 if z not in listenzeilen
                  for t in _HANDBETRAG.findall(z) if (w := pruefung.betrag_lesen(t))}
        if sum(liste) in uebrig:
            return liste, sum(liste)
    return None


def _datum_nahe(zeilen: list[str], k: int) -> str:
    """Das Datum zu einer Zahlungszeile: zuerst darunter („Datum 18.02.2025“), sonst darüber im Kopf des Bons."""
    for z in zeilen[k:k + 8] + zeilen[max(0, k - 15):k][::-1]:
        for m in _DATUM_IM_TEXT.finditer(z):
            if tag := next((t for f in ("%d.%m.%Y", "%d.%m.%y") if (t := _datum_oder_none(m.group(), f))), None):
                return tag.isoformat()
    return ""


def aufstellung_abgleichen(antwort: dict) -> list[str]:
    """Liegt eine Aufstellung von Hand mit Summe bei (siehe _aufstellung), müssen die Belege sie ergeben. Sonst:

    - Ein Betrag liegt bis 5 Cent neben einem der Liste, der so auf seinem Bon gedruckt steht (8,00 mit einer
      Spende von 1 Cent, gedruckt auch 7,99): es gilt der Betrag der Liste.
    - Ein Betrag der Liste fehlt, steht aber als Zahlungszeile („girocard 29,99“) in einem schon belegten
      Ausschnitt: dort liegt ein zweiter Bon, den die KI übersehen hat. Er kommt als eigener Beleg dazu.

    Ein Betrag, der in der Aufstellung anders steht als am Ende des Bons, bekommt eine eigene Rückfrage (Klaus,
    20.12.2026); dazugekommene Bons stehen zusammen in einer."""
    auf = _aufstellung(antwort)
    einzel, abschrift, lesbar = antwort.get("einzelbetraege", []), antwort.get("abschrift", []), pruefung.betrag_lesbar
    werte = [pruefung.betrag_lesen(x.get("betrag")) for x in einzel]
    if not auf or not einzel or None in werte or sum(werte) == auf[1]:
        return []
    liste, gesamt = auf
    offen, ohne = Counter(liste), []
    for x, w in zip(einzel, werte):
        if offen[w] > 0:
            offen[w] -= 1
        else:
            ohne.append(x)
    fehlen, hinweise = sorted(offen.elements()), []
    for x in ohne:
        w = pruefung.betrag_lesen(x["betrag"])
        gedruckt = "\n".join(z.split("HAND:", 1)[0] for t in _teile_von(x, abschrift) or [] for z in t.splitlines())
        nah = [m for m in dict.fromkeys(fehlen) if 0 < abs(m - w) <= Decimal("0.05") and m in betraege_im_text(gedruckt)]
        if len(nah) != 1:
            continue
        x["betrag"] = str(nah[0])
        antwort.setdefault("ersetzt", []).append(str(w))
        fehlen.remove(nah[0])
        # Wortlaut von Klaus (21.12.2026)
        seite = _auf_seite(antwort, x).strip()
        hinweise.append(f"In der Aufstellung steht für den {pruefung.einzeilig(x['beleg'])} Einkauf {lesbar(nah[0])}€ – "
                        f"{seite[0].upper() + seite[1:] + ' hat der Beleg' if seite else 'Der Beleg hat'} aber einen "
                        f"Betrag von {lesbar(w)}€.")
    for m in list(fehlen):
        fund = {}
        for x in einzel:
            for i in x.get("teile", []):
                if i >= len(abschrift) or i in fund or any(i in y.get("teile", []) and pruefung.betrag_lesen(y["betrag"]) == m
                                                           for y in einzel):
                    continue
                zeilen = [z.split("HAND:", 1)[0] for z in (abschrift[i] or "").splitlines()]
                k = next((k for k, z in enumerate(zeilen) if _BEZAHLT.search(z) and m in betraege_ohne_abzug(z)), None)
                if k is not None:
                    fund[i] = (x, _datum_nahe(zeilen, k))
        if len(fund) != 1:
            continue
        i, (x, tag) = next(iter(fund.items()))
        _einfuegen(einzel, {"beleg": x["beleg"], "betrag": str(m), "datum": tag, "typ": "kassenzettel", "teile": [i]}, i)
        fehlen.remove(m)
        hinweise.append(f"Auf dem Blatt mit dem Bon „{pruefung.einzeilig(x['beleg'])}“ über {lesbar(pruefung.betrag_lesen(x['betrag']))} "
                        f"steht noch ein zweiter Bon über {lesbar(m)}"
                        f"{f' vom {date.fromisoformat(tag):%d.%m.%Y}' if tag else ''}. Die KI hatte nur den ersten "
                        f"gelesen. Weil die Aufstellung von Hand auch {lesbar(m)} nennt, ist der zweite Bon als eigener "
                        "Beleg dazugenommen. Bitte mit den Zetteln vergleichen.")
    summe = sum((pruefung.betrag_lesen(x["betrag"]) for x in einzel), Decimal(0))
    if summe != gesamt:
        hinweise.append(f"Die Aufstellung von Hand ergibt {lesbar(gesamt)}, die Belege {lesbar(summe)}. Bitte mit den "
                        "Zetteln vergleichen.")
    return hinweise


def hand_summe(antwort: dict) -> list[str]:
    """Steht von Hand ein Betrag auf einem beigelegten Zettel, gilt er als die gewünschte Summe.

    Gleich der Summe der Kassenzettel: nichts zu tun. Bei einem einzigen Kassenzettel und weniger von Hand
    (Posten gestrichen, die nicht für die Gemeinde waren) gilt der Betrag von Hand. Sonst wird nachgefragt.
    Handschrift auf den Kassenzetteln selbst zählt hier nicht, die rechnet posten_pruefen ein.
    Eine Aufstellung mit Summe gleicht aufstellung_abgleichen ab.
    """
    if _aufstellung(antwort) or antwort.get("gesamt_notiz"):  # die Gesamtsumme prüft gesamt_pruefen
        return []
    belegt = {i for x in antwort.get("einzelbetraege", []) for i in x.get("teile", [])}
    hand = [z.split("HAND:", 1)[1] for i, t in enumerate(antwort.get("abschrift", [])) if i not in belegt
            for z in (t or "").splitlines() if "HAND:" in z]
    von_hand = {b for z in hand for t in _HANDBETRAG.findall(z) if (b := pruefung.betrag_lesen(t))}
    einzel = antwort.get("einzelbetraege", [])
    werte = [pruefung.betrag_lesen(x["betrag"]) for x in einzel]
    if not von_hand or not einzel or None in werte:
        return []
    hand_wert, summe = max(von_hand), sum(werte, Decimal(0))
    if hand_wert == summe:
        return []
    lesbar = pruefung.betrag_lesbar
    if len(einzel) == 1 and hand_wert < summe:
        einzel[0]["betrag"] = str(hand_wert)
        antwort.setdefault("ersetzt", []).append(str(summe))
        return [f"Von Hand steht {lesbar(hand_wert)}, der Kassenzettel ergibt {lesbar(summe)}. Übernommen ist "
                f"{lesbar(hand_wert)}, wohl weil Posten gestrichen sind. Bitte mit dem Beleg vergleichen."]
    return [f"Von Hand steht {lesbar(hand_wert)}, die Einzelbeträge ergeben zusammen {lesbar(summe)}. Sind Posten "
            "gestrichen, oder gehört der Betrag zu einem bestimmten Zettel? Bitte mit dem Beleg vergleichen."]


_SKONTO_ZEILE = re.compile(r"(?i)skonto|zahlbetrag|zu zahlen|abz[üu]glich|bis zum|bis spätestens|f[äa]llig|zahlungseingang")
_DATUM_IM_TEXT = re.compile(r"\b\d{1,2}\.\d{1,2}\.(?:\d{4}|\d{2})\b")


# Satzteile rund um das Skonto: „2 % Skonto innerhalb von 10 Tagen, 30 Tage netto“ sind zwei
_SATZTEIL = re.compile(r"(?:,|;|\.)\s+|\n\s*\n|\n(?=\s*(?i:f[äa]llig|zahlbar|zahlungsziel|netto|ohne|danach|sonst|rechnungs|gesamt))")
_TAGE = re.compile(r"(?i)(?<![\d.,])(\d{1,2})\s*(?:\w*tage?n?\b|tg\b)")


def _skonto_frist(text: str, prozent: Decimal | None, von: date | None, bis: date | None, tage: Decimal | None) -> date | None:
    """Die von der KI gelesene Frist, wenn sie im selben Satzteil wie das Skonto steht. Sonst ist es oft das Zahlungsziel
    oder die Frist einer anderen Stufe, und es würde zu wenig überwiesen. Stehen dort mehrere, gilt die kürzeste."""
    for teil in _SATZTEIL.split(text):
        saetze = {pruefung.betrag_lesen(z) for z in re.findall(r"(\d{1,2}(?:[.,]\d{1,2})?)\s*(?:%|(?i:prozent))", teil)}
        if not (auswertung.SKONTO.search(teil) or prozent in saetze) or prozent and saetze and prozent not in saetze:
            continue
        if bis and _tag_im_text(bis, teil):
            weitere = [d for m in _DATUM_IM_TEXT.findall(teil) if (d := datum_lesen(m)) and d != von]
            return min([bis, *weitere])
        zahlen = [int(z) for z in _TAGE.findall(teil)]
        if tage and von and int(tage) in zahlen:
            return von + timedelta(days=min(zahlen))
    return None


def _skonto_angaben(angaben: dict, text: str, gelesen: Decimal | None) -> tuple[Decimal, Decimal, date | None, bool] | None:
    """(voller Betrag, Betrag mit Skonto, Frist, steht der Skontobetrag da?) aus dem, was die KI abgelesen hat. Es zählt
    nur, was wirklich im Text steht."""
    def betrag(name: str) -> Decimal | None:
        b = pruefung.betrag_lesen(angaben.get(name))
        return b if b and b > 0 and b in betraege_im_text(text) else None

    def zahl(name: str, dahinter: str) -> Decimal | None:
        z = pruefung.betrag_lesen(str(angaben.get(name) or "").replace("%", "").strip())
        if not z or z <= 0:
            return None
        form = f"{z.normalize():f}".replace(".", "[.,]")
        return z if re.search(rf"(?i)(?<![\d.,]){form}(?:[.,]0+)?\s*{dahinter}", text) else None

    def tag(name: str) -> date | None:
        d = datum_lesen(str(angaben.get(name) or ""))
        return d if d and _tag_im_text(d, text) else None

    voll = betrag("voll")
    if gelesen and (not voll or voll < gelesen):
        voll = gelesen
    if not voll:
        return None
    skonto, prozent = betrag("skontobetrag"), zahl("prozent", "(?:%|prozent)")
    # Hält die KI den Betrag mit Skonto für den vollen, steht auch der Betrag da, der abzüglich der Prozente genau ihn ergibt
    if prozent and prozent <= 10:
        ganz = [b for b in betraege_im_text(text) if b > voll and abs(b * (100 - prozent) / 100 - voll) <= Decimal("0.01")]
        if ganz:
            voll, skonto = max(ganz), voll
    steht_da = bool(skonto and voll * Decimal("0.85") <= skonto < voll)
    if not steht_da:
        if not prozent or prozent > 10:
            return None
        skonto = (voll * (100 - prozent) / 100).quantize(Decimal("0.01"), ROUND_HALF_UP)
    frist = _skonto_frist(text, prozent, tag("rechnungsdatum"), tag("bis"), zahl("tage", r"(?:\w*tage?n?\b|tg\b)"))
    return voll, skonto, frist, steht_da


def anzahlung_mail(antwort: dict | None, aus: auswertung.Auswertung, text: str) -> list[str]:
    """anzahlung_pruefen für eine Rechnung aus einer Mail. GiroCode und E-Rechnung gehen vor."""
    if not antwort or aus.girocodes or aus.rechnung or not antwort.get("anzahlung") or antwort.get("skonto_geprueft"):
        return []
    x = {"beleg": "", "betrag": antwort.get("betrag"), "anzahlung": antwort["anzahlung"], "teile": [0]}
    a = {"einzelbetraege": [x], "abschrift": [text]}
    fragen = anzahlung_pruefen(a)
    antwort["betrag"] = x["betrag"]
    if a.get("wahl"):
        antwort["wahl"] = a["wahl"]
    return fragen


def anzahlung_pruefen(antwort: dict) -> list[str]:
    """Anzahlung jetzt und Rest später, oder gleich alles: das entscheidet der Mensch (Klaus, 25.12.2026). Stehen beide
    Beträge und die Summe da und passen sie zusammen, kommt die Auswahl unter „wahl“, vorgeschlagen ist die Anzahlung
    oder, wenn sie schon überwiesen ist, der Rest (Werkstatt._rest_vorschlagen).
    Sonst nur eine Rückfrage."""
    lesbar, fragen = pruefung.betrag_lesbar, []
    alle = antwort.get("einzelbetraege", [])
    for x in alle:
        g = x.get("anzahlung")
        if not g:
            continue
        abschrift = antwort.get("abschrift", [])
        text = "\n".join(_teile_von(x, abschrift) or (abschrift if len(alle) == 1 else []))
        if g.get("schon_bezahlt") == "ja" or auswertung.ANZAHLUNG_BEZAHLT.search(text):
            continue
        an, rest, gesamt = (pruefung.betrag_lesen(g.get(k)) for k in ("anzahlung", "rest", "gesamt"))
        if not an or an < 0 or not auswertung.betrag_im_text(an, text):
            continue
        if len(alle) == 1 and rest and rest > 0 and gesamt and an + rest == gesamt and auswertung.ist_anzahlung(an, text) \
                and all(auswertung.betrag_im_text(b, text) for b in (rest, gesamt)):
            def bis(name: str) -> str:
                tag = datum_lesen(str(g.get(name) or ""))
                return f"bis {tag:%d.%m.%Y}" if tag and _tag_im_text(tag, text) else ""
            sofort = re.search(r"(?is)\banzahlung.{0,60}?\b(?:sofort|umgehend|unverz[üu]glich)", text)
            antwort["wahl"] = {"anzahlung": lesbar(an), "gesamt": lesbar(gesamt), "rest": lesbar(rest),
                               "anzahlung_bis": bis("anzahlung_bis") or ("sofort" if sofort else ""), "rest_bis": bis("rest_bis")}
            antwort.setdefault("ersetzt", []).extend(str(b) for b in (an, rest, gesamt))
            x["betrag"] = str(an)
            fragen.append(f"Anzahlung {lesbar(an)} €, Restzahlung {lesbar(rest)} € oder gleich alles, {lesbar(gesamt)} €? Eingetragen ist die Anzahlung. "
                          "Bitte beim Betrag wählen.")
        else:
            betrag = pruefung.betrag_lesen(x.get("betrag"))
            fragen.append(f"Die Rechnung nennt eine Anzahlung von {lesbar(an)} €. "
                          + (f"Eingetragen ist {lesbar(betrag)} €. " if betrag else "") + "Bitte prüfen, was jetzt zu überweisen ist.")
    return fragen


def skonto_mail(antwort: dict | None, aus: auswertung.Auswertung, text: str, heute: date) -> list[str]:
    """skonto_pruefen für eine Rechnung aus einer Mail. GiroCode und E-Rechnung gehen vor."""
    if not antwort or aus.girocodes or aus.rechnung or not auswertung.SKONTO.search(text):
        return []
    x = {"beleg": "", "betrag": antwort.get("betrag"), "skonto": antwort.get("skonto"), "teile": [0]}
    a = {"einzelbetraege": [x], "abschrift": [text]}
    fragen = skonto_pruefen(a, heute)
    antwort["betrag"] = x["betrag"]
    antwort["skonto_geprueft"] = a.get("skonto_geprueft", False)
    return fragen


def skonto_pruefen(antwort: dict, heute: date) -> list[str]:
    """Bietet die Rechnung Skonto („bis 24.02. abzüglich 3 % … 3.275,37 €“)? Ist die Frist nicht vorbei, wird der
    Skontobetrag vorgeschlagen, sonst der volle. Prüfen muss es in jedem Fall der Mensch: kommt das Geld rechtzeitig an?
    Beide Beträge kommen unter „ersetzt“, damit keiner als fehlender Zettel gilt."""
    lesbar, hinweise = pruefung.betrag_lesbar, []
    for x in antwort.get("einzelbetraege", []):
        voll = pruefung.betrag_lesen(x.get("betrag"))
        abschrift = antwort.get("abschrift", [])
        text = "\n".join(_teile_von(x, abschrift) or (abschrift if len(antwort["einzelbetraege"]) == 1 else []))
        if not auswertung.SKONTO.search(text) or voll is None and not x.get("skonto"):
            continue
        steht_da = True
        gelesen = _skonto_angaben(x["skonto"], text, voll) if x.get("skonto") else None
        zeilen = [z.split("HAND:", 1)[0] for z in text.splitlines() if _SKONTO_ZEILE.search(z)]
        kandidaten = sorted({b for z in zeilen for b in betraege_ohne_abzug(z) if voll and voll * Decimal("0.85") <= b < voll},
                            reverse=True)
        if not gelesen and not kandidaten:
            continue
        skonto = None if gelesen else kandidaten[0]
        fristen = sorted({d for z in zeilen for m in _DATUM_IM_TEXT.finditer(z)
                          if (d := next((t for f in ("%d.%m.%Y", "%d.%m.%y")
                                         if (t := _datum_oder_none(m.group(), f))), None))})
        if gelesen:  # von der KI abgelesen. Ohne Frist gilt der volle Betrag: ein Datum in der Nähe ist oft das Zahlungsziel
            voll, skonto, frist, steht_da = gelesen
            fristen = [frist] if frist else []
            x["betrag"] = str(voll)
        antwort["skonto_geprueft"] = True
        antwort.setdefault("ersetzt", []).extend([str(voll), str(skonto)])
        if fristen and heute <= fristen[0]:
            x["betrag"] = str(skonto)
            if not steht_da:  # aus den Prozenten gerechnet, nicht vermutet
                antwort.setdefault("berechnet", []).append(str(skonto))
            hinweise.append(f"Skonto: bei Zahlung bis {fristen[0]:%d.%m.%Y} sind {lesbar(skonto)} € zu zahlen statt "
                            f"{lesbar(voll)} €. Eingetragen ist {lesbar(skonto)}. Bitte prüfen, ob die Überweisung "
                            "rechtzeitig ankommt, sonst den vollen Betrag eintragen.")
        elif fristen:
            hinweise.append(f"Skonto bis {fristen[0]:%d.%m.%Y} ({lesbar(skonto)} € statt {lesbar(voll)} €) ist "
                            f"abgelaufen. Eingetragen ist der volle Betrag {lesbar(voll)}. Bitte prüfen.")
        else:
            hinweise.append(f"Die Rechnung nennt Skonto ({lesbar(skonto)} € statt {lesbar(voll)} €), die Frist ist "
                            f"nicht erkannt. Eingetragen ist der volle Betrag {lesbar(voll)}. Bitte prüfen.")
    return hinweise


_MIT_STEUER = re.compile(r"(?i)mwst|netto|steuer|\bust\b|\bmw\.?st")


def mwst_statt_summe(antwort: dict) -> list[str]:
    """Die KI nimmt manchmal den Nettobetrag aus der MwSt-Tabelle („19 % MwSt B 34,97 6,65“) statt der Endsumme.
    Steht der gelesene Betrag nur in Steuerzeilen und hat der Bon eine größere gedruckte Summe, gilt diese."""
    hinweise = []
    for x in antwort.get("einzelbetraege", []):
        betrag = pruefung.betrag_lesen(x.get("betrag"))
        teile = _teile_von(x, antwort.get("abschrift", []))
        if betrag is None or betrag <= 0 or not teile:
            continue
        text = "\n".join(teile)
        gedruckt = posten_lesen(text)["gedruckt"]
        zeilen = [z for z in text.splitlines() if betrag in betraege_im_text(z)]
        if gedruckt is None or gedruckt <= betrag or not zeilen or not all(_MIT_STEUER.search(z) for z in zeilen):
            continue
        x["betrag"] = str(gedruckt)
        hinweise.append(f"Bei „{pruefung.einzeilig(x.get('beleg', ''))}“ hatte die KI {pruefung.betrag_lesbar(betrag)} "
                        f"gelesen, das steht nur in der MwSt-Zeile. Übernommen ist die Endsumme "
                        f"{pruefung.betrag_lesbar(gedruckt)}. Bitte prüfen.")
    return hinweise


_RETOURE = re.compile(r"(?i)\bretoure\b|\br[üu]ckgabe\b|\bgutschrift\b|erstattung\s+angefordert|\bstorno\b")


def retoure_abziehen(antwort: dict) -> list[str]:
    """Ein Bon über zurückgegebene Ware („Retoure … 11,38-“): die KI liest den Betrag ohne Minus. Er wird abgezogen."""
    hinweise = []
    for x in antwort.get("einzelbetraege", []):
        betrag = pruefung.betrag_lesen(x.get("betrag"))
        teile = _teile_von(x, antwort.get("abschrift", []))
        if betrag is None or betrag <= 0 or not teile:
            continue
        text = "\n".join(teile)
        zahl = re.escape(pruefung.betrag_lesbar(betrag))
        if _RETOURE.search(text) and re.search(rf"(?<![\d,.]){zahl}\s*-(?!\d)|-\s*{zahl}(?![\d,])", text):
            x["betrag"] = str(-betrag)
            antwort.setdefault("berechnet", []).append(str(-betrag))
            antwort.setdefault("ersetzt", []).append(str(betrag))  # „Endsumme 11,38-“ fehlt nicht als Zettel
            hinweise.append(f"„{pruefung.einzeilig(x.get('beleg', ''))}“ ist eine Rückgabe: {pruefung.betrag_lesbar(betrag)} "
                            "wird abgezogen. Bitte prüfen.")
    return hinweise


_ZAHLUNGSBELEG = re.compile(r"(?i)kundenbeleg|h[äa]ndlerbeleg|kartenzahlung|transaktion\s+erfolgreich|terminal-?\s?id"
                            r"|trace-?\s?nr|genehmigungs-?nr|bitte\s+beleg\s+aufbewahren")
_KEIN_POSTEN_AUF_KARTENBELEG = re.compile(r"(?i)betrag|summe|gesamt|zahlung|^\W*(eur|€)\W*$")


def zahlungsbeleg_entfernen(antwort: dict) -> list[str]:
    """Der Kundenbeleg des Kartenterminals („** Kundenbeleg ** … Transaktion erfolgreich … Betrag EUR 198,90“) ist
    der Nachweis der Zahlung, kein zweiter Einkauf: ohne Posten, mit demselben Betrag wie ein anderer Beleg und,
    falls beide ein Datum haben, vom selben Tag. Er fällt weg."""
    einzel, abschrift, hinweise = antwort.get("einzelbetraege", []), antwort.get("abschrift", []), []
    for x in list(einzel):
        teile, betrag = _teile_von(x, abschrift), pruefung.betrag_lesen(x.get("betrag"))
        if not teile or betrag is None:
            continue
        text = "\n".join(teile)
        posten = [p for p in posten_lesen(text)["posten"] if not _KEIN_POSTEN_AUF_KARTENBELEG.search(p["name"] or "")]
        if len(set(m.lower() for m in _ZAHLUNGSBELEG.findall(text))) < 2 or posten:
            continue
        gleich = [y for y in einzel if y is not x and pruefung.betrag_lesen(y.get("betrag")) == betrag
                  and (not x.get("datum") or not y.get("datum") or x["datum"] == y["datum"])]
        if not gleich:
            continue
        einzel.remove(x)
        hinweise.append(f"Der Kartenbeleg über {pruefung.betrag_lesbar(betrag)} ist die Zahlung zu "
                        f"„{pruefung.einzeilig(gleich[0].get('beleg', ''))}“, kein eigener Einkauf. Er zählt nicht mit.")
    return hinweise


def _namenswoerter(name: str) -> set[str]:
    return {w for w in re.split(r"[\W_]+", pruefung.normalisiert(name)) if len(w) >= 4} - _ALLERWELTSWORT


def folgeseite_anhaengen(antwort: dict) -> list[str]:
    """Seite 2 einer Rechnung („Der Rechnungsbetrag wurde … per PayPal beglichen“, Kontaktdaten) hält die KI
    manchmal für einen eigenen Beleg ohne Betrag. Steht dort gar kein Betrag und trägt sie den Namen eines anderen
    Belegs (vom selben Tag, falls beide eins haben), gehört sie zu ihm."""
    einzel, abschrift = antwort.get("einzelbetraege", []), antwort.get("abschrift", [])
    for x in list(einzel):
        teile = _teile_von(x, abschrift)
        if pruefung.betrag_lesen(x.get("betrag")) is not None or not teile or x.get("bereich") \
                or any(betraege_im_text(t) for t in teile):
            continue
        namen = _namenswoerter(x.get("beleg", ""))
        gleich = [y for y in einzel if y is not x and pruefung.betrag_lesen(y.get("betrag")) is not None
                  and namen & _namenswoerter(y.get("beleg", ""))
                  and (not x.get("datum") or not y.get("datum") or x["datum"] == y["datum"])]
        if len(gleich) != 1:
            continue
        y = gleich[0]
        y["teile"] = sorted(set(y.get("teile", [])) | set(x.get("teile", [])))
        einzel.remove(x)
    return []


_BITTE_UM_BETRAG = re.compile(r"(?is)\bbetrag\s+von\s+(\d{1,3}(?:\.\d{3})*,\d{2})\s*(?:€|eur)?(.{0,80})")
_ERSTATTEN = re.compile(r"(?i)erstat|erstel|[üu]e?berw|konto|auszahl|zur[üu]ck")


def bitte_um_betrag(antwort: dict) -> list[str]:
    """„Bitte den Betrag von 62,68 € auf bekanntes Konto erstatten“ unter einer Rechnung, von der nur ein Teil für
    die Gemeinde war (die anderen Posten privat): Dann gilt der erbetene Betrag, nicht der Rechnungsbetrag. Nur bei
    einem einzigen Beleg und wenn der erbetene Betrag kleiner ist. Rückfrage, weil sich hier Geld ändert."""
    einzel = antwort.get("einzelbetraege", [])
    werte = [pruefung.betrag_lesen(x.get("betrag")) for x in einzel]
    if len(einzel) != 1 or werte[0] is None:
        return []
    text = "\n".join(antwort.get("abschrift", []))
    erbeten = {b for m in _BITTE_UM_BETRAG.finditer(text) if _ERSTATTEN.search(m[2])
               and (b := pruefung.betrag_lesen(m[1])) is not None and 0 < b < werte[0]}
    if len(erbeten) != 1:
        return []
    b, lesbar = erbeten.pop(), pruefung.betrag_lesbar
    antwort.setdefault("ersetzt", []).append(str(werte[0]))
    privat = _privat_abziehen(text, werte[0])
    if privat is not None and privat[0] != b:
        gemeinde, satz = privat
        einzel[0]["betrag"] = str(gemeinde)
        einzel[0]["posten_geklaert"] = True  # die Posten sind hier nachgerechnet, posten_abgleichen fragt nicht noch einmal
        antwort["ersetzt"].append(str(b))
        antwort.setdefault("berechnet", []).append(str(gemeinde))  # steht so nicht da: nachgerechnet, nicht vermutet
        if satz and (gemeinde * (100 + satz) / 100).quantize(Decimal("0.01")) == b:
            return [f"Fehler in der Erstattung: Erbeten sind {lesbar(b)} €, die nicht privaten Posten ergeben aber "
                    f"{lesbar(gemeinde)} €. Darauf sind noch einmal {satz} % MwSt gerechnet, die Preise auf der Rechnung "
                    f"enthalten die MwSt aber schon. Übernommen ist {lesbar(gemeinde)}. Bitte mit der Person klären."]
        return [f"Fehler in der Erstattung: Erbeten sind {lesbar(b)} €, die nicht privaten Posten ergeben aber "
                f"{lesbar(gemeinde)} €. Übernommen ist {lesbar(gemeinde)}. Bitte mit dem Beleg vergleichen und mit der "
                "Person klären."]
    einzel[0]["betrag"] = str(b)
    if privat is not None:
        einzel[0]["posten_geklaert"] = True
    return [f"Auf dem Beleg steht die Bitte, {lesbar(b)} € zu erstatten. Die Rechnung lautet über {lesbar(werte[0])} €, "
            f"ein Teil ist wohl privat. Übernommen ist {lesbar(b)}. Bitte mit dem Beleg vergleichen."]


# „3 1316 Shelly App 1 19,32 € 19,32 € priv.“: Positionsnummer, …, Einzelpreis, Betrag, dahinter von Hand
_RECHNUNGSPOSTEN = re.compile(r"^\s*\d{1,3}\s+\S.*?\s(-?\d{1,5},\d{2})\s*€?\s+(-?\d{1,5},\d{2})\s*€?(.*)$")
_PRIVAT = re.compile(r"(?i)\bpri?v")
_STEUERSATZ = re.compile(r"(?i)(?:umsatzsteuer|mwst|ust)\D{0,10}(\d{1,2})\s*%")


def _privat_abziehen(text: str, rechnungsbetrag: Decimal) -> tuple[Decimal, int | None] | None:
    """(Summe der nicht als privat markierten Posten, Steuersatz) einer Rechnung, deren Posten von Hand mit „priv.“
    markiert sind. Ein Betrag von Hand hinter einem Posten („4,90 € 2,45 €“) gilt statt des gedruckten. Nur wenn die
    gedruckten Posten zusammen genau den Rechnungsbetrag ergeben: dann enthalten die Preise die MwSt schon."""
    gedruckt, gemeinde, privat = Decimal(0), Decimal(0), 0
    for zeile in text.splitlines():
        if not (m := _RECHNUNGSPOSTEN.match(zeile.replace("HAND:", " "))):
            continue
        betrag, rest = pruefung.betrag_lesen(m[2]), m[3]
        if betrag is None:
            continue
        gedruckt += betrag
        if _PRIVAT.search(rest):
            privat += 1
            continue
        von_hand = [b for t in re.findall(r"-?\d{1,5},\d{2}", rest) if (b := pruefung.betrag_lesen(t)) is not None]
        gemeinde += von_hand[-1] if von_hand else betrag
    if not privat or gedruckt != rechnungsbetrag or gemeinde <= 0:
        return None
    satz = int(s[1]) if (s := _STEUERSATZ.search(text)) else None
    return gemeinde, satz


_VORGANGSNUMMER = re.compile(r"(?i)(?:bestell|auftrag|order|rechnungs|beleg|vorgangs|online\s*bestellung|kunden?auftrag)"
                             r"[^\n\d]{0,25}\n?\s*(\d{6,})")


_ENDSUMME = re.compile(r"(?i)su[mn][mn]e|zu\s*zahlen|gesamt|total|endbetrag")
_KEINE_ENDSUMME = re.compile(r"(?i)zwischen|\bzws\b|mwst|netto|steuer|enth[äa]lt|gespart|erspart|vorteil|rabatt")
_NUR_BETRAG = re.compile(r"^\s*(\d{1,5},\d{2})\s*(?:€|eur)?\s*$", re.I)


def _endsummen(zeilen: list[str]) -> list[tuple[int, Decimal]]:
    """(Zeile, Betrag) je Endsumme, jeder Betrag nur beim ersten Mal. Der Betrag steht in der Zeile oder allein in
    der nächsten („Endsumme in €“ / „29,99“)."""
    enden: list[tuple[int, Decimal]] = []
    for j, z in enumerate(zeilen):
        z = z.split("HAND:", 1)[0]
        if not _ENDSUMME.search(z) or _KEINE_ENDSUMME.search(z):
            continue
        werte = betraege_ohne_abzug(z)
        if not werte and j + 1 < len(zeilen) and (m := _NUR_BETRAG.match(zeilen[j + 1])):
            werte = {pruefung.betrag_lesen(m[1])} - {None}
        if werte and max(werte) not in {w for _, w in enden}:
            enden.append((j, max(werte)))
    return enden


_ZAHLART = re.compile(r"(?i)girocard|karte|\bbar\b|ec-?cash|maestro|visa|mastercard|\belv\b|gegeben")


def _bezahlte_endsummen(zeilen: list[str]) -> list[Decimal]:
    """Endsummen, unter denen gleich die Zahlung steht: mit demselben Betrag („girocard 29,99“) oder mit Rückgeld.
    Jede ist das Ende eines Bons; eine Summe vor dem Aufrunden hat keine Zahlung darunter."""
    ende = []
    for j, w in _endsummen(zeilen):
        nah = [z.split("HAND:", 1)[0] for z in zeilen[j + 1:j + 5]]
        if any(_ZAHLART.search(z) and w in betraege_im_text(z) for z in nah) \
                or any(_ZAHLART.search(z) for z in nah) and any(_RUECKGELD.search(z) for z in nah):
            ende.append(w)
    return ende


def _bons_im_text(text: str) -> list[tuple[int, int, Decimal]] | None:
    """Mehrere Kassenbons in einer Abschrift: [(erste Zeile, Zeile danach, Endsumme)] je Bon, sonst None.

    Jeder Posten gehört zur nächsten Endsumme unter ihm. Getrennt wird zwischen zwei Endsummen an der letzten leeren
    Zeile (dort fängt meist der nächste Bon an), sonst zwei Zeilen unter der ersten. Sicher ist es nur, wenn die
    Posten jedes Teils genau seine Endsumme ergeben: dann ist es auch sicher ein zweiter Bon und nicht etwa eine
    Summe vor und nach dem Aufrunden."""
    zeilen = text.splitlines()
    enden = _endsummen(zeilen)
    if len(enden) < 2:
        return None
    schnitte = [0]
    for (j1, _), (j2, _) in zip(enden, enden[1:]):
        leer = [k for k in range(j1 + 1, j2) if not zeilen[k].strip()]
        schnitte.append(leer[-1] if leer else min(j1 + 2, j2))
    schnitte.append(len(zeilen))
    bons = []
    for k, (_, w) in enumerate(enden):
        von, bis = schnitte[k], schnitte[k + 1]
        posten = posten_lesen("\n".join(zeilen[von:bis]))["posten"]
        if not posten or sum(q["betrag"] for q in posten) != w:
            return None
        bons.append((von, bis, w))
    return bons


def bons_trennen(antwort: dict) -> list[str]:
    """Liegen zwei Kassenbons in einem Ausschnitt (eng nebeneinander gescannt), liest die KI oft nur einen. Jeder
    Bon bekommt hier seinen Teil der Abschrift (für Posten, Datum, Summe), ein übersehener kommt als eigener Beleg
    dazu, mit Rückfrage. Nur wenn die Posten jedes Bons genau seine Endsumme ergeben (siehe _bons_im_text) und
    wenigstens einer der gelesenen Beträge zu einem Bon passt."""
    einzel, abschrift, lesbar, hinweise = antwort.get("einzelbetraege", []), antwort.get("abschrift", []), \
        pruefung.betrag_lesbar, []
    for i, t in enumerate(abschrift):
        hier = [x for x in einzel if x.get("teile") == [i]]
        # ein Zettel über mehrere Ausschnitte: zu unsicher
        if not hier or any(i in x.get("teile", []) and x.get("teile") != [i] for x in einzel):
            continue
        bons = _bons_im_text(t or "")
        if not bons:
            # Probe geht nicht auf, aber mehr Endsummen mit Zahlung als gelesene Bons: nur fragen (Klaus, 21.12.2026)
            bezahlt = _bezahlte_endsummen((t or "").splitlines())
            if len(bezahlt) >= 2 and len(hier) < len(bezahlt):
                hinweise.append(f"Auf {_ort(antwort, i)} liegen wohl {len(bezahlt)} Kassenbons (Summen "
                                f"{', '.join(lesbar(w) for w in bezahlt)}), der OCR-Scan hatte sie gemeinsam eingelesen. "
                                "Die Posten lassen sich nicht sicher "
                                "zuordnen. Bitte mit dem Beleg vergleichen und einen fehlenden Bon von Hand eintragen.")
            continue
        frei, neu = list(hier), []
        for von, bis, w in bons:
            x = next((x for x in frei if pruefung.betrag_lesen(x.get("betrag")) == w), None)
            if x is None:
                neu.append((von, bis, w))
            else:
                frei.remove(x)
                x["bereich"] = [von, bis]
        if len(frei) == len(hier):
            continue  # kein gelesener Betrag passt zu einem Bon: lieber nichts ändern
        zeilen, ort = (t or "").splitlines(), _ort(antwort, i)  # vor dem Dazunehmen: sonst zählt der neue Bon mit
        vorbild = next(x for x in hier if x.get("bereich"))
        wort = next((w for w in pruefung.normalisiert(vorbild.get("beleg", "")).split() if len(w) > 2), "")
        for von, bis, w in neu:
            teil = zeilen[von:bis]
            ende = next((j for j, b in _endsummen(teil) if b == w), len(teil) - 1)
            tag = _datum_nahe(teil, ende)
            # derselbe Laden, wenn sein Name auch in diesem Teil steht; sonst ein neutraler Name zum Ändern
            name = vorbild["beleg"] if wort and wort in pruefung.normalisiert("\n".join(teil)) else "Kassenbon"
            _einfuegen(einzel, {"beleg": name, "betrag": str(w), "datum": tag, "typ": "kassenzettel", "teile": [i],
                                "bereich": [von, bis]}, i)
            hinweise.append(f"Auf {ort} liegen {len(bons)} Kassenbons, der OCR-Scan hatte sie gemeinsam eingelesen. "
                            f"Dazugenommen ist „{pruefung.einzeilig(name)}“ "
                            f"über {lesbar(w)}{f' vom {date.fromisoformat(tag):%d.%m.%Y}' if tag else ''}: seine Posten "
                            "ergeben genau seine Endsumme. Bitte mit dem Beleg vergleichen.")
    return hinweise


def gleicher_einkauf_entfernen(antwort: dict) -> list[str]:
    """Ein Einkauf, mehrfach belegt: Rechnung, Bestellbestätigung (auch doppelt) und Kassenbon über denselben
    Betrag mit derselben Bestell- oder Belegnummer. Er zählt nur einmal, der erste Beleg bleibt. Gleicher Betrag
    allein reicht nicht (zwei gleiche Einkäufe gibt es), ebenso wenig eine Telefon- oder Steuernummer: die Nummer
    muss bei mindestens einem der Belege hinter „Bestellnummer“, „Beleg-Nr.“ o. ä. stehen."""
    einzel, abschrift, hinweise = antwort.get("einzelbetraege", []), antwort.get("abschrift", []), []
    for x in list(einzel):
        if x not in einzel:
            continue
        text_x, betrag = "\n".join(_teile_von(x, abschrift)), pruefung.betrag_lesen(x.get("betrag"))
        if betrag is None or not text_x:
            continue
        for y in [y for y in einzel if y is not x and pruefung.betrag_lesen(y.get("betrag")) == betrag]:
            text_y = "\n".join(_teile_von(y, abschrift))
            if set(y.get("teile", [])) & set(x.get("teile", [])):
                continue
            nummern = {m for t in (text_x, text_y) for m in _VORGANGSNUMMER.findall(t)}
            if not any(re.search(rf"(?<!\d){n}(?!\d)", text_x) and re.search(rf"(?<!\d){n}(?!\d)", text_y)
                       for n in nummern):
                continue
            einzel.remove(y)
            hinweise.append(f"„{pruefung.einzeilig(y.get('beleg', ''))}“ über {pruefung.betrag_lesbar(betrag)} hat dieselbe "
                            f"Bestell- oder Belegnummer wie „{pruefung.einzeilig(x.get('beleg', ''))}“: derselbe Einkauf, "
                            "er zählt nur einmal.")
    return list(dict.fromkeys(hinweise))


def aufstellung_entfernen(antwort: dict) -> list[str]:
    """Eine Notiz, die die übrigen Belege nur auflistet und zusammenrechnet („Beleg 1 35,60 … Summe 86,59“), ist
    kein eigener Kassenzettel, auch wenn die KI sie dafür hält. Erkannt daran, dass mindestens zwei Beträge der
    anderen Belege darin stehen und ihre Summe die der anderen ist oder sie alle aufzählt."""
    einzel, abschrift = antwort.get("einzelbetraege", []), antwort.get("abschrift", [])
    if len(einzel) < 3:
        return []
    for x in einzel:
        betrag, teile = pruefung.betrag_lesen(x.get("betrag")), _teile_von(x, abschrift)
        if betrag is None or not teile:
            continue
        andere = [b for y in einzel if y is not x and (b := pruefung.betrag_lesen(y.get("betrag"))) is not None]
        text = "\n".join(teile)
        genannt = sum(1 for b in andere if pruefung.betrag_lesbar(abs(b)) in text)
        # alle aufgezählt, oder bis auf einen (dann ist meist einer verlesen: die Rückfrage unten zeigt es)
        if genannt < 2 or not (betrag == sum(andere) or genannt >= max(2, len(andere) - 1)):
            continue
        einzel.remove(x)
        antwort.setdefault("ersetzt", []).append(str(betrag))  # die Summe der Aufstellung fehlt nicht als Zettel
        lesbar = pruefung.betrag_lesbar
        if betrag == sum(andere):
            return [f"Eine Notiz zählt die Belege nur auf (Summe {lesbar(betrag)}); sie ist kein eigener Beleg."]
        return [f"Eine Notiz zählt die Belege auf und nennt die Summe {lesbar(betrag)}, die Belege ergeben aber "
                f"{lesbar(sum(andere))}. Bitte mit den Zetteln vergleichen."]
    return []


_GESAMT_NOTIZ = re.compile(r"(?i)gesamt|summe|insgesamt|zusammen")


def gesamt_notiz_entfernen(antwort: dict) -> list[str]:
    """Ein Zettel von Hand, auf dem außer Text nur „Gesamt: 101,45 €“ steht, ist kein Beleg, sondern die
    Kontrollsumme. Er fällt weg; gesamt_pruefen vergleicht die Summe am Ende mit den Belegen."""
    einzel, abschrift = antwort.get("einzelbetraege", []), antwort.get("abschrift", [])
    if len(einzel) < 2:
        return []
    for x in list(einzel):
        betrag, teile = pruefung.betrag_lesen(x.get("betrag")), _teile_von(x, abschrift)
        text = "\n".join(teile)
        if betrag is None or not teile or set(betraege_im_text(text)) != {betrag} or posten_lesen(text)["posten"]:
            continue
        if not any(_GESAMT_NOTIZ.search(z) and betrag in betraege_im_text(z) for z in text.splitlines()):
            continue
        # Ein Kassenzettel mit nur „Summe 23,40“ hat ein Datum oder seinen Laden im Text; die Notiz nicht, die KI
        # nennt sie nur „Kassenzettel“ o. Ä.
        woerter = set(re.split(r"[\W_]+", pruefung.normalisiert(text)))
        if x.get("datum") or _namenswoerter(x.get("beleg", "")) & woerter:
            continue
        if not any(y is not x and pruefung.betrag_lesen(y.get("betrag")) is not None for y in einzel):
            continue
        einzel.remove(x)
        antwort.setdefault("ersetzt", []).append(str(betrag))
        antwort["gesamt_notiz"] = str(betrag)
        return []
    return []


def gesamt_pruefen(antwort: dict) -> list[str]:
    """Die Gesamtsumme von Hand (gesamt_notiz_entfernen) gegen die Belege, nachdem Striche eingerechnet sind."""
    gesamt = pruefung.betrag_lesen(antwort.get("gesamt_notiz"))
    werte = [pruefung.betrag_lesen(x.get("betrag")) for x in antwort.get("einzelbetraege", [])]
    if gesamt is None or not werte or None in werte or sum(werte) == gesamt:
        return []
    lesbar = pruefung.betrag_lesbar
    return [f"Von Hand steht als Gesamtsumme {lesbar(gesamt)} €, die Belege ergeben aber {lesbar(sum(werte))} €. "
            f"Übernommen ist {lesbar(sum(werte))}. Bitte mit dem Beleg vergleichen und mit der Person klären."]


def _datum_oder_none(text: str, form: str) -> date | None:
    try:
        return datetime.strptime(text, form).date()
    except ValueError:
        return None


def _tag_im_text(tag: date, text: str) -> bool:
    """Steht dieses Datum im Text, auch als „7.3.25“, „07. 03. 2025“ oder „2025-03-07“?"""
    if tag.isoformat() in text:
        return True
    # auch „21,2,25“: so liest die Texterkennung ein Datum von Hand manchmal (auswertung.kollekte_datum kennt es auch)
    muster = rf"(?<!\d)0?{tag.day}\s*[./,-]\s*0?{tag.month}\s*[./,-]\s*(?:{tag.year}|{tag.year % 100:02d})(?!\d)"
    return bool(re.search(muster, text))


def mit_abschrift_vergleichen(antwort: dict) -> tuple[list[str], set[date]]:
    """(Rückfragen, Daten, die wirklich dastehen). Das Modell erfindet beim Zuordnen manchmal etwas."""
    teile = antwort.get("abschrift", [])
    text = "\n".join(teile)
    fragen, tage = [], set()
    for x in antwort.get("einzelbetraege", []):
        betrag = pruefung.betrag_lesen(x["betrag"])
        if betrag is not None and str(betrag) not in antwort.get("berechnet", []) \
                and not any(s in text for s in _schreibweisen(betrag)):
            fragen.append(f"Den Betrag {pruefung.betrag_lesbar(betrag)} hat die KI vermutet, er steht so nicht in ihrer "
                          "Abschrift. Bitte mit dem Beleg vergleichen.")
        tag = datum_lesen(x["datum"])
        beleg = pruefung.einzeilig(x.get("beleg", ""))
        if tag and _tag_im_text(tag, text):
            tage.add(tag)
        elif tag:  # steht nirgends: erfunden (oder vom abgeschnittenen Rand geraten), also weg (Klaus, 20.12.2026)
            x["datum"] = ""
            antwort.setdefault("info", []).append(
                f"Bei „{beleg}“ ist kein Datum zu erkennen. Die KI hatte {tag:%d.%m.%Y} genannt, das steht so nicht "
                "auf dem Zettel. Bitte das Datum selbst nachsehen.")
        elif antwort.get("art") != "kollekte":  # bei der Kollekte steht das Datum auf der Zählliste
            antwort.setdefault("info", []).append(f"Bei „{beleg}“ ist kein Datum zu erkennen. Bitte das Datum selbst "
                                                  "nachsehen.")
    liste = [b for x in antwort.get("einzelbetraege", []) if (b := pruefung.betrag_lesen(x["betrag"])) is not None]
    gelesen = set(liste)
    belegt = {i for x in antwort.get("einzelbetraege", []) for i in x.get("teile", [])}
    gefordert = auswertung.geforderter_betrag(text)
    alle = sorted(betraege_im_text(text))
    # Beträge neben „Rückgeld“: in der Zeile selbst oder direkt davor oder danach, weil die KI Spalten
    # manchmal untereinander abschreibt.
    zeilen = text.splitlines()
    rueck = {b for i, z in enumerate(zeilen) if re.search(r"(?i)r[üu]e?ckgeld|wechselgeld|zur[üu]ck", z)
             for nah in ([z] if betraege_im_text(z) else zeilen[max(0, i - 1):i + 2]) for b in betraege_im_text(nah)}
    for b in sorted(gelesen):
        # Summe + Rückgeld = gegeben: dann ist der Betrag das gegebene Geld, nicht die Summe.
        paare = [(x, y) for x in alle for y in rueck if x + y == b and b not in (x, y)]
        if paare:
            x, y = paare[0]
            fragen.append(f"Ist {pruefung.betrag_lesbar(b)} wirklich die Summe? Auf dem Zettel stehen auch "
                          f"{pruefung.betrag_lesbar(x)} und {pruefung.betrag_lesbar(y)}, zusammen genau "
                          f"{pruefung.betrag_lesbar(b)}. Das könnte das gegebene Geld sein. Bitte mit dem Beleg vergleichen.")
    for i, teil in enumerate(teile, 1):
        gedruckt = "\n".join(z.split("HAND:", 1)[0] for z in teil.splitlines())
        if re.search(r"(?i)\bscheine\b", teil) and re.search(r"(?i)\bm[üu]nzen\b", teil):
            continue  # Zählliste einer Kollekte: „Gesamt“ je Scheine und Münzen prüft auswertung.kollekte_pruefen
        # Summe mit abgehobenem Bargeld oder durch den Betrag von Hand ersetzt: kein fehlender Zettel
        mit_bargeld = {g + y for g in gelesen for y in _auszahlungen(gedruckt)} | \
            {b for x in antwort.get("ersetzt", []) if (b := pruefung.betrag_lesen(x)) is not None}
        # „insgesamt 30,00 €“ in einer Mail zu mehreren Zetteln: kein Zettel stammt von hier, keine Posten stehen da,
        # und der Betrag ist genau die Summe aller. Ein Kassenzettel mit zufällig derselben Summe hätte Posten.
        if len(liste) > 1 and i - 1 not in belegt and not posten_lesen(teil)["posten"]:
            mit_bargeld = mit_bargeld | {sum(liste)}
        # Steht eine Summe in der Abschrift, die beim Zuordnen verloren ging, fehlt wohl ein ganzer Zettel.
        for zeile in gedruckt.splitlines():
            # „Gesamter Preisvorteil 3,50 gespart“ ist keine Summe. In der MwSt-Tabelle („Summe 4,94 70,61 75,55“)
            # zählt nur der größte Betrag, das ist brutto; MwSt und Netto sind keine eigenen Zettel. Eine
            # „Zwischensumme (netto)“ oder Steuerzeile ist kein Endbetrag.
            if re.search(r"(?i)summe|gesamt|endbetrag|zu zahlen|rechnungsbetrag", zeile) \
                    and not re.search(r"(?i)gespart|vorteil|rabatt|ersparnis|erspart|sparen", zeile) \
                    and not re.search(r"(?i)zwischen|\bzws\b|titelsumme|netto|mwst|umsatzsteuer|\bust\b", zeile):
                # „Summe 28,73 m²“ in einem Aufmaß ist eine Fläche, kein Geld
                zeile = re.sub(r"\d[\d.,]*\s*" + ki.MASS, " ", zeile, flags=re.I)
                for b in {max(betraege_ohne_abzug(zeile), default=None)} - {None} - gelesen - mit_bargeld:
                    # Nur eine Rechnung: kleinere Beträge auf ihren Seiten sind Zwischensummen. Größere auch, wenn sie
                    # ausdrücklich nur um den eingetragenen Teil bittet (Klaus, 23.12.2026).
                    if antwort.get("art") == "rechnung" and len(liste) == 1 and i - 1 in belegt \
                            and (b < liste[0] or gefordert == liste[0]):
                        continue
                    fragen.append(f"Auf {_ort(antwort, i - 1)} steht die Summe {pruefung.betrag_lesbar(b)}, sie fehlt aber in den "
                                  "Einzelbeträgen. Hat die KI einen Kassenzettel ausgelassen? Bitte mit dem Beleg vergleichen.")
        # „Der Rechnungsbetrag wurde am … per PayPal beglichen“ meldet die Zahlung, das ist keine Summe ohne Betrag
        if any(re.search(r"(?i)summe|gesamt|total|endbetrag|zu zahlen|rechnungsbetrag", z)
               and not re.search(r"(?i)beglichen|bezahlt|gezahlt|[üu]berwiesen|abgebucht|eingezogen", z)
               for z in gedruckt.splitlines()) \
                and not betraege_im_text(gedruckt):
            fragen.append(f"Auf {_ort(antwort, i - 1)} steht eine Summe, aber kein lesbarer Betrag. Fehlt ein Kassenzettel "
                          "in den Einzelbeträgen? Bitte mit dem Beleg vergleichen.")
    return fragen, tage


_KEIN_NAME = {"gesamt", "summe", "betrag", "bitte", "danke", "insgesamt", "zusammen", "euro", "eur", "bar", "quittung",
              "beleg", "belege", "kassenzettel", "erstattung", "überweisung", "ueberweisung", "einkauf"}
_NAMENSTEILCHEN = {"von", "van", "de", "der", "den", "zu", "zum", "di", "da", "la", "le", "und", "u."}
# Wörter von Notizen, die die Texterkennung auch verlesen liefert („Rüdkgabe“): ähnlich geschrieben ist kein Name.
_KEIN_NAME_AEHNLICH = ("rückgabe", "retoure", "rückgeld", "wechselgeld", "gutschrift", "erstattung", "überweisung",
                       "kassenzettel", "quittung", "insgesamt", "zusammen", "ausgaben", "material")


def _kein_name_wort(wort: str) -> bool:
    w = wort.lower().strip(".,=-")
    return w in _KEIN_NAME or len(w) >= 6 and bool(difflib.get_close_matches(w, _KEIN_NAME_AEHNLICH, n=1, cutoff=0.8))


def _wie_ein_name(text: str) -> bool:
    woerter = pruefung.einzeilig(text).strip(" -.").split()
    if not 1 <= len(woerter) <= 4 or re.search(r"\d", text):
        return False
    for w in woerter:
        if _kein_name_wort(w):
            return False
        if w.lower() not in _NAMENSTEILCHEN and re.match(r"[a-zäöüß]", w) and len(w) >= 3:
            return False  # klein geschriebenes Wort: Satz oder Anlass, kein Name
    return True


def ist_eigene_organisation(name: str, eigen: str) -> bool:
    """Ist „name“ die eigene Gemeinde (der Auftraggeber der Überweisungen)? Etwa die Anschrift oben auf einer
    Rechnung, die die KI für den Aussteller hält. Mindestens zwei längere Wörter gleich, oder alle."""
    woerter = lambda t: {w for w in re.split(r"[\W_]+", pruefung.normalisiert(t)) if len(w) >= 4}
    a, b = woerter(name), woerter(eigen)
    return bool(a and b) and (len(a & b) >= 2 or a <= b)


_MAIL_VON = re.compile(r"(?im)^\s*von\s*:\s*\"?([^<\n\"]*?)\"?\s*(?:<[^>\n]*>|\S+@\S+)?\s*$")
_MAIL_GRUSS = re.compile(r"(?i)\b(?:liebe|viele|herzliche|beste|freundliche)\s+gr[üu](?:ß|ss)e\b[\s,!.]*\n\s*"
                         r"([A-ZÄÖÜ][^\n/,;!.<@]{1,40})")


def mail_absender(antwort: dict) -> list[str]:
    """Ausgedruckte Mail („Betreff: … Von: Erika Muster <e.muster@example.org> …“) unter dem Kassenzettel: wer
    sie geschickt hat, hat meist ausgelegt. Der Name aus „Von:“, dann der unter dem Gruß. Nur gedruckter Text."""
    namen = []
    for teil in antwort.get("abschrift", []):
        text = "\n".join(z.split("HAND:", 1)[0] for z in (teil or "").splitlines())
        if not re.search(r"(?im)^\s*betreff\s*:", text):
            continue
        namen += [m[1].strip() for m in _MAIL_VON.finditer(text)]
        namen += [m[1].strip() for m in _MAIL_GRUSS.finditer(text)]
    return [n for n in namen if re.search(r"[A-Za-zÄÖÜäöüß]{2}", n) and "@" not in n]


def namen_auf_dem_zettel(antwort: dict, alle: bool = False) -> list[str]:
    """Namen von Hand, wahrscheinlichster Empfänger zuerst: der nach „von“, dann der der KI, dann alle übrigen.
    Zuletzt ein gedruckter „Einkäufer:“, den es so etwa bei Großmärkten mit Kundenkarte gibt."""
    hand = [z.split("HAND:", 1)[1].strip() for t in antwort.get("abschrift", []) for z in (t or "").splitlines()
            if "HAND:" in z]
    text = "\n".join(hand)
    nach_von = [m.group(1) for m in re.finditer(r"(?i)\bvon\b\s*:?\s*\n?\s*([^\n/,;]+)", text)]
    teile = [t for z in hand for t in re.split(r"(?i)\b(?:von|für|fuer|an|ausgelegt)\b|[/,;:]", z)]
    namen = []
    gekauft = ki.einkaeufer("\n".join(t or "" for t in antwort.get("abschrift", [])))
    # Die KI nimmt manchmal den Inhaber aus dem Ladennamen („Buchladen E. Muster“) als Person. Steckt der Name
    # ganz im Namen eines Belegs, ist es das Geschäft, nicht wer das Geld bekommt.
    laeden = [f" {pruefung.normalisiert(x.get('beleg', ''))} " for x in antwort.get("einzelbetraege", [])]
    person = antwort.get("person", "")
    if not alle and any(_kein_name_wort(w) for w in person.split()):
        person = ""  # „Rüdkgabe“ (Rückgabe, verlesen) ist kein Name
    woerter = pruefung.normalisiert(person).split()
    if woerter and any(all(f" {w} " in laden for w in woerter) for laden in laeden):
        person = ""
    # Gruß unter der Notiz („Liebe Grüße / Heiko“): wer schreibt, hat ausgelegt
    gruss = [m.group(1) for m in re.finditer(r"(?i)\b(?:gr[üu](?:ß|ss)e?n?|gru(?:ß|ss)|\blg\b|\bvg\b|mfg)\b[\s,!.]*"
                                             r"\n?\s*([A-ZÄÖÜ][^\n/,;!.]*)", text)]
    # Steht der Name der KI nur gedruckt da (etwa der Pächter im Kopf des Kassenzettels) und gibt es eine Notiz
    # von Hand, kommt er hinter die Namen von Hand. Ohne Notiz bleibt er vorn (Rechnung an jemanden, der bezahlt hat).
    hand_text = f" {pruefung.normalisiert(text)} "
    gedruckt = f" {pruefung.normalisiert(chr(10).join(z.split('HAND:', 1)[0] for t in antwort.get('abschrift', []) for z in (t or '').splitlines()))} "
    hinten = ""
    if woerter and hand and not all(f" {w} " in hand_text for w in woerter) \
            and all(f" {w} " in gedruckt for w in woerter):
        person, hinten = "", person
    # „Hallo Klaus,“ ist die Anrede an die Kasse, kein Name dessen, der das Geld bekommt
    teile = [t for t in teile if not re.match(r"(?i)\s*(hallo|hi|liebe[rs]?|guten\s+tag|sehr\s+geehrte)\b", t)]
    # Übrige Handschrift ist nur ein Name, wenn sie so aussieht: „Allianzgebets frühstück“ (der Anlass) und
    # „Gesamt: 98,32 €“ sind keiner
    # (mit alle=True bleibt alles, für die Suche nach einem schwer lesbaren Nachnamen mitten im Satz)
    teile = [t for t in teile if alle or _wie_ein_name(t)]
    for n in [*nach_von, *gruss, person, *teile, hinten, *mail_absender(antwort), gekauft]:
        n = pruefung.einzeilig(n).strip(" -")
        if re.search(r"[A-Za-zÄÖÜäöüß]{2}", n) and n not in namen:
            namen.append(n)
    return namen


def personen_im_text(personen: list[Person], antwort: dict) -> list[Person]:
    """Personen aus der Empfängerliste, deren voller Name (alle Wörter, mindestens zwei) irgendwo in der Abschrift
    steht, auch gedruckt, etwa als Anschrift einer Rechnung."""
    alles = "\n".join(t or "" for t in antwort.get("abschrift", []))
    # Wer „i.A.“ unterschreibt (etwa unter einem Prüfvermerk), hat geprüft, nicht bezahlt
    alles = re.sub(r"(?i)\bi\.\s?A\.[^\n]*", "", alles)
    text = f" {pruefung.normalisiert(alles)} "
    treffer = []
    for p in personen:
        woerter = pruefung.normalisiert(p.name).split()
        if len(woerter) >= 2 and all(f" {w} " in text for w in woerter):
            treffer.append(p)
    return treffer


def nachname_vermuten(personen: list[Person], namen: list[str]) -> tuple[Person | None, str]:
    """(vermutete Person, Text von Hand, in dem ihr Nachname steht). Für schwer lesbare Handschrift: ein Wort, das
    einem Nachnamen aus der Liste sehr ähnlich ist („Musterman“ statt „Mustermann“). Nur eindeutig, nur vermutet."""
    treffer: dict[str, tuple[Person, str]] = {}
    for n in namen:
        for w in pruefung.normalisiert(n).split():
            for p in personen:
                nachname = (pruefung.normalisiert(p.name).split() or [""])[-1]
                if len(w) >= 5 and len(nachname) >= 5 and difflib.SequenceMatcher(None, w, nachname).ratio() >= 0.8:
                    treffer.setdefault(p.name, (p, n))
    return next(iter(treffer.values())) if len(treffer) == 1 else (None, "")


def person_suchen(personen: list[Person], name: str, iban: str) -> tuple[Person | None, Person | None]:
    """(sicher erkannt, nur vermutet). Vermutetes wird nie ohne Nachfrage übernommen."""
    def woerter(text: str) -> list[str]:
        return pruefung.normalisiert(text).split()

    def aehnlich(p: Person) -> float:
        a, b = woerter(name), woerter(p.name)
        if not a:
            return 0
        ganz = difflib.SequenceMatcher(None, " ".join(sorted(a)), " ".join(sorted(b))).ratio()
        # „Erika M.“, „Mustermann“: jedes gelesene Wort passt zum Anfang eines Namensworts.
        teile = all(any(w.startswith(x) for w in b) for x in a) and max(map(len, a)) > 2
        return max(ganz, 0.85 if teile else 0)

    genau = [p for p in personen if woerter(name) and sorted(woerter(p.name)) == sorted(woerter(name))]
    ueber_iban = [p for p in personen if iban and p.iban == iban]
    if len(ueber_iban) == 1 and (not name or aehnlich(ueber_iban[0]) >= 0.7):
        return ueber_iban[0], None
    if len(genau) == 1 and not ueber_iban:
        return genau[0], None
    if ueber_iban:
        return None, ueber_iban[0]
    rang = sorted(((aehnlich(p), i) for i, p in enumerate(personen)), reverse=True)
    if rang and rang[0][0] >= 0.7 and (len(rang) == 1 or rang[0][0] - rang[1][0] > 0.05):
        return None, personen[rang[0][1]]
    return None, None


# --- Doppelte finden ---------------------------------------------------------


@dataclass
class Merkmale:
    """Woran man denselben Beleg wiedererkennt."""

    betraege: set[Decimal] = field(default_factory=set)
    tage: set[date] = field(default_factory=set)
    namen: list[str] = field(default_factory=list)  # Rechnungssteller, Person; bei einem einzigen Zettel auch das Geschäft
    nummer: str = ""
    # Bei mehreren Zetteln je Zettel (Betrag, Datum, Geschäft): Betrag und Name oder Datum müssen vom selben Zettel
    # sein. Sonst passt bei zehn Bons fast jede Rechnung, irgendein Betrag und irgendein Name stehen immer darin.
    zettel: list[tuple[Decimal, date | None, str]] = field(default_factory=list)

    def treffer(self, text: str, betraege: set[Decimal]) -> str:
        """Grund, warum ein Text zum selben Beleg gehört, sonst leer."""
        return self._treffer(text, betraege)[0]

    @staticmethod
    def _tag_da(t: date, text: str) -> bool:
        return f"{t:%d.%m.%Y}" in text or f"{t:%d.%m.%y}" in text or t.isoformat() in text

    @staticmethod
    def _name_da(name: str, vorhanden: set[str]) -> str:
        """Die Wörter des Namens, wenn alle im Text stehen, sonst leer. Wörter, die in fast jeder Rechnung stehen
        („Netto“ ist auch ein Laden, „GmbH“, „Deutschland“), unterscheiden nichts und zählen nicht."""
        woerter = {w for w in pruefung.normalisiert(name).split() if len(w) > 3} - _ALLERWELTSWORT
        return " ".join(sorted(woerter)) if woerter and woerter <= vorhanden else ""

    def _treffer(self, text: str, betraege: set[Decimal]) -> tuple[str, str]:
        """(Grund, der Name, über den es passt, oder "")."""
        glatt = pruefung.normalisiert(text)
        eng = glatt.replace(" ", "")
        nummer = pruefung.normalisiert(self.nummer).replace(" ", "")
        if len(nummer) >= 4 and re.search(r"\d", nummer) and re.search(rf"(?<!\d){nummer}(?!\d)", eng):
            return "gleiche Rechnungsnummer", ""
        gleich = self.betraege & betraege
        if not gleich:
            return "", ""
        lesbar, vorhanden = pruefung.betrag_lesbar, set(glatt.split())
        if len(self.zettel) > 1:
            for b, t, name in self.zettel:
                if b not in betraege:
                    continue
                if t and self._tag_da(t, text):
                    return f"Betrag {lesbar(b)} und Datum {t:%d.%m.%Y} wie bei „{pruefung.einzeilig(name)}“", ""
                if wer := self._name_da(name, vorhanden):
                    return f"Betrag {lesbar(b)} und Name „{pruefung.einzeilig(name)}“", wer
        elif any(self._tag_da(t, text) for t in self.tage):
            return f"gleicher Betrag {lesbar(min(gleich))} und gleiches Datum", ""
        for name in self.namen:
            if wer := self._name_da(name, vorhanden):
                return f"gleicher Betrag {lesbar(min(gleich))} und gleicher Name „{pruefung.einzeilig(name)}“", wer
        return "", ""


_ALLERWELTSWORT = {"netto", "brutto", "gmbh", "deutschland", "rechnung", "summe", "gesamt", "betrag", "filiale",
                   "kasse", "markt", "handel", "service", "gesellschaft", "kunde", "datum", "euro", "steuer"}


_BETRAG = re.compile(r"(?<![\d.,])\d{1,3}(?:\.\d{3})+,\d{2}(?!\d)|(?<![\d.,])\d+[.,]\d{2}(?![\d.]\d)")
# Ganze Euro ohne Cent, aber mit Währung oder Strich dahinter: „130€“, „130 EUR“, „130,-“
_GANZE_EURO = re.compile(r"(?<![\d.,])(\d{1,6})(?=\s*(?:€|EUR\b|Euro\b|,-|,–))")


def betraege_im_text(text: str) -> set[Decimal]:
    return {b for t in _BETRAG.findall(text) if (b := pruefung.betrag_lesen(t))} | \
        {Decimal(t).quantize(Decimal("0.01")) for t in _GANZE_EURO.findall(text) if int(t)}


def _ohne_abzug(text: str) -> str:
    """Ohne Beträge mit Minus davor, etwa „Ersparnis -0,60“ oder „Zurück Bar: -0,01“."""
    return re.sub(r"[-−–]\s*(?:\d{1,3}(?:\.\d{3})+|\d+)[.,]\d{2}(?!\d)", " ", text)


def betraege_ohne_abzug(text: str) -> set[Decimal]:
    """Beträge, die eine Summe sein können: Abzüge mit Minus zählen nicht."""
    return betraege_im_text(_ohne_abzug(text))


def _pdf_text(inhalt: bytes) -> str:
    with auswertung._PDFIUM:
        pdf = pdfium.PdfDocument(inhalt)
        try:
            teile = []
            for i in range(min(len(pdf), 10)):
                seite = pdf[i]
                textseite = seite.get_textpage()
                teile.append(textseite.get_text_bounded())
                textseite.close()
                seite.close()
            return "\n".join(teile)
        finally:
            pdf.close()


class Vergleich:
    """Sucht denselben Beleg in fertigen PDFs, erledigten Belegen und offenen Mails."""

    def __init__(self, freigabe: Freigabe):
        self.f = freigabe
        self._texte: dict[object, str] = {}  # nur im Speicher
        self._schloss = threading.Lock()

    def _text(self, schluessel, lesen) -> str:
        with self._schloss:
            if schluessel not in self._texte:
                try:
                    self._texte[schluessel] = lesen()
                except Exception as fehler:
                    log.info("Vergleich: Datei nicht lesbar (%s)", type(fehler).__name__)
                    self._texte[schluessel] = ""
            return self._texte[schluessel]

    def suchen(self, m: Merkmale, erledigte: list[dict], mails: list[Mail], heute: date) -> list[str]:
        """Meldungen zu möglichen Doppelten. Ältere Belege als der Kassenzettel scheiden aus."""
        if not m.betraege and not m.nummer:
            return []
        ab = min(m.tage) if m.tage else heute - OHNE_DATUM
        meldungen: dict[str, tuple[str, str]] = {}  # Schlüssel → (Meldung, Name, über den es passt)
        for b in erledigte:
            d = b["daten"] or {}
            if not d or b["am"][:10] < ab.isoformat():
                continue
            text = " ".join([b["name"], d.get("empfaenger", ""), d.get("rechnungsnummer", ""),
                             *(n for n, _ in d.get("einzel", [])), *d.get("belegdaten", [])])
            zahlen = {pruefung.betrag_lesen(x) for x in [d.get("betrag"), *(x for _, x in d.get("einzel", []))]} - {None}
            grund, wer = m._treffer(text, zahlen)
            if grund:
                meldungen[b["name"]] = (f"Schon als Beleg {ablage.nummer_von(b['name'])} erledigt? ".replace("  ", " ") +
                                        f"{b['name']} ({grund}).", wer)
        for jahr, name in self._namen(ab, heute):
            if name not in meldungen:
                text = self._text((jahr, name), lambda: _pdf_text(self._lesen(jahr, name)))
                grund, wer = m._treffer(f"{name}\n{text}", betraege_im_text(text))
                if grund:
                    meldungen[name] = (f"Schon in der Dokumentenablage? {name} ({grund}).", wer)
        for mail in mails:
            text = self._text(mail.kennung, lambda: "\n".join(
                [mail.absender, mail.betreff, mail.text,
                 *(_pdf_text(a.inhalt) for a in mail.anhaenge if a.typ == "pdf")]))
            grund, wer = m._treffer(text, betraege_im_text(text))
            if grund:
                meldungen[mail.kennung] = (f"Auch als ungelesene Mail da? „{mail.betreff}“ von {mail.absender} "
                                           f"({grund}).", wer)
        # Ein Name, der zu vielen Belegen passt (etwa der des Kassierers, der überall steht), unterscheidet nichts:
        # zusammen mit einem häufigen Betrag wie 5,00 wäre sonst fast jeder Beleg „schon vorhanden“.
        wie_oft = Counter(wer for _, wer in meldungen.values() if wer)
        return [text for text, wer in meldungen.values() if not wer or wie_oft[wer] <= MAX_GLEICHER_NAME]

    def _lesen(self, jahr: int, name: str) -> bytes:
        ort = self.f.beleg_ort(name)  # auch in einem früheren Belegordner
        return ort.read_bytes() if ort else self.f.beleg_lesen(jahr, name)

    def _namen(self, ab: date, heute: date) -> list[tuple[int, str]]:
        liste = []
        for jahr in range(heute.year, max(ab.year, heute.year - 1) - 1, -1):
            try:
                namen = ablage.neueste_zuerst([self.f.belegnamen_alle(jahr)], self.f.belegnummer_muster)
            except (OSError, FreigabeFehler):
                continue
            for name in namen:
                if name.lower().endswith(".pdf") and name[4:10] >= f"{ab:%y%m%d}":
                    liste.append((jahr, name))
        return liste[:MAX_VERGLEICH]


# --- PDF ---------------------------------------------------------------------


def beleg_pdf(inhalt: bytes, zahlung: girocode.Zahlung | None, nummer: int | None,
              posten: list[tuple[str, str]] | None = None, **seite) -> bytes:
    """Der Scan selbst, bei einer Zahlung mit der Überweisungsseite am Ende, darauf auch die Einzelbeträge."""
    if not zahlung:
        return inhalt
    try:
        schreiber = pypdf.PdfWriter()
        ablage.pdf_anhaengen(schreiber, inhalt)
        ablage.pdf_anhaengen(schreiber, ablage.ueberweisungsseite(zahlung, nummer, posten, **seite))
        puffer = io.BytesIO()
        schreiber.write(puffer)
    except Exception as fehler:
        log.warning("Scan nicht ergänzbar (%s)", type(fehler).__name__)
        raise ablage.AblageFehler("An diesen Scan lässt sich keine Seite anhängen. Es wurde nichts geändert. "
                                  "Ohne den Haken bei „Überweisen“ bekommt er Nummer und Namen, aber keinen QR-Code.") from None
    return puffer.getvalue()
