"""python -m pytest tests   (im Ordner buchen). Die Tests mit ADDISON laufen gegen nachbau.wsc, nur unter Windows."""

import copy
import csv
import io
import json
import re
import sys
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from PIL import Image

HIER = Path(__file__).resolve().parent
sys.path.insert(0, str(HIER.parent))
from buchen import ablage, ablauf, addison, datev, kontieren, lesen, protokoll, schrift  # noqa: E402

PLAN = {"mandant": 10023, "name": "Tischlerei Mustermann GmbH", "beginn": "2026-01-01", "ende": "2026-12-31", "kontenrahmen": "3",
        "steuer": [{"nr": 9, "name": "VSt", "satz": "19.00", "art": ""}, {"nr": 3, "name": "USt", "satz": "19.00", "art": ""}],
        "konten": [{"nr": n, "name": t, "art": a, "gesperrt": g, "steuer": s, "benutzt": True} for n, t, a, s, g in (
            ("1000", "Kasse", "S", 0, False), ("1200", "Bank", "S", 0, False), ("3400", "Wareneingang 19 % Vorsteuer", "S", 9, False), ("4500", "Fahrzeugkosten", "S", 0, False),
            ("4930", "Bürobedarf", "S", 0, False), ("4940", "Alt", "S", 0, True), ("8400", "Erlöse 19%", "S", 3, False),
            ("70010", "Holz Müller GmbH", "K", 0, False), ("70020", "Aral Tankstelle", "K", 0, False), ("10010", "Kundin Beispiel", "D", 0, False))]}
BELEG = {"art": "eingangsrechnung", "aussteller": "Holz Müller", "empfaenger": "Tischlerei Mustermann", "nummer": "R-77", "datum": "2026-11-05", "brutto": "119.00",
         "steuer": [{"satz": "19", "netto": "100.00", "steuer": "19.00"}], "waehrung": "EUR", "inhalt": "Bretter", "text": "", "hinweise": []}
HEUTE = date(2026, 12, 29)


@pytest.fixture(autouse=True)
def eigenes_protokoll(tmp_path, monkeypatch):
    monkeypatch.setattr(protokoll, "DATEI", tmp_path / "Protokoll.txt")


@pytest.fixture
def plan():
    return kontieren.Kontenplan(copy.deepcopy(PLAN))


def fertig(plan, verlauf=(), gelernt=None, konto="4930", **mehr):
    v = kontieren.vorschlag(BELEG | mehr, plan, gelernt or {}, "1000")
    kontieren.konten_eintragen(v, plan, list(verlauf), gelernt or {}, lambda *_: konto)
    return v


VERLAUF = [{"konto": "70010", "gegenkonto": "3400", "beleg": "R-1"}, {"konto": "70010", "gegenkonto": "3400", "beleg": "R-2"}, {"konto": "70010", "gegenkonto": "1200", "beleg": "R-1"}]


@pytest.mark.parametrize("roh,soll", [("1.234,56", "1234.56"), ("1234.56", "1234.56"), ("1,234.56", "1234.56"), ("1.234", "1234.00"), ("-12,5 €", "-12.50"), ("", None), ("x", None)])
def test_zahl(roh, soll):
    assert lesen.zahl(roh) == (Decimal(soll) if soll else None)


def test_bekannter_lieferant_ist_bereit(plan):
    v = fertig(plan, VERLAUF)
    assert v["gegenkonto"] == "70010" and v["zeilen"] == [{"betrag": "119.00", "satz": "19.00", "konto": "3400"}] and v["kontoquelle"] == "bisherige Buchungen"
    assert kontieren.ampel(v, *kontieren.pruefen(v, plan, [v], VERLAUF, HEUTE)) == "bereit"


def test_ki_konto_muss_angesehen_werden(plan):
    v = fertig(plan)
    f, h = kontieren.pruefen(v, plan, [v], [], HEUTE)
    assert not f and h == ["Das Sachkonto hat die KI gewählt"] and kontieren.ampel(v, f, h) == "ansehen"


