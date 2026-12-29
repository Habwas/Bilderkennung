"""Schnelle Tests ohne KI: python -m pytest tests/test_steuerakte.py"""

import io
from datetime import date
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

from steuerakte import ablage, erkennen, gelernt, kategorien, logos, schrift, zeit
from steuerakte.mandant import Mandant, alle, aus_titel, speichern

M = Mandant("Max Mustermann", "Erika Mustermann", ["Lena", "Paul"], ["ING Depot 4711", "Sparkasse Musterstadt"], ["Beispielweg 7"])


def deuten(text, **antwort):
    return erkennen.deuten(Path("x.pdf"), {"art": "Beleg", "absender": "DRK", "datum": "05.04.2023", **antwort}, text, M)


def test_name_und_datum():
    v = deuten("DRK Max Mustermann 05.04.2023", art="Spendenbescheinigung", bereich="spenden")
    assert v.sicher and ablage.dateiname(v) == "Spendenbescheinigung DRK 23.04.05"
    assert ablage.zielordner(v) == ("Sonderausgaben", "Spenden und Mitgliedsbeiträge")


def test_erfundenes_wird_nicht_uebernommen():
    v = deuten("Max Mustermann, ohne alles", bereich="spenden")
    assert not v.sicher and v.absender == "" and v.datum is None


def test_kurz():
    assert ablage.kurz("Deutsches Rotes Kreuz e.V.") == "DRK"
    assert ablage.kurz("Meier GmbH & Co. KG") == "Meier"
    assert ablage.kurz("HUK-COBURG") == "HUK-COBURG"
    assert ablage.kurz("Zahnarztpraxis Dr. Weber") == "Dr. Weber"
    assert ablage.kurz("Landratsamt Zwickau, Elterngeldstelle") == "Landratsamt Zwickau"
    assert ablage.kurz("Gesellschaft für Technische Zusammenarbeit und Entwicklung") == "Gesellschaft für Technische"


def test_name_ist_knapp():
    def name(art, absender):
        return ablage.dateiname(erkennen.Vorschlag(Path("x.pdf"), art=art, absender=absender, datum=date(2026, 1, 26)))

    assert name("Mitteilung über Rentenleistung", "Deutsche Rentenversicherung Bund") == "Rentenleistung DRV 26.01.26"
    assert name("Bescheinigung über gezahlte Elternbeiträge", "Kita Sonnenschein") == "Elternbeiträge Kita Sonnenschein 26.01.26"
    assert name("Kita-Beiträge", "Kita Sonnenschein") == "Kita-Beiträge Sonnenschein 26.01.26"
    assert name("Zuwendungsbestätigung", "DRK") == "Spendenbescheinigung DRK 26.01.26"
    assert name("Krankenversicherungsbescheinigung", "Barmer") == "Krankenversicherung Barmer 26.01.26"
    assert name("Lohnsteuerbescheinigung", "Hausverwaltung Meier GmbH") == "Lohnsteuerbescheinigung Meier 26.01.26"
    assert name("Bescheinigung", "Barmer") == "Bescheinigung Barmer 26.01.26"


def test_datum():
    for text in ("5.4.2023", "05.04.23", "5. April 2023", "2023-04-05"):
        assert erkennen.datum_pruefen("05.04.2023", text) == date(2023, 4, 5)
    assert erkennen.datum_pruefen("31.02.2023", "31.02.2023") is None
    assert erkennen.datum_pruefen("05.04.2023", "15.04.2023") is None


def test_kind_konto_person():
    assert deuten("DRK Paul Mustermann", bereich="kind_betreuung").wer == "Paul"
    beide = deuten("DRK Lena und Paul", bereich="kind_betreuung")
    assert beide.wer == "" and ablage.zielordner(beide) == (ablage.PRUEFEN,)
    assert deuten("ING Nr. 80 0123 4711", bereich="kapital_ertraege").wer == "ING Depot 4711"
    assert deuten("ING Nr. 80 0123 4712", bereich="kapital_ertraege").wer == "ING Depot 4711"  # nur ein Konto bei der ING
    assert deuten("DRK Erika Mustermann", bereich="arbeit_einnahmen").wer == "ehegatte"
    assert any(h.startswith(erkennen.WESSEN) for h in deuten("DRK Familie Mustermann", bereich="arbeit_einnahmen").hinweise)


def test_ohne_mandant():
    def v(bereich):
        return erkennen.deuten(Path("x.pdf"), {"art": "Beleg", "absender": "DRK", "datum": "05.04.2023", "bereich": bereich},
                               "DRK 05.04.2023", Mandant())
    assert v("spenden").sicher
    assert not v("arbeit_einnahmen").sicher and not v("kind_betreuung").sicher and not v("kapital_ertraege").sicher


def test_kategorien_eindeutig():
    assert len(kategorien.NACH_SCHLUESSEL) == len(kategorien.ALLE)
    assert len({kategorien.pfad(k, "x") for k in kategorien.ALLE}) == len(kategorien.ALLE)


def test_ablegen(tmp_path):
    a, b = tmp_path / "a.PDF", tmp_path / "b.pdf"
    a.write_bytes(b"1")
    b.write_bytes(b"2")
    ziel = tmp_path / "ziel"
    eins = ablage.ablegen(a, "Rechnung: X", ("..", "Bereich / Y"), ziel)
    assert eins == ziel / "" / "Bereich Y" / "Rechnung X.pdf" and a.read_bytes() == b"1"
    assert ablage.ablegen(b, "Rechnung: X", ("Bereich Y",), ziel).name == "Rechnung X (2).pdf"
    assert ablage.ablegen(a, "Rechnung: X", ("Bereich Y",), ziel) == eins
    assert ablage.sauber("CON") == "CON_"
    assert ablage.doppelte([a, b, eins]) == {eins: a}
    assert "'=1" in ablage.protokoll(ziel, [("=1", "x", "")]).read_text("utf-8-sig")


def test_mandant(tmp_path):
    speichern(M, tmp_path)
    assert alle(tmp_path) == [M]


