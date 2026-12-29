"""Die Edge-Erweiterung am nachgebauten Portal: python -m pytest tests/test_erweiterung.py"""

import json
import shutil
import threading
from pathlib import Path
import urllib.request

import pytest

pytest.importorskip("playwright")
from playwright.sync_api import sync_playwright

from steuerakte import bericht, erweiterung, kategorien, portal
from tests.test_portal import ECHT, ZIELE, server  # noqa: F401


# Macht den Nachbau schwieriger: Belege und Menü gekapselt, Symbol als Text im Menü, Menü öffnet schon beim Drücken
SCHWER = '''() => {
  const m = document.getElementById('liste'), wirt = document.createElement('app-liste'); m.replaceWith(wirt);
  wirt.attachShadow({mode: 'open'}).append(m);
  const mw = document.createElement('app-menue'), menu_ = document.getElementById('menu'); menu_.replaceWith(mw);
  mw.attachShadow({mode: 'open'}).innerHTML = '<style>.menu{display:none}.auf{display:block}</style>'; mw.shadowRoot.append(menu_); menu_.removeAttribute('role');
  // Die Bereiche stehen auch auf der Seite selbst, und das Fenster ist nicht als Dialog gekennzeichnet
  document.getElementById('dlg').removeAttribute('role');
  const seite = document.createElement('aside'); document.body.append(seite);
  for (const z of ZIELE) { const d = document.createElement('div'); d.textContent = z.join(': '); seite.append(d); }
  const klick = HTMLAnchorElement.prototype.click;
  HTMLAnchorElement.prototype.click = function () { fetch(this.href).then(r => r.blob()).then(b => { this.href = URL.createObjectURL(b); klick.call(this); URL.revokeObjectURL(this.href); }); };
  const f = document.createElement('iframe'); f.src = 'https://fremd.invalid/'; f.width = 400; f.height = 300; document.body.append(f);
  const alt = document.getElementById.bind(document); document.getElementById = i => i === 'liste' ? m : i === 'menu' ? menu_ : alt(i);
  new MutationObserver(() => menu_.querySelectorAll('[role]').forEach(b => { b.removeAttribute('role'); b.innerHTML = '<i>icon_x</i> ' + b.textContent; })).observe(menu_, {childList: true});
  m.addEventListener('pointerdown', e => { const b = e.target.closest('.punkt'); if (b) b.onclick(); }, true);
}'''


@pytest.mark.parametrize("art", ["einfach", "schwer"])
def test_ablauf(server, tmp_path, monkeypatch, art):  # noqa: F811
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(bericht, "DATEI", tmp_path / "Fehlerbericht.txt")
    e, ergebnis = erweiterung.Erweiterung(), {}
    v = json.loads(e.datei.read_text("utf-8"))
    with pytest.raises(OSError):  # ohne Schlüssel kommt niemand hinein
        urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{v['port']}/hallo", b"{}"))

    def arbeiten():
        try:
            e.verbinden(lambda text: ergebnis.update(nochmal=True))
            e.lernen(sekunden=15)
            ergebnis["namen"] = e.namen()
            ergebnis["auswahl"] = e.auswahl(ergebnis["namen"])
            ergebnis["datei"] = e.herunterladen("IMG_1.pdf", tmp_path, 1).read_bytes()[:4]
            ergebnis["rest_downloads"] = list(e.geladen)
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
        einstellungen, laden = tmp_path / "profil" / "Default" / "Preferences", tmp_path / "laden"
        einstellungen.parent.mkdir(parents=True)
        einstellungen.write_text(json.dumps({"download": {"default_directory": str(laden), "prompt_for_download": False}}), "utf-8")
        k = p.chromium.launch_persistent_context(str(tmp_path / "profil"), channel="msedge", headless=True, ignore_default_args=["--disable-extensions"],
                                                 args=[f"--disable-extensions-except={ordner}", f"--load-extension={ordner}"])
        dienst = k.service_workers[0] if k.service_workers else k.wait_for_event("serviceworker", timeout=10000)
        s = k.new_page()
        # Playwright leitet Downloads sonst um und vergibt selbst die Namen
        k.new_cdp_session(s).send("Browser.setDownloadBehavior", {"behavior": "default"})
        dienst.evaluate("() => { self.namen = []; chrome.downloads.onChanged.addListener(d => d.filename && namen.push(d.filename.current)); }")
        s.goto(f"{server}/zeile")
        if art == "schwer":
            s.evaluate(SCHWER)
        s.locator("main .punkt").first.click()  # Menü ist schon offen, bevor die Erweiterung zuhört
        faden = threading.Thread(target=arbeiten, daemon=True)
        faden.start()
        start = "async u => { const t = (await chrome.tabs.query({})).find(t => (t.url || '').startsWith(u)); starten(t); }"
        dienst.evaluate(start, server)
        for _ in range(110):
            if ergebnis.get("ende"):
                break
            if ergebnis.pop("nochmal", False):  # eingebettete fremde Seite: Der Mensch klickt noch einmal auf das Symbol
                ergebnis["gefragt"] = True
                dienst.evaluate(start, server)
            if "namen" not in ergebnis and not s.evaluate("document.getElementById('menu').classList.contains('auf')"):
                s.locator("main .punkt").first.click()
            s.wait_for_timeout(500)
        log = s.evaluate("log")
        geladen = [Path(n) for n in dienst.evaluate("namen")]
        e.schliessen()
        k.close()
    assert "fehler" not in ergebnis, ergebnis
    assert ergebnis.get("gefragt", False) == (art == "schwer")
    assert ergebnis["namen"] == ["IMG_1.pdf", "Scan (3).pdf", "doppelt.pdf", "doppelt.pdf"] and ergebnis["datei"] == b"%PDF"
    assert "->Sonderausgaben/Spenden und Mitgliedsbeiträge" in log and "Gehört zu" in ergebnis["unbekannt"]
    assert {x for x in log if not x.startswith("->")} == {"Herunterladen", "Verschieben"}
    # Es ist nie eine Datei entstanden, also hat Edge auch nichts für Adobe
    assert not geladen and not list((tmp_path / "laden").glob("*")) and ergebnis["rest_downloads"] == []
    assert ergebnis["auswahl"] == {"kind": ["Lena", "Paul"], "konto": ["ING 1", "DKB"], "objekt": ["Weg 7"]}
    text = bericht.DATEI.read_text("utf-8", "replace")
    assert "Bereich nicht gefunden" in text and 'id="dlg"' in text and "Scan (3)" not in text
    assert ergebnis["rest"] == ["Scan (3).pdf", "doppelt.pdf", "doppelt.pdf"]