@pytest.mark.parametrize("mehr,grund", [
    ({"nummer": ""}, "Belegnummer fehlt"), ({"datum": "2025-11-05"}, "Wirtschaftsjahr"), ({"datum": "2026-12-31"}, "Zukunft"), ({"waehrung": "USD"}, "Fremdwährung"),
    ({"aussteller": "Unbekannt AG"}, "Kreditor fehlt"), ({"brutto": "120.00"}, "Die Zeilen ergeben"), ({"nummer": "r 1"}, "In ADDISON"), ({"art": "kein_beleg"}, "Kein Buchungsbeleg"),
    ({"steuer": [{"satz": "16", "netto": "100", "steuer": "16"}], "brutto": "116"}, "kein Steuerschlüssel")])
def test_fehler_sperren(plan, mehr, grund):
    v = fertig(plan, VERLAUF, **mehr)
    v["geprueft"] = True  # auch geprüft lässt sich das nicht buchen
    f, h = kontieren.pruefen(v, plan, [v], VERLAUF, HEUTE)
    assert any(grund in t for t in f), (f, h)
    assert kontieren.ampel(v, f, h) == "Fehler"


def test_automatikkonto_mit_falschem_satz(plan):
    v = fertig(plan, brutto="107", steuer=[{"satz": "7", "netto": "100", "steuer": "7"}])
    v["zeilen"][0]["konto"] = "3400"
    assert any("rechnet fest mit 19 %" in t for t in kontieren.pruefen(v, plan, [v], [], HEUTE)[0])


def test_sonderfaelle_und_doppelte(plan):
    v = fertig(plan, VERLAUF, text="Steuerschuldnerschaft des Leistungsempfängers")
    assert any("Steuerschuld" in t for t in kontieren.pruefen(v, plan, [v], VERLAUF, HEUTE)[1])
    zweiter = fertig(plan, VERLAUF)
    assert any("Doppelt" in t for t in kontieren.pruefen(zweiter, plan, [v, zweiter], VERLAUF, HEUTE)[0])


def test_person_finden(plan):
    k = [{"nr": "1", "name": "Müller Holz GmbH"}, {"nr": "2", "name": "Müller Elektro"}, {"nr": "3", "name": "Telekom Deutschland"}]
    assert kontieren.person_finden("Holz Müller GmbH & Co. KG", k) == ("1", True)
    assert kontieren.person_finden("Müller", k) == ("", False)  # zwei passen
    assert kontieren.person_finden("Bäcker Meier", k) == ("", False)
    assert kontieren.person_finden("Telekom", k + [{"nr": "4", "name": "Telekom Service Center Bonn"}]) == ("3", True)
    assert kontieren.person_finden("Müller", k[1:]) == ("2", False)  # nur teilweise: ansehen


def test_auswahl_fuer_die_ki(plan):
    assert [k["nr"] for k in plan.auswahl(False)] == ["3400", "4500", "4930"] and [k["nr"] for k in plan.auswahl(True)] == ["8400"]
    raus = [n for n in ("Abziehbare Vorsteuer 19 %", "Umsatzsteuer 19 %", "Bank 1", "Kasse", "Bankgebühren", "Wareneingang 7 % Vorsteuer") if kontieren._KEIN_AUFWAND.search(n)]
    assert raus == ["Abziehbare Vorsteuer 19 %", "Umsatzsteuer 19 %", "Bank 1", "Kasse"]


def test_ausgangsrechnung_und_gutschrift(plan):
    v = fertig(plan, konto="8400", aussteller="Tischlerei Mustermann GmbH", empfaenger="Kundin Beispiel")
    assert v["art"] == "ausgangsrechnung"
    s, = datev.buchungen(v, plan)
    assert (s["konto"], s["gegenkonto"], s["sh"], s["bu"]) == ("10010", "8400", "S", "")
    g, = datev.buchungen(fertig(plan, VERLAUF, art="eingangsgutschrift"), plan)
    assert (g["konto"], g["gegenkonto"], g["sh"]) == ("3400", "70010", "H")