def test_fenster_aendern(monkeypatch, tmp_path):
    """Das dritte Feld fragt passend zum Bereich und verschwindet, wenn nichts nötig ist."""
    import importlib.machinery
    import importlib.util

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    pfad = str(Path(__file__).resolve().parent.parent / "Steuerakte.pyw")
    lader = importlib.machinery.SourceFileLoader("steuerakte_fenster", pfad)
    modul = importlib.util.module_from_spec(importlib.util.spec_from_loader("steuerakte_fenster", lader))
    lader.exec_module(modul)
    f = modul.Fenster()
    try:
        meldungen = []
        monkeypatch.setattr(modul.messagebox, "showinfo", lambda titel, text, **k: meldungen.append(text))
        f.m = modul.mandant.Mandant(kinder=["Lena", "Paul"])
        v = modul.erkennen.Vorschlag(Path("a.pdf"), kategorie="spenden")
        f.post.put(("vorschlag", (v, "a.pdf")))
        f.abholen()
        zeile = f.liste.get_children()[0]
        f.liste.selection_set(zeile)
        f.aendern()
        d = f.felder

        def waehle(schluessel):
            d["bereich"].set(modul.lesbar(modul.kategorien.NACH_SCHLUESSEL[schluessel]))
            d["wechsel"]()

        assert not d["wer"].grid_info()
        assert d["name"].get() == f.eintraege[zeile]["name"] and "a" in d["name"].cget("values")
        f.post.put(("anzahl", 2))
        f.post.put(("datei", None))
        f.abholen()
        assert "Aktuelle Datei: 0 s" in f.zeiten.get() and "Gesamtzeit: 0 s" in f.zeiten.get()
        f.schalten(False)
        assert f.uhr.ende is not None
        waehle("kind_betreuung")
        assert d["frage"].cget("text") == "Für welches Kind?" and list(d["wer"].cget("values")) == ["Lena", "Paul"] and d["wer"].get() == ""
        d["fertig"]()
        assert "Für welches Kind?" in meldungen[-1]
        v.gelesen = {"kind": "Paul Mustermann", "konto": "ING-DiBa 4711", "person": "Erika Mustermann"}
        waehle("kind_betreuung")
        assert d["wer"].get() == "Paul" and "Paul Mustermann" in d["hinweis"].cget("text")
        waehle("kapital_ertraege")
        assert d["wer"].get() == "ING-DiBa 4711"  # aus ADDISON nichts bekannt: Vorschlag aus dem Beleg
        waehle("arbeit_einnahmen")
        f.personen["erika mustermann"] = "ehegatte"
        d["wechsel"]()
        assert d["wer"].get() == modul.EHEGATTE
        f.personen.clear()
        waehle("arbeit_einnahmen")
        assert len(d["wer"].cget("values")) == 2 and d["wer"].get() == ""
        waehle("kapital_ertraege")
        assert "Beispiel" in d["hinweis"].cget("text")
        d["wer"].set("ING 1")
        d["fertig"]()
        assert (v.kategorie, v.wer, f.m.konten) == ("kapital_ertraege", "ING 1", ["ING 1"])

        # Der Originalname steht immer zur Wahl, auch wenn er nur aus Zahlen besteht
        x = modul.erkennen.Vorschlag(Path("1.pdf"), kategorie="spenden", art="Spendenbescheinigung", absender="DRK")
        f.post.put(("vorschlag", (x, "20250617.pdf")))
        f.abholen()
        zeile = f.liste.get_children()[-1]
        f.liste.selection_set(zeile)
        for gewaehlt in ("20250617", "Spendenbescheinigung DRK"):  # und zurück zum Vorschlag
            f.aendern()
            assert {"20250617", "Spendenbescheinigung DRK"} == set(f.felder["name"].cget("values"))
            f.felder["name"].set(gewaehlt)
            f.felder["fertig"]()
            assert f.eintraege[zeile]["name"] == gewaehlt
        f.aendern()
        f.felder["name"].set("4711")
        f.felder["fertig"]()
        assert "nur aus Zahlen" in meldungen[-1]

        # Einmal beantwortet gilt für alle Belege desselben Menschen, auch für später gelesene, aber nicht für andere
        def beleg(name, person, *mehr):
            x = modul.erkennen.Vorschlag(Path(name), kategorie="arbeit_einnahmen", hinweise=[f"{modul.erkennen.WESSEN} …", *mehr], gelesen={"person": person})
            f.post.put(("vorschlag", (x, name)))
            f.abholen()
            return x, f.liste.get_children()[-1]

        erster, zeile = beleg("1.pdf", "Erika Mustermann")
        (gleich, z1), (offen, z2) = beleg("2.pdf", "ERIKA Mustermann"), beleg("3.pdf", "Erika Mustermann", "Art unklar")
        (fremd, z3), (familie, z4) = beleg("4.pdf", "Max Mustermann"), beleg("5.pdf", "Familie Mustermann")
        f.liste.selection_set(zeile)
        f.aendern()
        f.felder["wer"].set(modul.EHEGATTE)
        f.felder["fertig"]()
        assert (gleich.wer, gleich.hinweise, f.eintraege[z1]["geprueft"]) == ("ehegatte", [], True)
        assert (offen.wer, offen.hinweise, f.eintraege[z2]["geprueft"]) == ("ehegatte", ["Art unklar"], False)
        assert not f.eintraege[z3]["geprueft"] and fremd.wer == "" and not f.eintraege[z4]["geprueft"]
        spaeter, z5 = beleg("6.pdf", "Erika Mustermann")
        assert spaeter.wer == "ehegatte" and f.eintraege[z5]["geprueft"]
        f.personen["familie mustermann"] = ""
        assert not f.eintraege[beleg("7.pdf", "Familie Mustermann")[1]]["geprueft"]
    finally:
        f.destroy()


def test_zeitanzeige():
    t = [100.0]
    u = zeit.Uhr(lambda: t[0])

    def weiter(s):
        t[0] += s

    assert u.text() == ""
    u.start()
    for sekunden, zaehlt in ((60, True), (5, False), (120, True)):  # die mittlere ließ sich nicht herunterladen
        u.neue_datei()
        weiter(sekunden)
        u.datei_fertig(zaehlt)
    u.neue_datei()
    weiter(7)
    assert u.text().split("      ") == ["Aktuelle Datei: 7 s", "Durchschnitt pro Datei: 1:30 min", "Gesamtzeit: 3:12 min"]
    u.stopp()
    weiter(500)
    assert u.text().split("      ") == ["Aktuelle Datei: –", "Durchschnitt pro Datei: 1:30 min", "Gesamtzeit: 3:12 min"]
    assert zeit.dauer(3725) == "1:02:05 h"


def test_vorschlag_aus_beleg():
    text = "Kita Sonnenschein\nKind: Paul Mustermann\nBetreuungskosten"
    antwort = {"art": "Kita-Beiträge", "absender": "Kita Sonnenschein", "kind": "Paul Mustermann", "konto": "Erfundene Bank 1", "bereich": "kind_betreuung"}
    ohne = erkennen.deuten(Path("a.pdf"), antwort, text, Mandant())
    assert ohne.wer == "Paul Mustermann" and not ohne.sicher and ohne.gelesen == {"kind": "Paul Mustermann"}
    mit = erkennen.deuten(Path("a.pdf"), antwort, text, Mandant(kinder=["Lena Sophie Mustermann", "Paul Anton Mustermann"]))
    assert mit.wer == "Paul Anton Mustermann" and mit.sicher
    assert erkennen.beste(["Lena Mustermann", "Paul Mustermann"], "Familie Mustermann") == ""


def test_bank_zuordnen():
    def wer(konten, absender, konto="", text=""):
        a = {"art": "Steuerbescheinigung", "absender": absender, "konto": konto, "bereich": "kapital_ertraege"}
        v = erkennen.deuten(Path("a.pdf"), a, f"{absender} {konto} {text} Max Mustermann", Mandant("Max Mustermann", konten=konten))
        return v.wer, v.sicher

    assert wer(["ING", "DKB"], "ING-DiBa AG", "ING-DiBa 80 0123 4711") == ("ING", True)
    assert wer(["ING Depot", "DKB"], "Deutsche Kreditbank AG") == ("DKB", True)
    assert wer(["Sparkasse", "Deutsche Bank"], "Sparkasse Zwickau") == ("Sparkasse", True)
    assert wer(["Deutsche Bank", "DKB"], "Deutsche Bank AG") == ("Deutsche Bank", True)
    assert wer(["ING 4711", "ING 4712"], "ING", "ING 800 4712") == ("ING 4712", True)
    assert wer(["ING Depot 4711", "DKB"], "ING-DiBa AG") == ("ING Depot 4711", True)
    assert wer(["ING 4711", "ING 4712"], "ING")[1] is False
    assert wer(["ING 4711", "DKB"], "ING", "ING 800 9999") == ("ING 4711", True)  # nur ein Konto bei dieser Bank
    assert wer(["Commerzbank", "DKB"], "Commerz Bank AG") == wer(["Commerzbank", "DKB"], "Comerzbank") == ("Commerzbank", True)
    assert wer(["Volksbank Musterstadt eG", "ING"], "Volksbank Musterstdt") == ("Volksbank Musterstadt eG", True)
    # Nicht zuzuordnen: Fehler, und es wird auch nichts vorgeschlagen
    assert wer(["Sparkasse Zwickau"], "Sparkasse Chemnitz") == ("", False)
    assert wer(["Deutsche Bank", "DKB"], "Deutsche Skatbank") == wer(["Volksbank"], "Volkswagen Bank") == ("", False)
    assert wer(["Sparkasse Zwickau"], "Commerzbank AG", text="Überweisung Sparkasse Zwickau") == ("", False)
    m = Mandant("Max Mustermann", konten=["ING 4711", "ING 4712"])
    a = {"art": "Steuerbescheinigung", "absender": "ING", "bereich": "kapital_ertraege"}
    assert erkennen.deuten(Path("a.pdf"), a, "ING Max Mustermann", m).hinweise == ["FEHLER: Konto oder Depot nicht eindeutig, im Beleg steht „ING“"]
    assert wer(["Sparkasse Zwickau"], "Commerzbank AG", text="Verrechnungskonto") == ("", False)
    assert wer([], "Commerzbank AG") == ("Commerzbank AG", False)