def test_echte_liste(monkeypatch):
    """Zugeklappte Liste wie in ADDISON: genau die richtige Überschrift wird geöffnet, und nur sie."""
    monkeypatch.setattr(erweiterung.time, "sleep", lambda s: None)
    e = erweiterung.Erweiterung.__new__(erweiterung.Erweiterung)
    e._bis = lambda frage, sekunden=0: frage()
    e._menue = lambda name, punkt: offen.clear()
    offen: list[str] = []
    unter = {"Sonderausgaben": ["Spenden und Mitgliedsbeiträge", "Sonstiges"], "Vermietung und Verpachtung": ["Musterstr. 5", "Weg 7"], "Weg 7": ["Einnahmen", "Werbungskosten"],
             **{z: ["Kapitalerträge", "Sonstiges"] for z in ECHT if z.startswith("Kapital")}, **{z: ["Kinderbetreuung", "Sonstiges"] for z in ECHT if z.startswith("Kinder")},
             **{z: ["Einnahmen", "Werbungskosten"] for z in ECHT if z.startswith("Anlage N")}}

    def zeilen(liste=ECHT) -> list[str]:
        return [x for z in liste for x in [z, *(zeilen(unter[z]) if z in offen else [])]]

    def ruf(name, *werte, rahmen=None):
        if name == "texte":
            return [{"rahmen": 0, "wert": [{"nr": i, "text": z, "neu": True, "schwebt": True} for i, z in enumerate(zeilen())]}]
        if name == "waehlen":
            offen.append(zeilen()[werte[0]])
        return [{"rahmen": 0, "wert": True}]

    e.ruf = ruf
    fund = e.auswahl(["a.pdf"])
    assert fund["kind"] == ["Lena", "Paul"] and fund["objekt"] == ["Musterstr. 5", "Weg 7"] and fund["konto"][:2] == ["ING DiBa AG, 1234567", "ING DiBa"]
    for schluessel, wer, weg in (("kapital_ertraege", "ING DiBa AG, 1234567", ["Kapitalvermögen - ING DiBa AG, 1234567"]), ("kind_betreuung", "Paul", ["Kinder - Paul"]),
                                 ("arbeit_einnahmen", "", ["Anlage N Stpfl"]), ("arbeit_einnahmen", "ehegatte", ["Anlage N Ehegatte / Lebenspartner(in)"]),
                                 ("miete_werbungskosten", "Weg 7", ["Vermietung und Verpachtung", "Weg 7"])):
        offen.clear()
        assert e._ziel(kategorien.NACH_SCHLUESSEL[schluessel], wer) and offen == weg, schluessel


