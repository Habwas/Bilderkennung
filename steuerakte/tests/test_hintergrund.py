"""Der Ablauf, während die ADDISON-Seite verdeckt ist: python -m pytest tests/test_hintergrund.py

Ohne Playwright, denn das lässt Seiten von sich aus immer als sichtbar gelten.
"""

import http.server
import json
import os
import shutil
import subprocess
import threading
from pathlib import Path

import pytest

pytest.importorskip("playwright")  # wird von test_portal gebraucht
from steuerakte import bericht, erweiterung, kategorien, portal
from tests.test_portal import Nachbau

EDGE = next((p for u in ("ProgramFiles(x86)", "ProgramFiles") if (p := Path(os.environ.get(u, "C:/")) / "Microsoft/Edge/Application/msedge.exe").is_file()), None)
# Menü und Fenster gehen erst mit dem nächsten Bild auf, wie bei vielen echten Seiten. Verdeckt kommt dieses Bild sonst nie.
BILD = b"<script>{const m = menu, d = dialog; menu = x => requestAnimationFrame(() => m(x)); dialog = x => requestAnimationFrame(() => d(x));}</script>" + """
<header style="position:absolute;top:0;right:0"><div class=mandant><b>10023</b> <span>Mustermann, Max und Erika</span></div><div class=ich>Petra Beispiel</div>
<h1>Digitale Steuerakte</h1></header>""".encode()
# Öffnet die Seite und legt einen anderen Tab davor; meldet, ob der vorn bleibt
VORBEREITEN = """
(async () => {
  const b = 'http://127.0.0.1:%d';
  await chrome.storage.local.set({seiten: ['http://127.0.0.1/*']});
  const s = await chrome.tabs.create({url: b + '/zeile'}), a = await chrome.tabs.create({url: 'about:blank', active: true});
  for (;;) { await pause(300); const w = (await chrome.tabs.get(a.id)).active; fetch(b + '/vorn-' + w); if (!w) break; }
})();
"""


@pytest.mark.skipif(not EDGE, reason="Edge fehlt")
@pytest.mark.parametrize("erlaubt", [True, False])
def test_verdeckt(tmp_path, monkeypatch, erlaubt):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "daten"))
    monkeypatch.setattr(bericht, "DATEI", tmp_path / "Fehlerbericht.txt")
    gemeldet = set()

    class Seite(Nachbau):
        def do_GET(self):
            if self.path.startswith("/vorn-"):
                gemeldet.add(self.path[6:])
            super().do_GET()
            if self.path == "/zeile":
                self.wfile.write(BILD)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Seite)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    ordner = tmp_path / "erweiterung"
    shutil.copytree(erweiterung.ORDNER, ordner, ignore=shutil.ignore_patterns("verbindung.json"))
    code = ordner / "hintergrund.js"
    text = code.read_text("utf-8") + VORBEREITEN % server.server_port
    if not erlaubt:  # z. B. von der IT gesperrt
        text = text.replace("await chrome.debugger.attach(", "throw 0; await chrome.debugger.attach(")
    code.write_text(text, "utf-8")
    monkeypatch.setattr(erweiterung, "ORDNER", ordner)
    portal.merken(punkte="main > div.karte > span.fuss > button.punkt")
    e = erweiterung.Erweiterung()
    ende = threading.Timer(50, lambda: setattr(e, "abbruch", lambda: True))
    ende.daemon = True
    ende.start()
    edge = subprocess.Popen([str(EDGE), f"--user-data-dir={tmp_path / 'profil'}", "--headless=new", "--no-first-run", "--no-default-browser-check",
                             "--disable-features=DisableLoadExtensionCommandLineSwitch", f"--disable-extensions-except={ordner}", f"--load-extension={ordner}", "about:blank"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        e.verbinden()
        e.lernen(sekunden=20, abbruch=lambda: e.abbruch())
        beide = e.mandanten_im_kopf()  # der Mandant und der angemeldete Mitarbeiter
        assert {(x["name"], x["ehegatte"]) for x in beide} == {("Max Mustermann", "Erika Mustermann"), ("Petra Beispiel", "")}
        portal.merken(kopf=next(x["merkmal"] for x in beide if x["ehegatte"]))
        assert [x["name"] for x in e.mandanten_im_kopf()] == ["Max Mustermann"]
        assert e.herunterladen("IMG_1.pdf", tmp_path, 1).read_bytes()[:4] == b"%PDF"
        e.bereitmachen()
        neu = e.umbenennen("IMG_1.pdf", "Spendenbescheinigung DRK")
        e.verschieben(neu, kategorien.NACH_SCHLUESSEL["spenden"], "")
        assert e.namen() == ["Scan (3).pdf", "doppelt.pdf", "doppelt.pdf"]
    finally:
        ende.cancel()
        e.schliessen()
        subprocess.run(["taskkill", "/PID", str(edge.pid), "/T", "/F"], capture_output=True)
        server.shutdown()
    # Der andere Tab blieb die ganze Zeit vorn, nur ohne die Erlaubnis muss die Seite nach vorn
    assert gemeldet == {"true"} if erlaubt else "false" in gemeldet