@pytest.mark.parametrize("konten,absender,erwartet", [
    (["ING.DiBa AG", "DKB"], "ing.diba", "ING.DiBa AG"), (["ING-DiBa AG", "DKB"], "INGDiBa", "ING-DiBa AG"),
    (["ing.diba", "ING.DiBa AG", "DKB"], "ING-DiBa", "ING.DiBa AG"),  # dieselbe Bank doppelt angelegt: der volle Name
    (["ing.diba 4711", "ING.DiBa AG 4712"], "ING", ""), (["ING", "ING Depot"], "ING", ""),
    (["Spk Zwickau", "DKB"], "Sparkasse Zwickau", "Spk Zwickau"), (["Sparkasse Zwickau"], "Spk. Zwickau", "Sparkasse Zwickau"),
    (["Spk Zwickau"], "Sparkasse Chemnitz", ""), (["Sparkasse", "Sparkasse Zwickau"], "Sparkasse Zwickau", "Sparkasse Zwickau"),
    (["KSK Musterstadt", "SSK Musterstadt"], "Kreissparkasse Musterstadt", "KSK Musterstadt"), (["SSK Musterstadt"], "Kreissparkasse Musterstadt", ""),
    (["VoBa Musterstadt"], "Volksbank Musterstadt eG", "VoBa Musterstadt"), (["Volksb. Musterst."], "Volksbank Musterstadt eG", "Volksb. Musterst."),
    (["Volksb. Musterst."], "Volksbank Beispielheim", ""), (["VR-Bank Musterstadt"], "Volksbank Raiffeisenbank Musterstadt eG", "VR-Bank Musterstadt"),
    (["Coba", "HVB"], "Commerzbank AG", "Coba"), (["Coba", "HVB"], "UniCredit Bank GmbH", "HVB"), (["SWB", "ING"], "Süd West Bank AG", "SWB"),
    (["DB", "ING"], "Deutsche Bank AG", "DB"), (["DKB"], "Deutsche Skatbank", ""),
])
def test_bank_abkuerzungen(konten, absender, erwartet):
    funde = erkennen.konto_finden(konten, f"{absender} Max Mustermann", absender, "")
    assert (funde[0] if len(funde) == 1 else "") == erwartet


def test_konto_wie_in_addison():
    konten = ["ING DiBa AG, 1234567", "ING DiBa", "DWS Invest Fonds, DE12 3456 7890 0012 3456 78", "DKB, 9876 543210"]

    def funde(text, absender, gelesen=""):
        return erkennen.konto_finden(konten, text, absender, gelesen)

    assert funde("ing.diba Zinsen", "ing.diba") == ["ING DiBa AG, 1234567"]  # der zweite Eintrag ist nur unvollständig angelegt
    assert funde("ING Depot 7777777", "ING", "ING 7777777") == ["ING DiBa AG, 1234567"]  # die Bank ist klar, das Depot hat oft eine andere Nummer
    assert funde("ING Steuerbescheinigung, Auszahlung auf DKB 9876 543210", "ING-DiBa AG", "DKB 9876 543210") == ["ING DiBa AG, 1234567"]  # Referenzkonto zählt nicht
    assert funde("Depot 12345678", "Unbekannt") == [konten[2]]  # im Beleg nur die Kontonummer, in ADDISON die ganze IBAN
    assert funde("IBAN DE99 1203 0000 9876 5432 10", "DKB") == [konten[3]]