def test_datei(plan, tmp_path):
    v = fertig(plan, brutto="226", nummer="R 7;7", aussteller="Holz Müller", inhalt='Bretter "Eiche"; geölt', steuer=[{"satz": "19", "netto": "100", "steuer": "19"}, {"satz": "7", "netto": "100", "steuer": "7"}])
    s = datev.buchungen(v, plan)
    assert [x["bu"] for x in s] == ["9", "8"] and [x["steuer"] for x in s] == [Decimal("19.00"), Decimal("7.00")]
    d = tmp_path / "a" / "EXTF_x.csv"
    datev.schreiben(d, s, plan, 10023, 1001, "KI 11.2026", datetime(2026, 12, 29, 12, 0, 0))
    z = list(csv.reader(io.StringIO(d.read_bytes().decode("cp1252")), delimiter=";"))
    assert z[0][:5] == ["EXTF", "700", "21", "Buchungsstapel", "13"] and z[0][10:17] == ["1001", "10023", "20260101", "4", "20261101", "20261130", "KI 11.2026"] and len(z[0]) == 31
    assert {len(x) for x in z[1:]} == {125}
    assert z[2][:3] + z[2][6:11] + [z[2][13], z[2][113]] == ["119,00", "S", "EUR", "4930", "70010", "9", "0511", "R77", 'Holz Müller Bretter "Eiche"; geölt', "0"]
    with pytest.raises(FileExistsError):
        datev.schreiben(d, s, plan, 10023, 1001, "x")


def test_abgleich(plan):
    s = datev.buchungen(fertig(plan, VERLAUF), plan)
    da = {"konto": "03400", "gegenkonto": "70010", "betrag": "-119.00", "steuer": "19.00", "beleg": "R-77"}
    assert datev.abgleich(s, [da]) == []
    assert "Steuer" in datev.abgleich(s, [da | {"steuer": "0.00"}])[0]
    assert "steht so nicht" in datev.abgleich(s, [da | {"betrag": "19.00"}])[0]


CII = """<rsm:CrossIndustryInvoice xmlns:rsm="r" xmlns:ram="a" xmlns:udt="u"><rsm:ExchangedDocument><ram:ID>R-77</ram:ID><ram:TypeCode>380</ram:TypeCode><ram:IssueDateTime><udt:DateTimeString>20261105</udt:DateTimeString></ram:IssueDateTime></rsm:ExchangedDocument>
<rsm:SupplyChainTradeTransaction><ram:IncludedSupplyChainTradeLineItem><ram:SpecifiedTradeProduct><ram:Name>Bretter</ram:Name></ram:SpecifiedTradeProduct><ram:ApplicableTradeTax><ram:RateApplicablePercent>19</ram:RateApplicablePercent></ram:ApplicableTradeTax></ram:IncludedSupplyChainTradeLineItem>
<ram:SellerTradeParty><ram:Name>Holz Müller GmbH</ram:Name></ram:SellerTradeParty><ram:BuyerTradeParty><ram:Name>Tischlerei Mustermann GmbH</ram:Name></ram:BuyerTradeParty>
<ram:ApplicableHeaderTradeSettlement><ram:InvoiceCurrencyCode>EUR</ram:InvoiceCurrencyCode><ram:ApplicableTradeTax><ram:CalculatedAmount>19.0000</ram:CalculatedAmount><ram:CategoryCode>S</ram:CategoryCode><ram:BasisAmount>100.000</ram:BasisAmount><ram:RateApplicablePercent>19.00</ram:RateApplicablePercent></ram:ApplicableTradeTax>
<ram:SpecifiedTradeSettlementHeaderMonetarySummation><ram:GrandTotalAmount>119.00</ram:GrandTotalAmount></ram:SpecifiedTradeSettlementHeaderMonetarySummation></ram:ApplicableHeaderTradeSettlement></rsm:SupplyChainTradeTransaction></rsm:CrossIndustryInvoice>"""


def test_erechnung(plan):
    b = lesen.erechnung(CII.encode())
    assert b["steuer"] == [{"satz": "19.00", "netto": "100.00", "steuer": "19.00", "kategorie": "S"}] and b["art"] == "eingangsrechnung"  # 100.000 ist nicht hunderttausend
    v = kontieren.vorschlag(b, plan, {}, "")
    assert (v["gegenkonto"], v["datum"], v["brutto"], v["zeilen"][0]["betrag"]) == ("70010", "2026-11-05", "119.00", "119.00")
    assert lesen.erechnung(b"<html/>") is None and lesen.erechnung(b"<!DOCTYPE x><Invoice/>") is None


