"""Schnelle Tests ohne Ollama und Tesseract: python -m pytest test_watcher.py"""

import json
from datetime import date
from pathlib import Path

import pytest
from PIL import Image

import watcher as w

GUT = dict(rechnungsnummer="R-17", rechnungsdatum="05.04.2025", lieferant_name="Muster GmbH", waehrung="EUR", bruttobetrag="1.190,00",
           nettobetrag="1.000,00", ust_betrag="190,00", ust_satz="19", auffaelligkeiten=[], verdacht_differenzenkonto=False,
           rueckfrage_mandant=None, unsicherheiten=[])
TEXT = "Muster GmbH Rechnung R-17 vom 05.04.2025 netto 1.000,00 USt 19 % 190,00 brutto 1.190,00 EUR"


class KiAttrappe:
    fehlt = False

    def __init__(self, **anders):
        self.antwort = {**GUT, **anders}

    def fassung(self):
        if self.fehlt:
            raise w.DienstFehlt("Ollama fehlt.")
        return "attrappe"

    def auslesen(self, text):
        return w.KiAntwort(**self.antwort)


class OcrAttrappe:
    def lesen(self, bild):
        return TEXT


def pruefen(text=TEXT, **anders):
    return w.pruefen(w.KiAntwort(**{**GUT, **anders}), w.Gelesen(text, "PDF-Text", []), "A", "x.pdf", date(2026, 1, 1))


def test_gute_rechnung():
    b = pruefen()
    assert (b.auffaelligkeiten, b.unsicherheiten, b.verdacht_differenzenkonto, b.rueckfrage_mandant) == ([], [], False, None)
    assert b.model_dump(mode="json")["bruttobetrag"] == 1190.0


def test_differenz_und_erfundenes():
    b = pruefen(bruttobetrag="1.200,00")
    assert b.verdacht_differenzenkonto and "Differenz 10,00" in b.auffaelligkeiten[0]
    assert any("1.200,00 steht so nicht" in u for u in b.unsicherheiten)


def test_fremdwaehrung_und_fehlendes():
    b = pruefen(waehrung="$", rechnungsnummer=None)
    assert b.ist_fremdwaehrung and b.waehrung == "USD" and "Rechnungsnummer" in b.rueckfrage_mandant


def anlegen(tmp_path, ki=None):
    (tmp_path / "belege_eingang" / "4711" / "2025").mkdir(parents=True)
    p = w.Pipeline(w.einstellungen(tmp_path), ki or KiAttrappe(), OcrAttrappe())
    return p, tmp_path / "belege_eingang" / "4711" / "2025"


def runde(p):
    p.bereite()
    return p.runde()


def test_ablauf_original_bleibt(tmp_path):
    p, ein = anlegen(tmp_path)
    Image.new("RGB", (50, 50), "white").save(ein / "Bon [1].jpg")
    vorher = {d: (d.read_bytes(), d.stat().st_mtime_ns) for d in ein.iterdir()}
    assert runde(p) == 0
    assert {d: (d.read_bytes(), d.stat().st_mtime_ns) for d in ein.iterdir()} == vorher
    ort = Path("4711") / "2025"
    assert len(list((tmp_path / "geprueft" / ort).iterdir())) == 1 and not list((tmp_path / "in_arbeit" / ort).iterdir())
    daten = json.loads(next((tmp_path / "berichte" / ort).glob("*.json")).read_text("utf-8"))
    assert daten["mandant_ordner"] == "4711/2025" and daten["meta"]["modell"] == "attrappe" and len(list((tmp_path / "berichte" / ort).glob("*.md"))) == 1
    # Gleicher Inhalt unter anderem Namen: übersprungen
    (ein / "kopie.jpg").write_bytes((ein / "Bon [1].jpg").read_bytes())
    runde(p)
    assert len(list((tmp_path / "berichte" / ort).glob("*.json"))) == 1
    # Anderes Bild, gleiche Rechnungsnummer: gemeldet
    Image.new("RGB", (60, 60), "white").save(ein / "zweiter.jpg")
    runde(p)
    assert any("Doppelerfassung" in d.read_text("utf-8") for d in (tmp_path / "berichte" / ort).glob("*.json"))


def test_kaputte_datei_und_ollama_weg(tmp_path):
    p, ein = anlegen(tmp_path)
    (ein / "kaputt.pdf").write_bytes(b"kein pdf")
    p.ollama.fehlt = True
    assert runde(p) == 1 and not (tmp_path / "fehler").exists()
    p.ollama.fehlt = False
    assert runde(p) == 0
    assert len(list((tmp_path / "fehler" / "4711" / "2025").iterdir())) == 1 and (ein / "kaputt.pdf").exists()


def test_ohne_ocr_geht_der_rest_weiter(tmp_path, monkeypatch):
    p, ein = anlegen(tmp_path)
    Image.new("RGB", (50, 50), "white").save(ein / "a_scan.jpg")
    (ein / "b_kaputt.pdf").write_bytes(b"kein pdf")

    def fehlt(bild):
        raise w.OcrFehlt("Tesseract fehlt.")

    monkeypatch.setattr(p.ocr, "lesen", fehlt)
    assert runde(p) == 1
    assert len(list((tmp_path / "fehler" / "4711" / "2025").iterdir())) == 1  # b kam trotzdem dran
    assert not list((tmp_path / "in_arbeit" / "4711" / "2025").iterdir())
    monkeypatch.undo()
    assert runde(p) == 0 and len(list((tmp_path / "geprueft" / "4711" / "2025").iterdir())) == 1


@pytest.mark.parametrize("zeile", ["OLLAMA_URL=http://example.org:11434", "OLLAMA_URL=http://localhost@example.org", "OLLAMA_MODEL=x:cloud",
                                   "WATCH_DIR=./berichte/a", "WATCH_DIR=.", "POLL_INTERVAL_SECONDS=x"])
def test_gefaehrliche_einstellungen(tmp_path, zeile):
    (tmp_path / "config.env").write_text(zeile, "utf-8")
    with pytest.raises(w.EinstellungFehler):
        w.einstellungen(tmp_path)


def test_kopien_sind_aktuell():
    original = Path(__file__).parent.parent / "rechnungsassistent"
    if not original.is_dir():
        pytest.skip("nur im Entwicklungsordner")
    for n in ("pruefung.py", "erechnung.py"):
        assert (original / n).read_text("utf-8") == (Path(__file__).parent / "rechnungsassistent" / n).read_text("utf-8")
