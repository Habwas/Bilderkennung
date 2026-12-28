"""Die Edge-Erweiterung am nachgebauten Portal: python -m pytest testdaten/test_erweiterung.py"""

import json
import threading
import urllib.error
import urllib.request

import pytest

pytest.importorskip("playwright")
from playwright.sync_api import sync_playwright

from steuerakte import bericht, erweiterung, kategorien, portal
from testdaten.test_portal import server  # noqa: F401


def test_ablauf(server, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(bericht, "DATEI", tmp_path / "Fehlerbericht.txt")
    e, ergebnis = erweiterung.Erweiterung(), {}
    v = json.loads(e.datei.read_text("utf-8"))
    with pytest.raises(urllib.error.HTTPError):  # ohne Schlüssel kommt niemand hinein
        urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{v['port']}/hallo", b"{}"))

    def arbeiten():
        try:
            e.verbinden()
            e.lernen(sekunden=15)
            ergebnis["namen"] = e.namen()
            ergebnis["datei"] = e.herunterladen("IMG_1.pdf", tmp_path, 1).read_bytes()[:4]
            neu = e.umbenennen("IMG_1.pdf", "Spendenbescheinigung DRK 23.04.05")
            e.verschieben(neu, kategorien.NACH_SCHLUESSEL["spenden"], "")
            try:
                e.verschieben("Scan (3).pdf", kategorien.NACH_SCHLUESSEL["kind_betreuung"], "Unbekannt")
            except portal.PortalFehler as f:
                ergebnis["unbekannt"] = str(f)
            ergebnis["rest"] = e.namen()
        except Exception as f:
            ergebnis["fehler"] = repr(f)
        finally:
            ergebnis["ende"] = True

    with sync_playwright() as p:
        ordner = str(erweiterung.ORDNER)
        k = p.chromium.launch_persistent_context(str(tmp_path / "profil"), channel="msedge", headless=True, ignore_default_args=["--disable-extensions"],
                                                 args=[f"--disable-extensions-except={ordner}", f"--load-extension={ordner}"])
        dienst = k.service_workers[0] if k.service_workers else k.wait_for_event("serviceworker", timeout=10000)
        s = k.new_page()
        s.goto(f"{server}/zeile")
        s.locator("main .punkt").first.click()  # Menü ist schon offen, bevor die Erweiterung zuhört
        faden = threading.Thread(target=arbeiten, daemon=True)
        faden.start()
        dienst.evaluate("async u => { const t = (await chrome.tabs.query({})).find(t => (t.url || '').startsWith(u)); starten(t); }", server)
        for _ in range(110):
            if ergebnis.get("ende"):
                break
            if "namen" not in ergebnis and not s.evaluate("document.querySelector('.menu.auf') !== null"):
                s.locator("main .punkt").first.click()
            s.wait_for_timeout(500)
        log = s.evaluate("log")
        e.schliessen()
        k.close()
    assert "fehler" not in ergebnis, ergebnis
    assert ergebnis["namen"] == ["IMG_1.pdf", "Scan (3).pdf", "doppelt.pdf", "doppelt.pdf"] and ergebnis["datei"] == b"%PDF"
    assert "->Sonderausgaben/Spenden und Mitgliedsbeiträge" in log and "nicht eindeutig" in ergebnis["unbekannt"]
    assert {x for x in log if not x.startswith("->")} == {"Herunterladen", "Verschieben"}
    text = bericht.DATEI.read_text("utf-8", "replace")
    assert "Bereich nicht gefunden" in text and "role=dialog" in text.replace('"', "") and "Scan (3)" not in text
    assert ergebnis["rest"] == ["Scan (3).pdf", "doppelt.pdf", "doppelt.pdf"]