def nachgemachte_ki(antwort, konto="4930", abschrift="Holz Müller Rechnung R-77 vom 05.11.2026 Summe 119,00", erkennung="ki"):
    gefragt = []

    def ollama(r):
        d = json.loads(r.content)
        gefragt.append(d)
        inhalt = abschrift if "images" in d["messages"][0] else json.dumps({"konto": konto} if "konto" in d["format"]["properties"] else antwort)
        return httpx.Response(200, json={"message": {"content": inhalt}})
    ki = lesen.Ki("", "m", httpx.Client(transport=httpx.MockTransport(ollama), base_url="http://x"), erkennung)
    ki.gefragt = gefragt
    return ki


def test_erfundenes_faellt_auf(tmp_path):
    d = tmp_path / "a.png"
    Image.new("RGB", (50, 50)).save(d)
    b = lesen.beleg_lesen(d, d.read_bytes(), nachgemachte_ki(BELEG), "M")
    assert b["hinweise"] == [] and b["quelle"] == "KI"
    b = lesen.beleg_lesen(d, d.read_bytes(), nachgemachte_ki(BELEG | {"brutto": "911.00", "nummer": "X-9"}), "M")
    assert len(b["hinweise"]) == 2 and b["nummer"] == ""


GUT = "Holz Müller Rechnung R-77 vom 05.11.2026 Netto 100,00 Steuer 19,00 Summe 119,00"


@pytest.mark.parametrize("wahl,windows,quelle,abgeschrieben", [
    ("automatisch", GUT, "Texterkennung von Windows", 0), ("automatisch", GUT.replace("119,00", "179,00"), "KI, weil", 1), ("automatisch", "", "KI, weil", 1),
    ("automatisch", None, "KI", 1), ("ki", GUT, "KI", 1), ("windows", GUT, "Texterkennung von Windows", 0)])
def test_auswahl_texterkennung(tmp_path, monkeypatch, wahl, windows, quelle, abgeschrieben):
    monkeypatch.setattr(lesen, "_tempo", {"windows": [], "ki": []})
    monkeypatch.setattr(schrift, "lesen", lambda bilder: None if windows is None else [windows] * len(bilder))
    d = tmp_path / "a.png"
    Image.new("RGB", (50, 50)).save(d)
    ki = nachgemachte_ki(BELEG, abschrift=GUT, erkennung=wahl)
    b = lesen.beleg_lesen(d, d.read_bytes(), ki, "M")
    assert b["quelle"].startswith(quelle) and sum("images" in g["messages"][0] for g in ki.gefragt) == abgeschrieben and b["hinweise"] == []


def test_windows_gewaehlt_aber_gesperrt(tmp_path, monkeypatch):
    monkeypatch.setattr(schrift, "lesen", lambda bilder: None)
    d = tmp_path / "a.png"
    Image.new("RGB", (50, 50)).save(d)
    with pytest.raises(lesen.KiFehler, match="automatisch"):
        lesen.beleg_lesen(d, d.read_bytes(), nachgemachte_ki(BELEG, erkennung="windows"), "M")


def test_der_schnellere_weg(monkeypatch):
    for w, k, soll in (([], [], True), ([], [5], True), ([70], [60], True), ([1] * 5, [60], True), ([70] * 5, [60], False)):
        monkeypatch.setattr(lesen, "_tempo", {"windows": w, "ki": k})
        assert lesen.windows_schneller() == soll


def test_schrift_ist_die_kopie_aus_der_steuerakte():
    dort = HIER.parents[2] / "steuerakte/steuerakte"
    if not dort.exists():
        pytest.skip("Ordner allein kopiert")
    for n in ("schrift.py", "schrift.ps1"):
        assert (HIER.parent / "buchen" / n).read_text("utf-8") == (dort / n).read_text("utf-8")


def test_fehlender_steuersatz():
    zeilen = lambda n, s: kontieren.zeilen_aus_beleg({"brutto": str(Decimal(n) + Decimal(s)), "steuer": [{"satz": ",", "netto": n, "steuer": s}]})
    assert zeilen("15.00", "2.85") == ([{"betrag": "17.85", "satz": "19.00", "konto": ""}], [])
    assert zeilen("100.00", "7.00")[0][0]["satz"] == "7.00"
    assert zeilen("100.00", "12.00")[1] and zeilen("0.10", "0.01")[1]  # passt zu keinem oder zu beiden: Hinweis