def test_auswahl_zweiter_versuch():
    e = erweiterung.Erweiterung.__new__(erweiterung.Erweiterung)
    gefragt = []

    def bei(name):
        gefragt.append(name)
        if len(gefragt) == 1:
            raise erweiterung.PortalFehler("Das Menü ließ sich nicht öffnen.")
        return {"konto": ["ING"]}

    e._auswahl_bei = bei
    assert e.auswahl(["a", "a", "b", "c"]) == {"konto": ["ING"]} and gefragt == ["b", "c"]


def test_zugeklappt(monkeypatch):
    """Bereiche und Namen zeigen ihren Inhalt erst nach einem Klick."""
    monkeypatch.setattr(erweiterung.time, "sleep", lambda s: None)
    monkeypatch.setattr(erweiterung.bericht, "schreiben", lambda *a, **k: None)
    e = erweiterung.Erweiterung.__new__(erweiterung.Erweiterung)
    e._bis = lambda frage, sekunden=0: frage()
    e._menue = lambda name, punkt: offen.clear()
    offen: set[tuple] = set()

    def zeilen() -> list[tuple]:
        aus: list[tuple] = []
        for z in ZIELE:
            for i in range(1, len(z) + 1):
                if z[:i] not in aus and (i == 1 or z[: i - 1] in offen):
                    aus.append(z[:i])
        return aus

    def ruf(name, *werte, rahmen=None):
        if name == "texte":
            return [{"rahmen": 0, "wert": [{"nr": 0, "text": "Kinder", "neu": False, "schwebt": False},
                                           *({"nr": i, "text": z[-1], "neu": True, "schwebt": False} for i, z in enumerate(zeilen(), 1))]}]
        if name == "waehlen":
            offen.add(zeilen()[werte[0] - 1])
        return [{"rahmen": 0, "wert": True}]

    e.ruf = ruf
    assert e.auswahl(["a.pdf"]) == {"kind": ["Lena", "Paul"], "konto": ["ING 1", "DKB"], "objekt": ["Weg 7"]}
    offen.clear()
    for schluessel, wer in (("kind_betreuung", "Paul"), ("spenden", ""), ("arbeit_werbungskosten", "ehegatte")):
        offen.clear()
        k = kategorien.NACH_SCHLUESSEL[schluessel]
        _, ziel = e._ziel(k, wer)
        assert zeilen()[ziel["nr"] - 1] == kategorien.pfad(k, wer)


def test_nur_start(server, tmp_path, monkeypatch):  # noqa: F811
    """Ohne Klick auf das Symbol, und eine ältere Fassung der Erweiterung lädt sich vorher selbst neu."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(bericht, "DATEI", tmp_path / "Fehlerbericht.txt")
    ordner = tmp_path / "erweiterung"
    shutil.copytree(erweiterung.ORDNER, ordner, ignore=shutil.ignore_patterns("verbindung.json"))
    monkeypatch.setattr(erweiterung, "ORDNER", ordner)
    manifest = (ordner / "manifest.json").read_text("utf-8")
    alt = json.loads(manifest)
    (ordner / "manifest.json").write_text(json.dumps({**alt, "version": "1.9"}), "utf-8")
    portal.merken(punkte="main > div.karte > span.fuss > button.punkt")
    with sync_playwright() as p:
        k = p.chromium.launch_persistent_context(str(tmp_path / "profil"), channel="msedge", headless=True, ignore_default_args=["--disable-extensions"],
                                                 args=[f"--disable-extensions-except={ordner}", f"--load-extension={ordner}"])
        dienst = k.service_workers[0] if k.service_workers else k.wait_for_event("serviceworker", timeout=10000)
        dienst.evaluate("chrome.storage.local.set({seiten: ['http://127.0.0.1/*']})")  # so, als wäre das Symbol früher schon angeklickt worden
        s = k.new_page()
        s.goto("about:blank")
        (ordner / "manifest.json").write_text(manifest, "utf-8")
        e, ergebnis = erweiterung.Erweiterung(), {}

        def arbeiten():
            try:
                e.verbinden()
                ergebnis["version"] = e.gruss["version"]
                if not e.namen():
                    e.lernen(sekunden=20)
                ergebnis["namen"] = e.namen()
            except Exception as f:
                ergebnis["fehler"] = repr(f)
            ergebnis["ende"] = True

        threading.Thread(target=arbeiten, daemon=True).start()
        s.goto(f"{server}/zeile")
        for i in range(70):
            if ergebnis.get("ende"):
                break
            s.wait_for_timeout(500)
        e.schliessen()
        k.close()
    assert ergebnis == {"version": alt["version"], "namen": ["IMG_1.pdf", "Scan (3).pdf", "doppelt.pdf", "doppelt.pdf"], "ende": True}
    assert not e.datei.exists()
