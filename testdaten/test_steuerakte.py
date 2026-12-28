"""Schnelle Tests ohne KI: python -m pytest testdaten/test_steuerakte.py"""

from datetime import date
from pathlib import Path

from steuerakte import ablage, erkennen, kategorien
from steuerakte.mandant import Mandant, alle, speichern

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
    assert deuten("ING Nr. 80 0123 4712", bereich="kapital_ertraege").wer == ""
    assert deuten("DRK Erika Mustermann", bereich="arbeit_einnahmen").wer == "ehegatte"
    assert "Mandant oder Ehegatte?" in deuten("DRK Familie Mustermann", bereich="arbeit_einnahmen").hinweise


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