def test_nur_eigenes_netz():
    assert lesen.server_pruefen("http://127.0.0.1:11434/") == "http://127.0.0.1:11434"
    assert lesen.server_pruefen("http://192.168.178.32:11434")
    for schlecht in ("http://8.8.8.8:11434", "ftp://127.0.0.1", "quatsch"):
        with pytest.raises(lesen.KiFehler):
            lesen.server_pruefen(schlecht)


# --- gegen das nachgebaute ADDISON ---


@pytest.fixture
def mandant(tmp_path, monkeypatch):
    monkeypatch.setattr(addison, "NACHBAU", str(HIER / "nachbau.wsc"))
    monkeypatch.setenv("NACHBAU_STAPEL", str(tmp_path / "stapel.txt"))
    monkeypatch.setattr(kontieren, "date", type("D", (date,), {"today": classmethod(lambda c: HEUTE)}))
    ordner = tmp_path / "belege"
    ordner.mkdir()
    (ordner / "r.xml").write_text(CII, "utf-8")
    m = ablauf.Mandant(10023, date(2026, 12, 1), ablage.Ablage(10023, tmp_path / "daten"))
    m.belege = ordner
    return m


EINST = ablage.STANDARD | {"treiber": "Datev", "testbetrieb": "nein"}


def test_testbetrieb_aendert_nichts(mandant, tmp_path, monkeypatch):
    mandant.ordner_lesen(mandant.belege, nachgemachte_ki({}))
    aktionen, echt = [], addison._lauf
    monkeypatch.setattr(addison, "_lauf", lambda aktion, *a, **k: aktionen.append(aktion) or echt(aktion, *a, **k))
    bericht = mandant.buchen(mandant.liste, ablage.STANDARD | {"treiber": "Datev"})  # Treiber eingestellt, trotzdem gesperrt
    text = Path(bericht[-1]).read_text("utf-8-sig")
    assert "nichts geändert" in bericht[0] and "119.00 €   Soll 3400 Wareneingang" in text and "an Haben 70010 Holz Müller GmbH" in text and "Steuer 19.00" in text
    assert aktionen == ["Verlauf"] and mandant.liste[0]["stand"] == "offen"
    assert not (tmp_path / "stapel.txt").exists() and not (tmp_path / "daten/10023/stapel").exists()


@pytest.mark.parametrize("wert,test", [("ja", True), ("", True), ("quatsch", True), ("nein", False), (" Nein ", False)])
def test_im_zweifel_testbetrieb(wert, test):
    assert ablage.nur_test({"testbetrieb": wert}) == test and ablage.nur_test({}) and ablage.nur_test(ablage.STANDARD)


def test_ganzer_weg(mandant, tmp_path):
    ki = nachgemachte_ki({})
    assert mandant.ordner_lesen(mandant.belege, ki) == [] and ki.gefragt == []  # E-Rechnung und bekannter Lieferant: ganz ohne KI
    v, = mandant.liste
    assert mandant.ampel(v) == "bereit", mandant.pruefen(v)
    bericht = mandant.buchen([v], EINST)
    assert v["stand"] == "gebucht" and len(bericht) == 1 and "1 Buchungen" in bericht[0], bericht
    assert (tmp_path / "stapel.txt").read_text().splitlines()[1].startswith("3400|70010|119|19")
    assert len(list((tmp_path / "daten/10023/stapel").glob("EXTF_*.csv"))) == 1
    # Neustart: derselbe Beleg kommt nicht noch einmal
    neu = ablauf.Mandant(10023, date(2026, 12, 1), ablage.Ablage(10023, tmp_path / "daten"))
    neu.ordner_lesen(mandant.belege, ki)
    assert [x["stand"] for x in neu.liste] == ["gebucht"] and neu.buchen(neu.liste, EINST)[0].endswith("übersprungen")


