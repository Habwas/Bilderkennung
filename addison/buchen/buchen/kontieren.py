"""Aus einem gelesenen Beleg einen Buchungsvorschlag machen und ihn prüfen.

Gebucht wird immer: Aufwandskonto (Soll) an Kreditor (Haben), bei Kassenbons an das Barkonto, bei Ausgangsrechnungen
Debitor (Soll) an Erlöskonto (Haben). Gutschriften drehen Soll und Haben um. Alle Beträge sind brutto.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal

from .lesen import normal, tag, zahl

CENT = Decimal("0.02")  # so weit dürfen gerundete Beträge auseinanderliegen
NULL = Decimal("0.00")
# DATEV-Steuerschlüssel für Konten ohne eigenen Steuerschlüssel: (Verkauf?, Satz)
SCHLUESSEL = {(False, Decimal(19)): "9", (False, Decimal(7)): "8", (True, Decimal(19)): "3", (True, Decimal(7)): "2"}
# Geld-, Steuer- und Bestandskonten. „Wareneingang 19 % Vorsteuer“ und „Bankgebühren“ gehören nicht dazu.
_KEIN_AUFWAND = re.compile(r"(?i)^(?:\w+ )?(?:vorsteuer|umsatzsteuer)|\bbank\b|\bkasse\b|sparkasse|verrechnung|geldtransit|paypal|kreditkarte|skonti|skonto"
                           r"|vortrag|vorträge|verbindlichk|forderung|durchlaufend")
_ERLOES = re.compile(r"(?i)erlös|umsätze|einnahme|ertrag|erträge")
_FUELLWORT = set("gmbh ag kg kgaa ug haftungsbeschraenkt ohg gbr mbh co ek ev se und der die das deutschland germany inh inhaber herr frau firma gesellschaft".split())
_SONDERFALL = [
    (r"reverse.?charge|§\s*13\s*b|steuerschuldnerschaft|innergemeinschaftlich|intra.?community", "Steuerschuld beim Empfänger oder EU-Lieferung: von Hand buchen"),
    (r"abschlagsrechnung|anzahlungsrechnung|schlussrechnung|abschlagszahlung", "Anzahlung, Abschlag oder Schlussrechnung: bitte prüfen"),
    (r"bewirtung|trinkgeld|restaurant|gaststätte|gasthaus|pizzeria", "Mögliche Bewirtung: Abzug und Aufteilung prüfen"),
    (r"differenzbesteuerung|§\s*25\s*a", "Differenzbesteuerung: kein Vorsteuerabzug"),
    (r"\bpfand\b|\bleergut\b", "Pfand im Beleg: Beträge prüfen"),
]


def kern(name: str) -> set[str]:
    return {w for w in normal(name).split() if len(w) > 1 and w not in _FUELLWORT}


def person_finden(name: str, konten: list[dict]) -> tuple[str, bool]:
    """(Kontonummer, sicher). Passen mehrere Konten und keines genau, gibt es keinen Treffer."""
    gesucht = kern(name)
    if not gesucht:
        return "", False
    treffer = []
    for k in konten:
        da = kern(k["name"])
        gemeinsam = sum(len(w) for w in gesucht & da)
        if gemeinsam < 4:
            continue
        kurz, lang = sorted((sum(map(len, gesucht)), sum(map(len, da))))
        if gemeinsam / kurz >= 0.85:  # der kürzere Name steckt im längeren
            treffer.append((gemeinsam / lang, k["nr"]))
    treffer.sort(reverse=True)
    if not treffer or len(treffer) > 1 and (treffer[0][0] < 0.99 or treffer[1][0] >= 0.99):
        return "", False
    return treffer[0][1], treffer[0][0] >= 0.6


def ist_mandant(name: str, mandant: str) -> bool:
    a, b = kern(name), kern(mandant)
    return bool(a and b) and (a <= b or b <= a)


class Kontenplan:
    def __init__(self, daten: dict):
        self.daten = daten
        self.beginn, self.ende = tag(daten["beginn"]), tag(daten["ende"])
        self.konten = {k["nr"]: k for k in daten["konten"]}
        self.satz = {s["nr"]: Decimal(s["satz"] or 0) for s in daten["steuer"]}
        self.sach = [k for k in daten["konten"] if k["art"] == "S"]
        self.kreditoren = [k for k in daten["konten"] if k["art"] == "K" and not k["gesperrt"]]
        self.debitoren = [k for k in daten["konten"] if k["art"] == "D" and not k["gesperrt"]]

    def auswahl(self, verkauf: bool) -> list[dict]:
        """Konten, unter denen die KI wählen darf: schon bebuchte Sachkonten, ohne Geld- und Steuerkonten."""
        return [k for k in self.sach if k.get("benutzt") and not k["gesperrt"] and not _KEIN_AUFWAND.search(k["name"])
                and bool(_ERLOES.search(k["name"])) == verkauf][:250]

    def schluessel(self, konto: str, satz: Decimal, verkauf: bool) -> tuple[str, str]:
        """(BU-Schlüssel, Fehler). Konten mit eigenem Steuerschlüssel bekommen keinen zweiten."""
        eigener = self.konten[konto].get("steuer") or 0
        if eigener:
            fest = self.satz.get(eigener)
            if fest is None:
                return "", f"Der Steuerschlüssel {eigener} von Konto {konto} ist unbekannt"
            return "", "" if fest == satz else f"Konto {konto} rechnet fest mit {fest.normalize():f} %, der Beleg hat {satz.normalize():f} %"
        if satz == 0:
            return "", ""
        bu = SCHLUESSEL.get((verkauf, satz))
        return bu or "", "" if bu else f"{satz.normalize():f} % Umsatzsteuer: kein Steuerschlüssel bekannt"


def zeilen_aus_beleg(b: dict) -> tuple[list[dict], list[str]]:
    """Je Steuersatz eine Zeile mit Bruttobetrag; dazu, was nicht aufgeht."""
    hinweise, zeilen = [], []
    gesamt = abs(zahl(b.get("brutto")) or NULL)
    for s in b.get("steuer") or []:
        satz, netto, steuer = zahl(s.get("satz")) or NULL, zahl(s.get("netto")), zahl(s.get("steuer"))
        if not netto and not steuer:
            continue
        if not satz and netto and steuer:  # Satz nicht gelesen: Er folgt aus Netto und Steuer, wenn genau einer passt
            passend = [x for x in (Decimal(19), Decimal(7)) if abs(abs(netto) * x / 100 - abs(steuer)) <= CENT]
            satz = passend[0].quantize(Decimal("0.01")) if len(passend) == 1 else satz
        if netto is None and satz:
            netto = (steuer * 100 / satz).quantize(CENT)
            hinweise.append("Der Nettobetrag fehlt und wurde aus der Steuer berechnet")
        netto, steuer = abs(netto or NULL), abs(steuer or NULL)
        if not satz and steuer or abs(netto * satz / 100 - steuer) > max(CENT, netto * Decimal("0.0005")):
            hinweise.append(f"Netto und Steuer passen nicht zu {satz.normalize():f} %")
        zeilen.append({"betrag": str(netto + steuer), "satz": str(satz), "konto": ""})
    if gesamt and len(zeilen) == 1 and abs(Decimal(zeilen[0]["betrag"]) - gesamt) <= CENT:
        zeilen[0]["betrag"] = str(gesamt)
    if gesamt and not zeilen:
        zeilen = [{"betrag": str(gesamt), "satz": "0.00", "konto": ""}]
        hinweise.append("Keine Umsatzsteuer gelesen")
    return zeilen, list(dict.fromkeys(hinweise))


def aus_verlauf(person: str, verlauf: list[dict], plan: Kontenplan) -> str:
    """Das Sachkonto, auf das dieser Lieferant oder Kunde bisher fast immer gebucht wurde."""
    zaehler = Counter(x["gegenkonto"] for x in verlauf if x["konto"] == person and (k := plan.konten.get(x["gegenkonto"]))
                      and k["art"] == "S" and not k["gesperrt"] and not _KEIN_AUFWAND.search(k["name"]))
    if not zaehler:
        return ""
    konto, zahl_ = zaehler.most_common(1)[0]
    return konto if zahl_ >= 2 and zahl_ / sum(zaehler.values()) >= 0.8 else ""


def vorschlag(beleg: dict, plan: Kontenplan, gelernt: dict, barkonto: str) -> dict:
    """Vorschlag noch ohne Sachkonto; danach kommt konten_eintragen."""
    art = beleg["art"]
    name = beleg["empfaenger"] if art == "ausgangsrechnung" else beleg["aussteller"]
    hinweise = list(beleg.get("hinweise", []))
    if art.startswith("eingang") and ist_mandant(beleg["aussteller"], plan.daten["name"]) and not ist_mandant(beleg["empfaenger"], plan.daten["name"]):
        art, name = {"eingangsrechnung": ("ausgangsrechnung", beleg["empfaenger"])}.get(art, (art, name))
    if art.startswith("eingang") and beleg["empfaenger"] and not ist_mandant(beleg["empfaenger"], plan.daten["name"]):
        hinweise.append("Der Beleg ist nicht auf den Mandanten ausgestellt")
    zeilen, mehr = zeilen_aus_beleg(beleg)
    wissen = gelernt.get(" ".join(sorted(kern(name))), {})
    gegen = barkonto if art == "kassenbon" else wissen.get("person", "")
    if gegen not in plan.konten or art != "kassenbon" and plan.konten[gegen]["art"] != ("D" if art == "ausgangsrechnung" else "K"):
        gegen, sicher = ("", True) if art == "kassenbon" else person_finden(name, plan.debitoren if art == "ausgangsrechnung" else plan.kreditoren)
        if gegen and not sicher:
            hinweise.append(f"Der Name passt nur teilweise zu Konto {gegen} {plan.konten[gegen]['name']}")
    text = f"{name} {beleg.get('inhalt', '')}".strip()
    return {"art": art, "name": name, "nummer": beleg["nummer"][:36], "datum": (d.isoformat() if (d := tag(beleg["datum"])) else ""), "text": text[:60],
            "waehrung": (beleg.get("waehrung") or "EUR").upper().replace("€", "EUR"), "brutto": str(abs(zahl(beleg.get("brutto")) or NULL)),
            "gegenkonto": gegen, "zeilen": zeilen, "volltext": beleg.get("text", ""), "inhalt": beleg.get("inhalt", ""),
            "angezahlt": beleg.get("angezahlt", ""), "lesehinweise": hinweise + mehr, "quelle": beleg.get("quelle", ""), "kontoquelle": "", "geprueft": False, "stand": "offen"}


def konten_eintragen(v: dict, plan: Kontenplan, verlauf: list[dict], gelernt: dict, fragen) -> None:
    """Reihenfolge: aus Korrekturen gelernt, bisherige Buchungen, KI. fragen(angaben, konten) -> Kontonummer oder ''."""
    wissen = gelernt.get(" ".join(sorted(kern(v["name"]))), {}).get("konten", {})
    bisher = aus_verlauf(v["gegenkonto"], verlauf, plan) if v["art"] != "kassenbon" else ""
    quellen = set()
    verkauf = v["art"] == "ausgangsrechnung"
    for z in v["zeilen"]:
        for quelle, konto in (("gelernt", wissen.get(z["satz"], "")), ("bisherige Buchungen", bisher)):
            if konto in plan.konten and not plan.schluessel(konto, Decimal(z["satz"]), verkauf)[1]:
                z["konto"] = konto
                quellen.add(quelle)
                break
        else:
            passend = [k for k in plan.auswahl(verkauf) if not plan.schluessel(k["nr"], Decimal(z["satz"]), verkauf)[1]]
            z["konto"] = fragen(f"Art: {v['art']}\nFirma: {v['name']}\nInhalt: {v['inhalt']}\nUmsatzsteuer: {z['satz']} %\n\nAuszug:\n{v['volltext'][:2500]}", passend) if passend else ""
            quellen.add("KI")
    v["kontoquelle"] = ", ".join(sorted(quellen))


def pruefen(v: dict, plan: Kontenplan, andere: list[dict], verlauf: list[dict], heute: date | None = None) -> tuple[list[str], list[str]]:
    """(Fehler, Hinweise). Mit Fehlern lässt sich nicht buchen, Hinweise muss jemand ansehen."""
    fehler, hinweise = [], list(v["lesehinweise"])
    heute = heute or date.today()
    verkauf = v["art"] == "ausgangsrechnung"
    if v["art"] == "kein_beleg":
        fehler.append("Kein Buchungsbeleg")
    d = tag(v["datum"])
    if not d:
        fehler.append("Belegdatum fehlt")
    elif not plan.beginn <= d <= plan.ende:
        fehler.append(f"Belegdatum liegt nicht im Wirtschaftsjahr {plan.beginn:%d.%m.%Y} bis {plan.ende:%d.%m.%Y}")
    elif d > heute:
        fehler.append("Belegdatum liegt in der Zukunft")
    elif d < heute - timedelta(days=180):
        hinweise.append("Der Beleg ist älter als ein halbes Jahr")
    if v["waehrung"] != "EUR":
        fehler.append(f"Fremdwährung {v['waehrung']}: von Hand buchen")
    if not v["nummer"]:
        (hinweise if v["art"] == "kassenbon" else fehler).append("Belegnummer fehlt")
    elif not re.fullmatch(r"[A-Za-z0-9$&%*+\-/]{1,36}", v["nummer"]):
        hinweise.append("Die Belegnummer enthält Zeichen, die beim Buchen wegfallen")
    g = plan.konten.get(v["gegenkonto"])
    wer = "Debitor" if verkauf else "Barkonto" if v["art"] == "kassenbon" else "Kreditor"
    if not g:
        fehler.append(f"{wer} fehlt" if not v["gegenkonto"] else f"Konto {v['gegenkonto']} gibt es nicht")
    elif g["gesperrt"]:
        fehler.append(f"Konto {g['nr']} ist gesperrt")
    elif v["art"] != "kassenbon" and g["art"] != ("D" if verkauf else "K"):
        hinweise.append(f"Gegenkonto {g['nr']} ist kein {wer}")
    summe = NULL
    for z in v["zeilen"]:
        betrag, satz = zahl(z["betrag"]), zahl(z["satz"])
        if not betrag or betrag < 0 or satz is None:
            fehler.append("Ein Betrag fehlt oder ist ungültig")
            continue
        summe += betrag
        k = plan.konten.get(z["konto"])
        if not k:
            fehler.append("Sachkonto fehlt" if not z["konto"] else f"Konto {z['konto']} gibt es nicht")
            if satz and (verkauf, satz) not in SCHLUESSEL:
                fehler.append(f"{satz.normalize():f} % Umsatzsteuer: kein Steuerschlüssel bekannt")
            continue
        if k["art"] != "S" or k["gesperrt"]:
            fehler.append(f"Konto {k['nr']} ist {'gesperrt' if k['gesperrt'] else 'kein Sachkonto'}")
            continue
        if z["konto"] == v["gegenkonto"]:
            fehler.append("Konto und Gegenkonto sind gleich")
        if f := plan.schluessel(z["konto"], satz, verkauf)[1]:
            fehler.append(f)
        if bool(_ERLOES.search(k["name"])) != verkauf:
            hinweise.append(f"Konto {k['nr']} {k['name']} passt nicht zu {'einer Ausgangsrechnung' if verkauf else 'einem Einkauf'}")
        netto = betrag / (1 + satz / 100)
        if not verkauf and netto > 250 and re.search(r"(?i)büro|werkzeug|geräte|material|sonstig|gwg|wirtschaftsgüter", k["name"]):
            hinweise.append("Über 250 € netto: Anlagegut oder GWG prüfen")
    if not v["zeilen"]:
        fehler.append("Kein Betrag gelesen")
    elif abs(summe - (zahl(v["brutto"]) or NULL)) > CENT:
        fehler.append(f"Die Zeilen ergeben {summe}, der Beleg {v['brutto']}")
    if v["angezahlt"] and zahl(v["angezahlt"]):
        hinweise.append("Schon angezahlt oder bezahlt: Zahlung prüfen")
    for muster, meldung in _SONDERFALL:
        if re.search(muster, v["volltext"], re.I):
            # Nur ein Hinweis, keine Sperre: AGB erwähnen die Wörter manchmal bloß
            hinweise.append(meldung)
    nummer = normal(v["nummer"]).replace(" ", "")
    for a in andere:
        if a is not v and nummer and nummer == normal(a["nummer"]).replace(" ", "") and kern(a["name"]) == kern(v["name"]):
            fehler.append("Doppelt: Diese Belegnummer gibt es hier schon")
            break
    if nummer and any(x["konto"] == v["gegenkonto"] and normal(x["beleg"]).replace(" ", "") == nummer for x in verlauf):
        fehler.append("Doppelt: In ADDISON gibt es zu diesem Konto schon eine Buchung mit dieser Belegnummer")
    if v["art"] == "kassenbon" and any(a is not v and a["art"] == "kassenbon" and (a["datum"], a["brutto"]) == (v["datum"], v["brutto"]) and kern(a["name"]) == kern(v["name"]) for a in andere):
        hinweise.append("Gleicher Betrag, Tag und Laden wie ein anderer Bon")
    if v["kontoquelle"] and "KI" in v["kontoquelle"]:
        hinweise.append("Das Sachkonto hat die KI gewählt")
    return list(dict.fromkeys(fehler)), list(dict.fromkeys(hinweise))


def ampel(v: dict, fehler: list[str], hinweise: list[str]) -> str:
    if v["stand"] != "offen":
        return v["stand"]
    return "Fehler" if fehler else "bereit" if v["geprueft"] or not hinweise else "ansehen"