def test_kapital_von_der_bank(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    m = Mandant("Max Mustermann", konten=["ING DiBa AG, 1234567", "ING DiBa", "DWS Invest Fonds, DE12 3456 7890 0012 3456 78", "Sparkasse Zwickau"])

    def v(text, bereich="unklar", absender="", **a):
        return erkennen.deuten(Path("a.pdf"), {"art": "Bescheinigung", "absender": absender, "bereich": bereich, **a}, text + "\nMax Mustermann", m)

    for bereich in ("unklar", "bankverbindung", "sonderausgaben_sonstiges", "kapital_ertraege"):  # was die KI meint, ist hier egal
        x = v("ING-DiBa AG\nSteuerbescheinigung 2025\nHöhe der Kapitalerträge 12,00", bereich, "ING-DiBa AG")
        assert (x.kategorie, x.wer, x.hinweise) == ("kapital_ertraege", "ING DiBa AG, 1234567", []), bereich
    assert ablage.dateiname(erkennen.Vorschlag(Path("scan.pdf"), art="Jahressteuerbescheinigung", absender="ING")) == "Steuerbescheinigung ING"
    x = v("DWS Investment GmbH\nErträgnisaufstellung 2025", absender="DWS Investment GmbH")
    assert (x.kategorie, x.wer, x.sicher) == ("kapital_ertraege", "DWS Invest Fonds, DE12 3456 7890 0012 3456 78", True)
    # Absender nicht gelesen, die Bank steht aber klar im Briefkopf
    x = v("Sparkasse Zwickau\nKapitalertragsteuer 2025\nZinserträge", absender="Erfunden GmbH")
    assert (x.absender, x.kategorie, x.wer, x.hinweise) == ("Sparkasse Zwickau", "kapital_ertraege", "Sparkasse Zwickau", [])
    # Das gehört nicht hierher
    assert v("Finanzamt Zwickau\nBescheid für 2025 über Einkommensteuer\nKapitalerträge 12,00\nErstattung auf ING", "allgemein_sonstiges", "Finanzamt Zwickau").kategorie == "allgemein_sonstiges"
    assert v("Sparkasse Zwickau\nLohnsteuerbescheinigung 2025", "arbeit_einnahmen", "Sparkasse Zwickau").kategorie == "arbeit_einnahmen"
    assert v("DWS Riester Bescheinigung nach § 92 EStG, Kapitalerträge", "altersvorsorge", "DWS").kategorie == "altersvorsorge"
    assert v("Sparkasse Zwickau Darlehenszinsen 2025", "unklar", "Sparkasse Zwickau").kategorie == "unklar"
    assert v("Commerzbank AG\nSteuerbescheinigung 2025", "unklar", "Commerzbank AG").hinweise == ["FEHLER: Konto oder Depot nicht zuzuordnen, im Beleg steht „Commerzbank AG“"]


def test_objekt_finden():
    def funde(text, *objekte):
        return erkennen.objekt_finden(list(objekte or ("Musterstr. 5, Zwickau", "ETW Beispielweg 7a")), text)

    for text in ("Musterstraße 5", "Muster Str. 5", "Musterstr.5, 08056 Zwickau", "Objekt Musterstraße"):
        assert funde(text) == ["Musterstr. 5, Zwickau"], text
    assert funde("Beispielweg 7 a") == ["ETW Beispielweg 7a"]
    assert funde("Musterstraße 57") == funde("Musterstr. 6 in Zwickau") == funde("Beispielweg 7") == funde("Beispielweg 7b") == []
    assert funde("Haus am See", "Haus am See") == ["Haus am See"]


def test_vorname_genuegt():
    m = Mandant("Max Mustermann", "Erika Mustermann", ["Lena", "Paul"])

    def v(bereich, text, m=m, **a):
        return erkennen.deuten(Path("a.pdf"), {"art": "Beleg", "absender": "Kita", "bereich": bereich, **a}, "Kita " + text, m)

    beide = v("kind_betreuung", "Paul Mustermann, Geschwisterkind Lena Mustermann", kind="Paul Mustermann")
    assert (beide.wer, beide.sicher) == ("Paul", True)
    assert v("arbeit_einnahmen", "Max Mustermann für Erika Mustermann", person="Erika Mustermann").wer == "ehegatte"
    zweiter = v("arbeit_einnahmen", "Frau Erika Mustermann", m=Mandant("Max Mustermann", "Erika Maria Mustermann"))
    assert (zweiter.wer, zweiter.sicher) == ("ehegatte", True)
    # Auf der Seite steht nur einer, der Beleg nennt jemand anderen: nicht still dem Mandanten zuordnen
    fremd = v("arbeit_einnahmen", "Max Mustermann Erika Mustermann", m=Mandant("Max Mustermann"), person="Erika Mustermann")
    assert fremd.hinweise == ["Mandant oder Ehegatte? Im Beleg steht „Erika Mustermann“, bekannt ist nur „Max Mustermann“"]


def test_keine_unnoetigen_hinweise(monkeypatch, tmp_path):
    """Weder das fehlende Datum noch die Zahl der gelesenen Seiten stört, wenn sonst alles klar ist."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(erkennen, "seiten", lambda d: (["DRK Bestätigung über Geldzuwendungen, vielen Dank"], 6))
    ki = KiAttrappe()
    ki.einordnen = lambda text: {"art": "Spendenbescheinigung", "absender": "DRK", "datum": "", "bereich": "spenden"}
    v = erkennen.erkennen(Path("a.pdf"), Mandant(), ki)
    assert v.sicher and v.datum is None
    ki.einordnen = lambda text: {"art": "Beleg", "absender": "DRK", "bereich": "unklar"}
    assert "Nur 3 von 6 Seiten gelesen" in erkennen.erkennen(Path("a.pdf"), Mandant(), ki).hinweise


@pytest.mark.parametrize("text,erwartet", [
    ("Max Mustermann", ("Max Mustermann", "")), ("Mustermann, Max", ("Max Mustermann", "")),
    ("10023 Mustermann, Max und Erika", ("Max Mustermann", "Erika Mustermann")), ("Max und Erika Mustermann", ("Max Mustermann", "Erika Mustermann")),
    ("Mandant: Max Mustermann & Erika Beispiel (10023)", ("Max Mustermann", "Erika Beispiel")), ("Mustermann Max u. Erika", ("Max Mustermann", "Erika Mustermann")),
    ("Mustermann, Max / Mustermann, Erika", ("Max Mustermann", "Erika Mustermann")), ("Dr. Anna-Lena von Berg", ("Anna-Lena von Berg", "")),
    ("Eheleute Max und Erika Müller-Lüdenscheidt", ("Max Müller-Lüdenscheidt", "Erika Müller-Lüdenscheidt")),
    ("Digitale Steuerakte", None), ("Sonstige Sachverhalte", None), ("Belege hochladen", None), ("Beispiel Technik GmbH", None), ("Sonstiges", None),
    ("Einkommensteuer 2025", None), ("Max", None), ("12.03.2026", None), ("Kinder und Kapitalvermögen", None)])
def test_name_aus_kopfzeile(text, erwartet):
    assert aus_titel(text) == erwartet


def test_kassenzettel():
    def v(absender, art="Kassenbon", text=""):
        return erkennen.deuten(Path("001.jpg"), {"art": art, "absender": absender, "datum": "05.04.2023", "bereich": "arbeit_werbungskosten"},
                               f"{absender} 05.04.2023 {text}", Mandant("Max Mustermann"))

    assert ablage.dateiname(v("REWE Markt GmbH")) == "Kassenzettel REWE" and v("REWE Markt GmbH").sicher
    assert ablage.dateiname(v("dm-drogerie markt", "Kassenzettel")) == "Kassenzettel dm"
    assert ablage.dateiname(v("Bäckerei Müller e.K.", "Tankquittung")).startswith("Kassenzettel Bäckerei Müller")
    assert ablage.dateiname(v("REWE"), "Kassenzettel REWE Fachbuch.jpg") == "Kassenzettel REWE Fachbuch"
    assert ablage.dateiname(v("REWE"), "Bon 12.jpg") == "Kassenzettel REWE"


@pytest.mark.parametrize("bisher,neu", [
    ("Druckerpatronen.jpg", "Kassenzettel Druckerpatronen OBI"),  # das Wort steht nicht auf dem Zettel
    ("fachbuch_steuer (1).jpg", "Kassenzettel Fachbuch steuer OBI"), ("IMG_0815 Arbeitsschuhe.jpg", "Kassenzettel Arbeitsschuhe OBI"),
    ("Kassenzettel OBI Farbe Kinderzimmer.jpg", "Kassenzettel OBI Farbe Kinderzimmer"), ("Quittung Werkzeug 05.04.25.jpg", "Quittung Werkzeug 05.04.25"),
    ("Rechnung Bohrmaschine.jpg", "Rechnung Bohrmaschine"), ("Rechnung 12.jpg", "Rechnung 12"), ("RG_4711.jpg", "RG_4711"), ("rechnung.jpg", "rechnung"), ("Büromaterial.jpg", "Kassenzettel Büromaterial OBI"),
    ("IMG_0815.jpg", "Kassenzettel OBI"), ("Bon 12.jpg", "Kassenzettel OBI"), ("Kassenbon Mai 2025.jpg", "Kassenzettel OBI"), ("20250405_1422.jpg", "Kassenzettel OBI"),
    ("WhatsApp Image 2025-06-17 at 12.01.jpg", "Kassenzettel OBI"), ("8f3deadb-12ab-4cde.jpg", "Kassenzettel OBI"), ("PXL_20250405_142211.jpg", "Kassenzettel OBI"),
    ("REWE Einkauf.jpg", "Kassenzettel OBI"),  # der Zettel ist von OBI
])
def test_kassenzettel_behaelt_sinn(bisher, neu):
    v = erkennen.Vorschlag(Path("1.jpg"), art="Kassenzettel", absender="OBI Markt")
    assert ablage.dateiname(v, bisher) == neu
    assert ablage.dateiname(erkennen.Vorschlag(Path("1.jpg"), art="Kassenzettel", hinweise=[erkennen.UNSICHER]), "Druckerpatronen.jpg") == "Kassenzettel Druckerpatronen"


@pytest.mark.parametrize("bisher,bleibt", [
    ("Rechnung Maler Schmidt.pdf", True), ("Malerrechnung_Schmidt_2025.pdf", True), ("Schmidt Rechnung 17.06.25.pdf", True), ("Handwerkerrechnung.pdf", True),
    ("IMG_0815.jpg", False), ("Scan (3).pdf", False), ("20250617.pdf", False), ("Rechnung 12.pdf", False), ("Dokument Neu.pdf", False), ("WhatsApp Image 2025-06-17 at 12.01.jpg", False),
    ("Spendenbescheinigung DRK.pdf", False), ("schmidt.pdf", False)])  # vorletzter: passt nicht zum Inhalt
def test_name_schon_sinnvoll(bisher, bleibt):
    v = erkennen.deuten(Path("001.pdf"), {"art": "Handwerkerrechnung", "absender": "Malerbetrieb Schmidt", "datum": "17.06.2025", "bereich": "handwerker"},
                        "Malerbetrieb Schmidt Rechnung 17.06.2025 Flur streichen", Mandant())
    assert ablage.dateiname(v, bisher) == (ablage.ohne_endung(bisher) if bleibt else "Handwerkerrechnung Schmidt 25.06.17")


def test_keine_zahlen_und_excel(tmp_path):
    for art in ("", "4711"):
        v = erkennen.deuten(Path("001.pdf"), {"art": art, "absender": "Barmer", "bereich": "krankenversicherung"}, "Barmer 4711", Mandant())
        assert ablage.dateiname(v, "20250617.pdf") == "Dokument Barmer 20250617" and "Art unklar" in v.hinweise
    assert ablage.dateiname(erkennen.Vorschlag(Path("001.pdf")), "0815.pdf") == "Dokument 0815"
    assert ablage.nur_zahlen("2025-06-17") and not ablage.nur_zahlen("Beleg 1")
    v = erkennen.erkennen(tmp_path / "Fahrten 2025.xlsx", Mandant(), None)
    assert v.bleibt and not v.sicher and ablage.dateiname(v) == "Fahrten 2025"
    assert ablage.dateiname(erkennen.Vorschlag(Path("2025.xlsx"))) == "2025"  # auch dann nicht umbenennen


def test_lernt_aus_korrektur(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    text = "Malerbetrieb Schmidt\nRechnung vom 17.06.2025\nArbeiten im Flur"
    a = {"art": "Rechnung", "absender": "Malerbetrieb Schmidt", "datum": "17.06.2025", "bereich": "handwerker"}

    def neu():
        return erkennen.deuten(Path("a.pdf"), dict(a), text, Mandant())

    gelernt.merken("Malerbetrieb Schmidt", "Rechnung", "handwerker", "handwerker")
    assert gelernt.nachsehen("Malerbetrieb Schmidt", "Rechnung") is None  # stimmte schon, nichts zu lernen
    gelernt.merken("Malerbetrieb Schmidt", "Rechnung", "handwerker", "miete_werbungskosten")
    v = neu()
    assert v.kategorie == "miete_werbungskosten" and v.ki_bereich == "handwerker" and any("letzten Mal" in h for h in v.hinweise)
    gelernt.merken("Malerbetrieb Schmidt", "Rechnung", "handwerker", "miete_werbungskosten")
    assert not any("letzten Mal" in h for h in neu().hinweise)
    gelernt.merken("Malerbetrieb Schmidt", "Rechnung", "handwerker", "handwerker")  # umentschieden: wieder von vorn
    assert neu().kategorie == "handwerker"


class KiAttrappe:
    def __init__(self):
        self.abgeschrieben = 0

    def abschreiben(self, bild):
        self.abgeschrieben += 1
        return "DRK Musterstadt, Zuwendung vom 05.04.2023, Bestätigung über Geldzuwendungen im Sinne des Gesetzes"

    def einordnen(self, text):
        return {"art": "Spendenbescheinigung", "absender": "DRK", "datum": "05.04.2023", "bereich": "spenden"}


def test_scan_erst_windows_dann_ki(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    bild = tmp_path / "a.png"
    Image.new("RGB", (400, 200), "white").save(bild)
    gut = KiAttrappe().abschreiben(b"")
    for gelesen, erwartet in (([gut], 0), ([gut.replace("05.04.2023", "O5.O4.2O23")], 1), ([""], 1), (None, 1)):
        ki = KiAttrappe()
        monkeypatch.setattr(erkennen.schrift, "lesen", lambda bilder, g=gelesen: g)
        v = erkennen.erkennen(bild, Mandant(), ki)
        assert (v.kategorie, v.sicher, ki.abgeschrieben) == ("spenden", True, erwartet)


def test_windows_texterkennung():
    bild = Image.new("RGB", (900, 300), "white")
    d, s = ImageDraw.Draw(bild), ImageFont.truetype("arial.ttf", 32)
    d.text((40, 60), "Rechnungsdatum", "black", s)
    d.text((560, 60), "17.06.2025", "black", s)
    voll, leer = io.BytesIO(), io.BytesIO()
    bild.save(voll, "PNG")
    Image.new("RGB", (900, 300), "white").save(leer, "PNG")
    texte = schrift.lesen([voll.getvalue(), leer.getvalue()])
    if texte is None:
        pytest.skip("Texterkennung für Deutsch ist hier nicht vorhanden")
    assert texte == ["Rechnungsdatum  17.06.2025", ""]


def lohn(person, m, bereich="arbeit_einnahmen", text=""):
    return erkennen.deuten(Path("a.pdf"), {"art": "Lohnsteuerbescheinigung", "absender": "Muster GmbH", "person": person, "bereich": bereich},
                           f"Muster GmbH Bescheinigung 2025 {person} {text}", m)


def test_ehegatte_aus_lohnbescheinigung():
    m = Mandant("Max Mustermann", kinder=["Paul"])
    finden = lambda *namen, **k: erkennen.ehegatte_finden(m, [lohn(n, m) for n in namen], **k)
    assert finden("Max Mustermann", "Erika Beispiel", "Beispiel Erika") == "Erika Beispiel"
    assert finden("Max Mustermann") == finden("Familie Beispiel") == finden("Paul Mustermann") == ""
    assert finden("Erika Beispiel", "Petra Muster") == ""  # mehr als zwei Namen
    assert finden("Max Mustermam") == finden("Max Beispiel") == ""  # verlesen oder anderer Nachname: kann der Mandant sein
    assert finden("Erika Beispiel", ist_mandant=lambda p: True) == ""
    assert erkennen.ehegatte_finden(m, [lohn("Erika Beispiel", m, "spenden")]) == ""  # nur Lohnbescheinigungen zählen
    assert erkennen.ehegatte_finden(Mandant(), [lohn("Erika Beispiel", Mandant())]) == ""


def test_ehegatte_gilt_fuer_die_liste(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    from importlib.machinery import SourceFileLoader
    from importlib.util import module_from_spec, spec_from_loader
    lader = SourceFileLoader("steuerakte_paar", str(Path(__file__).parent.parent / "Steuerakte.pyw"))
    modul = module_from_spec(spec_from_loader("steuerakte_paar", lader))
    lader.exec_module(modul)
    f = modul.Fenster()
    try:
        f.withdraw()
        m = f.m = Mandant("Max Mustermann")

        def dazu(*a, **k):
            v = lohn(*a, **k)
            f.post.put(("vorschlag", (v, "a.pdf")))
            f.abholen()
            return v, f.liste.get_children()[-1]

        rente, z0 = dazu("Erika Beispiel", m, "rente_gesetzlich")
        assert rente.hinweise and f.abgeleitet == ""
        frau, z1 = dazu("Erika Beispiel", m)
        assert f.m.ehegatte == "Erika Beispiel" and "Erika Beispiel" in f.paar.get()
        assert (frau.wer, frau.hinweise, rente.wer, rente.hinweise) == ("ehegatte", [], "ehegatte", [])  # auch der frühere Beleg
        spaeter, z2 = dazu("Erika Beispiel", m, "arbeit_werbungskosten")
        spende, _ = dazu("", m, "spenden", "für Erika Beispiel")
        mann, _ = dazu("Max Mustermann", m)
        assert spaeter.wer == "ehegatte" and spaeter.sicher and spende.sicher and mann.wer == "" and mann.sicher
        f.liste.selection_set(z2)
        f.bestaetigen()
        dazu("Petra Muster", m)  # ein dritter Name: wieder fragen, aber Geprüftes bleibt
        assert f.m.ehegatte == "" and f.paar.get() == "" and not frau.sicher and not f.eintraege[z1]["geprueft"] and not f.eintraege[z0]["geprueft"]
        assert f.eintraege[z2]["geprueft"] and spaeter.wer == "ehegatte"
        assert not alle()  # nichts gespeichert

        # Excel und Ähnliches: graue Zeile, keine Meldung, nicht zu prüfen und nicht zu ändern
        monkeypatch.setattr(modul.messagebox, "showinfo", lambda *a, **k: pytest.fail("Meldung"))
        for name in ("Fahrten.xlsx", "Thumbs.db"):
            f.post.put(("vorschlag", (erkennen.erkennen(Path(name), m, None), name)))
            f.abholen()
            z = f.liste.get_children()[-1]
            assert f.liste.item(z, "tags") == ("bleibt",) or list(f.liste.item(z, "tags")) == ["bleibt"]
            f.liste.selection_set(z)
            f.bestaetigen()
            f.aendern()
            assert not f.eintraege[z]["geprueft"] and f.eintraege[z]["name"] in (name, Path(name).stem)
    finally:
        f.destroy()


def test_kind_nur_mit_vorname():
    def kita(m, kind="", text="Rechnung"):
        a = {"art": "Kita-Beiträge", "absender": "Kita", "kind": kind, "bereich": "kind_betreuung"}
        return erkennen.deuten(Path("a.pdf"), a, f"Kita {kind} {text} Max Mustermann", m)

    m = Mandant("Max Mustermann", "Erika Beispiel", ["Paul Anton", "Anna", "Anna Lena", "Mia"])
    for im_beleg, kind in (("Paul Mustermann", "Paul Anton"), ("Beispiel, Paul", "Paul Anton"), ("Mia Mustermann-Beispiel", "Mia"),
                           ("Anna Mustermann", "Anna"), ("Anna-Lena Beispiel", "Anna Lena"), ("Mia", "Mia")):
        v = kita(m, im_beleg)
        assert (v.wer, v.hinweise) == (kind, []), im_beleg
    # Die KI hat kein Kind gelesen: der Vorname neben einem Nachnamen der Eltern entscheidet
    zwei = Mandant("Max Mustermann", "Erika Beispiel", ["Paul", "Mia"])
    v = kita(zwei, text="Mia-Musterweg 3, Betreuung für Paul Beispiel,")
    assert (v.wer, v.sicher) == ("Paul", True)
    assert kita(Mandant("Max Mustermann", kinder=["Max", "Mia"])).wer == ""  # da steht nur der Vater
    fremd = kita(zwei, "Paula Mustermann")  # Paula ist nicht Paul
    assert fremd.wer == "" and fremd.hinweise == ["FEHLER: Kind nicht zuzuordnen, im Beleg steht „Paula Mustermann“"]
    assert erkennen.ehegatte_finden(m := Mandant("Max Mustermann", kinder=["Paul Anton"]), [lohn("Paul Mustermann", m)]) == ""

    # Der Nachname des Ehegatten wird erst später bekannt: noch einmal zuordnen
    m = Mandant("Max Mustermann", kinder=["Paul Beispiel", "Mia"])
    v = kita(m, text="für Paul Anton Beispiel und Familie Mia Fremd")
    erkennen.mensch_pruefen(v, Mandant("Max Mustermann", "Erika Beispiel", m.kinder))
    assert (v.wer, v.hinweise) == ("Paul Beispiel", [])


def test_mehrere_belege_erst_nachsehen(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    alle_seiten = ["DRK Spende 50 EUR Max Mustermann", "DRK Erläuterungen zur Spende", "NABU Spende 20 EUR", "Kita Sonnenschein Beitrag für Paul"]
    gefragt = []

    def ergebnis(dokumente, n=4):
        monkeypatch.setattr(erkennen, "seiten", lambda d, hoechstens=3: (alle_seiten[:n][:hoechstens], n))
        ki = KiAttrappe()
        ki.einordnen = lambda text: {"art": "Spendenbescheinigung", "absender": "DRK", "bereich": "spenden", "mehrere": True}
        ki.ueberblick = lambda texte: gefragt.append(texte) or dokumente
        return erkennen.erkennen(Path("a.pdf"), Mandant("Max Mustermann"), ki)

    d = lambda seiten, absender, bereich="spenden", person="": {"seiten": seiten, "art": "Beleg", "absender": absender, "person": person, "bereich": bereich}
    assert ergebnis([d("1-2", "DRK")], 2).sicher
    assert ergebnis([d("1", "DRK"), d("2", "DRK")], 2).sicher  # Folgeseite
    assert ergebnis([d("1-2", "DRK"), d("3", "NABU")], 3).sicher  # zwei Spenden gehören in denselben Ordner
    v = ergebnis([d("1-2", "DRK"), d("4", "Kita Sonnenschein", "kind_betreuung")])
    assert v.hinweise[0] == "FEHLER: 2 Belege in einer Datei, bitte trennen: Seite 1-2 Beleg DRK; Seite 4 Beleg Kita Sonnenschein"
    assert gefragt[-1] == alle_seiten  # auch die Seiten, die sonst nicht gelesen werden
    assert erkennen.MEHRERE in ergebnis([d("1", "Erfundene GmbH")]).hinweise and erkennen.MEHRERE in ergebnis([]).hinweise


def test_anschreiben_und_beleg(monkeypatch, tmp_path):
    """Vorne ein Anschreiben, dahinter der Beleg: ein Vorgang, eingeordnet nach dem Beleg."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    brief, beleg = "Steuerbüro Muster 02.01.2026 Sehr geehrter Herr Max Mustermann, anbei erhalten Sie", "DRK Musterstadt Zuwendungsbestätigung vom 05.04.2025"
    monkeypatch.setattr(erkennen, "seiten", lambda d, hoechstens=3: ([brief, beleg], 2))
    spende = {"art": "Spendenbescheinigung", "absender": "DRK Musterstadt", "datum": "05.04.2025", "bereich": "spenden"}

    def ergebnis(erste, ueberblick=None):
        ki, gefragt = KiAttrappe(), []
        ki.einordnen = lambda text: gefragt.append(text) or (spende if text == beleg else erste)
        ki.ueberblick = lambda texte: ueberblick or pytest.fail("nicht nötig")
        ki.logo = lambda bild: ""
        return erkennen.erkennen(Path("a.pdf"), Mandant("Max Mustermann"), ki), gefragt

    d = lambda s, art, absender, bereich: {"seiten": s, "art": art, "absender": absender, "person": "", "bereich": bereich}
    zwei = [d("1", "Anschreiben", "Steuerbüro Muster", "sachverhalte"), d("2", "Spendenbescheinigung", "DRK Musterstadt", "spenden")]
    for bereich in ("nicht_relevant", "unklar", "sachverhalte"):
        v, gefragt = ergebnis({"art": "Anschreiben", "absender": "Steuerbüro Muster", "datum": "02.01.2026", "bereich": bereich, "mehrere": True}, zwei)
        assert (v.kategorie, v.absender, v.datum, v.hinweise) == ("spenden", "DRK Musterstadt", date(2025, 4, 5), []), bereich
        assert gefragt[-1] == beleg
    v, _ = ergebnis({"art": "Anschreiben", "absender": "Steuerbüro Muster", "bereich": "nicht_relevant"})  # die KI sah nur einen Beleg
    assert (v.kategorie, v.sicher) == ("spenden", True)
    v, gefragt = ergebnis({**spende, "mehrere": True}, zwei)  # schon richtig eingeordnet: nicht noch einmal fragen
    assert v.sicher and len(gefragt) == 1
    v, _ = ergebnis({**spende, "absender": "Steuerbüro Muster", "datum": "02.01.2026", "mehrere": True}, zwei)  # Bereich stimmt, Absender vom Anschreiben
    assert (v.absender, v.datum) == ("DRK Musterstadt", date(2025, 4, 5))
    assert not erkennen.nur_beilage("Werbungskosten", "arbeit_werbungskosten") and erkennen.nur_beilage("Werbung", "")
    # Zwei echte Belege bleiben ein Fehler
    zwei[0] = d("1", "Rechnung", "Steuerbüro Muster", "sachverhalte")
    assert ergebnis({**spende, "mehrere": True}, zwei)[0].hinweise[0].startswith("FEHLER: 2 Belege")
    assert erkennen.seiten_von("2-3, 5 und 9", 6) == [1, 2, 4]


def test_mehrere_belege_gleiches_thema():
    m = Mandant("Max Mustermann", "Erika Mustermann", ["Lena", "Paul"], ["ING", "DKB"], ["Weg 7"])
    text = "ING-DiBa ING DKB Maler Weber Dach Huber Kita Sonnenschein Max Mustermann Erika Mustermann Paul Mustermann Lena Mustermann Weg 7"

    def pruefen(kategorie, *dokumente):
        v = erkennen.Vorschlag(Path("a.pdf"), kategorie=kategorie, text=text, absender=dokumente[0][0])
        liste = [{"seiten": str(i), "art": "Beleg", "absender": a, "person": p, "bereich": b} for i, (a, b, p) in enumerate(dokumente, 1)]
        return erkennen.mehrere_pruefen(v, liste, text, m), v

    def ergebnis(*a):
        return pruefen(*a)[0]

    miete, zinsen, kita, lohn = "miete_werbungskosten", "kapital_ertraege", "kind_betreuung", "arbeit_einnahmen"
    assert ergebnis(miete, ("Maler Weber", miete, ""), ("Dach Huber", miete, "")) == ""  # zwei Rechnungen zur selben Immobilie
    assert ergebnis(zinsen, ("ING", zinsen, "Max Mustermann"), ("ING-DiBa", zinsen, "Erika Mustermann")) == ""
    assert ergebnis(kita, ("Kita Sonnenschein", kita, "Paul Mustermann"), ("Maler Weber", kita, "Max Mustermann")) == ""
    assert ergebnis(miete, ("Maler Weber", miete, ""), ("Gibt Esnicht", miete, "")) == ""
    # Ein Thema, nur nicht sicher welches: gelb statt Fehler
    assert ergebnis(miete, ("Maler Weber", "handwerker", ""), ("Dach Huber", "handwerker", "")) == "Bereich bitte bestätigen"
    hinweis, v = pruefen(kategorien.UNKLAR, ("Maler Weber", miete, ""), ("Dach Huber", miete, ""))
    assert (hinweis, v.kategorie, v.wer) == ("Bereich bitte bestätigen", miete, "Weg 7")
    # Verschiedene Ordner: weiterhin ein Fehler
    for a in ((zinsen, ("ING", zinsen, ""), ("DKB", zinsen, "")), (kita, ("Kita Sonnenschein", kita, "Paul Mustermann"), ("Maler Weber", kita, "Lena Mustermann")),
              (lohn, ("Maler Weber", lohn, "Max Mustermann"), ("Dach Huber", lohn, "Erika Mustermann")), (miete, ("Maler Weber", miete, ""), ("Dach Huber", "handwerker", ""))):
        assert ergebnis(*a).startswith("FEHLER: 2 Belege"), a


@pytest.mark.parametrize("bisher,art,neu", [
    ("Rechnung 12.pdf", "Zahnreinigung", "Rechnung Zahnreinigung Weber 26.01.26"), ("Rechnung_0815.pdf", "Kassenzettel", "Rechnung_0815"),
    ("RECHNUNG.pdf", "Quittung", "Rechnung Weber 26.01.26"), ("Rechnung 12.pdf", "Handwerkerrechnung", "Handwerkerrechnung Weber 26.01.26"),
    ("Abrechnung 1.pdf", "Hausgeld", "Hausgeld Weber 26.01.26"), ("scan.pdf", "Zahnreinigung", "Zahnreinigung Weber 26.01.26")])
def test_rechnung_bleibt_rechnung(bisher, art, neu):
    assert ablage.dateiname(erkennen.Vorschlag(Path("1.pdf"), art=art, absender="Weber", datum=date(2026, 1, 26)), bisher) == neu


def test_absender_am_logo(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    gesehen = []

    def beleg(logo, text, bereich="vorsorge", m=Mandant("Max Mustermann")):
        monkeypatch.setattr(erkennen, "seiten", lambda d: ([text], 1))
        monkeypatch.setattr(erkennen, "briefkopf", lambda d: b"bild")
        ki = KiAttrappe()
        ki.einordnen = lambda t: {"art": "Beitragsrechnung", "absender": "", "bereich": bereich}
        ki.logo = lambda bild: gesehen.append(bild) or logo
        return erkennen.erkennen(Path("a.pdf"), m, ki)

    v = beleg("Musterversicherung", "Beitrag 2025 für Max Mustermann, www.musterversicherung.de")
    assert (v.absender, v.hinweise) == ("Musterversicherung", [])  # die Internetadresse bestätigt das Logo
    v = beleg("Telekom", "Beitrag 2025 für Max Mustermann, Kundennummer 1")
    assert (v.absender, v.hinweise) == ("Telekom", ["Absender am Logo erkannt: „Telekom“, bitte prüfen"])
    for nichts in ("", "Max Mustermann", "unbekannt"):
        assert beleg(nichts, "Beitrag 2025 für Max Mustermann").hinweise == [erkennen.UNSICHER]
    v = beleg("ING", "Zinsen 2025 für Max Mustermann, www.ing.de", "kapital_ertraege", Mandant("Max Mustermann", konten=["ING 4711", "DKB"]))
    assert (v.wer, v.hinweise) == ("ING 4711", [])
    assert len(gesehen) == 6


BON = """Beispielweg 12
Tel. 0123 456789
SCHRAUBEN 4x40 4,99 B
SUMME EUR 51,92
Geg. girocard 51,92
05.04.25 14:22 Bon 4711
Kasse 3 Bed. 12
Umtausch bis 05.05.25"""


def bon_ki(laden, text=BON, **antwort):
    ki = KiAttrappe()
    ki.gefragt, ki.ocr = [], []
    ki.bon_abschreiben = lambda bild: ki.ocr.append(bild) or text
    ki.bon_lesen = lambda texte, bild: ki.gefragt.append((texte, bild)) or {"laden": laden, "datum": "05.04.2025", "artikel": ["Schrauben"], "mehrere": False,
                                                                            "bereich": "arbeit_werbungskosten", **antwort}
    ki.logo = lambda bild: pytest.fail("Das Bild hat die KI schon gesehen")
    ki.einordnen = lambda text: pytest.fail("Kassenzettel haben eine eigene Frage")
    return ki


def test_bon_eigens_gelesen(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    foto = tmp_path / "IMG_1.png"
    Image.new("RGB", (900, 1200), "#555").save(foto)
    monkeypatch.setattr(erkennen.schrift, "lesen", lambda bilder: [BON] * len(bilder))
    m = Mandant("Max Mustermann")

    ki = bon_ki("Werkzeug Müller", "Werkzeug\nMüller\n" + BON)  # nur das OCR-Modell hat den Laden gelesen
    v = erkennen.erkennen(foto, m, ki)
    assert (ablage.dateiname(v), v.datum, v.hinweise) == ("Kassenzettel Werkzeug Müller", date(2025, 4, 5), [])
    assert len(ki.gefragt[0][0]) == 2 and ki.gefragt[0][1] and ki.abgeschrieben == 0

    v = erkennen.erkennen(foto, m, bon_ki("Baumarkt Huber", ""))  # nur am Logo erkannt, auch ohne OCR-Modell
    assert (v.absender, v.hinweise) == ("Baumarkt Huber", ["Absender am Logo erkannt: „Baumarkt Huber“, bitte prüfen"])
    assert "Bereich bitte bestätigen" in erkennen.erkennen(foto, m, bon_ki("OBI", "OBI\n" + BON, bereich="handwerker")).hinweise
    assert erkennen.erkennen(foto, m, bon_ki("girocard")).hinweise == [erkennen.UNSICHER]
    v = erkennen.erkennen(foto, m, bon_ki("", "OBI Markt 12\n" + BON, datum="05.05.2024"))  # erfundenes Datum, zwei stehen da
    assert (v.absender, v.datum) == ("OBI", None)


def test_bon_erkennen():
    assert erkennen.ist_bon(BON)
    assert not erkennen.ist_bon("Rechnung Nr. 12, Summe 100,00 EUR, MwSt 19 %, bitte überweisen, Krankenkasse, Bonn, 05.04.2025")
    assert erkennen.bon_datum("05.04.25", "am 05/04/25 14:22") == "05.04.2025"
    assert erkennen.bon_datum("", "Summe 51,92 am 05.04.25") == "05.04.2025" and erkennen.bon_datum("", "05.04.25 06.04.25") == ""
    assert erkennen.laden_pruefen("REWE Markt", "Markt 5") == ("REWE Markt", False)


def sparkassen_s(hoehe, farbe="#ee0000", grund="white"):
    """Nachgezeichnet: Punkt über einem S aus Balken."""
    b = Image.new("RGB", (138, 180), grund)
    d = ImageDraw.Draw(b)
    d.ellipse((46, 0, 92, 46), fill=farbe)
    d.rounded_rectangle((0, 60, 137, 179), 22, fill=farbe)
    d.rectangle((32, 92, 137, 106), fill=grund)
    d.rectangle((0, 133, 106, 147), fill=grund)
    return b.resize((round(138 * hoehe / 180), hoehe), Image.Resampling.LANCZOS)


def brief(zeichen=None):
    b = Image.new("RGB", (1240, 1754), "white")
    d = ImageDraw.Draw(b)
    schrift_ = ImageFont.truetype("arial.ttf", 24)
    for i in range(12):
        d.text((120, 300 + i * 40), "Sehr geehrter Herr Mustermann, SOS ÖÄÜ 4711 Höhe der Kapitalerträge", font=schrift_, fill="black")
    if zeichen:
        b.paste(zeichen, (950, 60))
    return b


def test_firmenzeichen(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(logos, "_bekannt", None)
    for hoehe in (55, 80, 130):
        assert logos.finden(brief(sparkassen_s(hoehe))) == "Sparkasse"
        assert logos.finden(brief(sparkassen_s(hoehe)).convert("L")) == "Sparkasse"  # Schwarzweiß-Scan
    rot = Image.new("RGB", (160, 160), "#ee0000")
    rot.paste(sparkassen_s(110, "white", "#ee0000"), (38, 25))
    assert logos.finden(brief(rot)) == "Sparkasse"
    assert logos.finden(brief()) == "" and logos.finden(brief(sparkassen_s(80, "#0044cc"))) == ""  # blau ist es nicht die Sparkasse
    # Eigenes Zeichen als Bild ablegen
    stern = Image.new("RGB", (120, 120), "white")
    ImageDraw.Draw(stern).polygon([(60, 0), (75, 45), (120, 60), (75, 75), (60, 119), (45, 75), (0, 60), (45, 45)], fill="#008040")
    assert logos.finden(brief(stern)) == ""
    logos.eigene().mkdir(parents=True)
    stern.save(logos.eigene() / "Autohaus Stern.png")
    monkeypatch.setattr(logos, "_bekannt", None)
    assert logos.finden(brief(stern)) == "Autohaus Stern"
    monkeypatch.setattr(logos, "_bekannt", None)


def test_zeichen_hilft_beim_einordnen(monkeypatch, tmp_path):
    """Der Name der Bank steht nirgends im Text, nur ihr Zeichen ist zu sehen."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    datei = tmp_path / "scan.png"
    brief(sparkassen_s(80)).save(datei)
    monkeypatch.setattr(erkennen.schrift, "lesen", lambda bilder: ["Steuerbescheinigung 2025 vom 05.01.2026 für Max Mustermann, Höhe der Kapitalerträge 12,00 EUR"] * len(bilder))
    ki, gefragt = KiAttrappe(), []
    ki.einordnen = lambda text: gefragt.append(text) or {"art": "Steuerbescheinigung", "absender": "", "datum": "05.01.2026", "bereich": "unklar"}
    ki.logo = lambda bild: pytest.fail("nicht nötig")
    v = erkennen.erkennen(datei, Mandant("Max Mustermann", konten=["ING DiBa AG, 1234567", "Sparkasse Zwickau, 4711"]), ki)
    assert gefragt[0].startswith("Logo im Briefkopf: Sparkasse")
    assert (v.absender, v.kategorie, v.wer, v.hinweise) == ("Sparkasse", "kapital_ertraege", "Sparkasse Zwickau, 4711", [])


def test_bon_ausschneiden():
    tisch = Image.new("RGB", (1000, 1400), "#555")
    tisch.paste(Image.new("RGB", (400, 900), "#f4f2ec"), (300, 200))
    b, h = erkennen.zuschneiden(tisch).size
    assert 400 <= b <= 480 and 900 <= h <= 980
    scan = Image.new("RGB", (1000, 1400), "white")
    ImageDraw.Draw(scan).rectangle((100, 100, 400, 800), fill="black")
    b, h = erkennen.zuschneiden(scan).size
    assert 300 <= b <= 380 and 700 <= h <= 780
    assert erkennen.zuschneiden(Image.new("RGB", (500, 500), "white")).size == (500, 500)


def test_ocr_modell_fehlt(monkeypatch):
    ki, anfragen = erkennen.Ki(), []

    class Antwort:
        status_code = 404

    monkeypatch.setattr(ki.client, "post", lambda *a, **k: anfragen.append(k) or Antwort())
    assert (ki.bon_abschreiben(b""), ki.bon_abschreiben(b""), ki.ocr_fehlt, len(anfragen)) == ("", "", True, 1)