@pytest.mark.parametrize("treiber,stand,text", [("falsch", "offen", "nichts gebucht"), ("absturz", "ungeklärt", "nachsehen"), ("", "Datei erstellt", "Datei für 11.2026")])
def test_import_geht_nicht(mandant, treiber, stand, text):
    mandant.ordner_lesen(mandant.belege, nachgemachte_ki({}))
    bericht = mandant.buchen(mandant.liste, EINST | {"treiber": treiber})
    assert mandant.liste[0]["stand"] == stand and text in "\n".join(bericht), bericht
    if treiber == "falsch":
        assert "Treiber falsch unbekannt" in "\n".join(bericht)


def test_protokoll_ohne_namen(tmp_path):
    try:
        try:
            raise FileNotFoundError(2, "fehlt", r"C:\Belege\Müller 2026.pdf")
        except OSError as e:
            raise ValueError("Mandant 10023 Rechnung „Müller“ HRESULT 0x80020006") from e
    except ValueError as e:
        protokoll.fehler("bei Beleg 1", e)
    text = protokoll.DATEI.read_text("utf-8-sig")
    assert "FEHLER bei Beleg 1: ValueError" in text and "ausgelöst durch FileNotFoundError" in text and "test_buchen.py:" in text and "0x80020006" in text
    assert not re.search("Müller|10023|Belege", text)


def test_unbekannter_mandant(mandant):
    with pytest.raises(addison.AddisonFehler, match="nicht gefunden"):
        addison.lesen(5, HEUTE)
    with pytest.raises(addison.AddisonFehler, match="kein Wirtschaftsjahr.*Vorhanden: 01.01.2026 bis 31.12.2026, 01.01.2025 bis 31.12.2025"):
        addison.lesen(10023, date(2020, 1, 1))
    text = protokoll.DATEI.read_text("utf-8-sig")
    assert "ADDISON: Angemeldet" in text and "Sachkonten lesen" in text and "Rückgabe 1" in text and not re.search("(?i)muster|10023", text)
    leer = mandant.belege.parent / "leer"
    leer.mkdir()
    assert "keine Belege" in mandant.ordner_lesen(leer, None)[0]


def test_unbekannter_suchweg(mandant, monkeypatch):
    """Am echten ADDISON fand SearchFibuWJ nichts (29.12.2026)."""
    monkeypatch.setenv("NACHBAU_SUCHE", "leer")
    assert addison.lesen(10023, HEUTE)["beginn"] == "2026-01-01"
    text = protokoll.DATEI.read_text("utf-8-sig")
    assert "SearchFibuWJ findet nichts" in text and "GetLastWJ findet 01.01.2026 bis 31.12.2026" in text
    assert protokoll.anonym("Für 12.2026 bei 10023") == "Für 12.2026 bei ‹Nummer›"


def test_bericht_ohne_namen(mandant, tmp_path):
    ziel = tmp_path / "t.txt"
    import subprocess
    r = subprocess.run([addison._powershell(), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(addison.SKRIPT), "-Aktion", "Test", "-Mandant", "10023",
                        "-Tag", "2026-12-01", "-Ziel", str(ziel), "-Nachbau", addison.NACHBAU], capture_output=True, encoding="utf-8", errors="replace")
    text = ziel.read_text("utf-8-sig")
    assert r.returncode == 0 and "FEHLER" not in text and "7 Stück, bebucht 6" in text, r.stdout + r.stderr
    assert all(f"{z} ... " in text for z in ("Beginn und Ende", "Sachkonten", "Kreditoren", "Debitoren")), text
    ohne_zeiten = re.sub(r"\[\d+ ms\]", "", text)  # sonst gilt „[119 ms]“ als Betrag
    assert not re.search(r"(?i)muster|müller|aral|10023|70010|119", ohne_zeiten)


def test_nur_buchen_schreibt():
    quelle = addison.SKRIPT.read_text("utf-8-sig")
    assert quelle.count("InvokeMember(") == 3 and re.search(r"\$script:Schreiben = 'StartImport'\r?\n", quelle)
    erlaubt = re.findall(r"'(\w+)'", quelle.split("$script:Lesen =")[1].split("$script:Schreiben")[0])
    assert not [b for b in erlaubt if re.match(r"(?i)set(?!FilterOn)|import|begin|lock|create(?!SteuerSlContainer)|append|delete|add|store|update", b)]
