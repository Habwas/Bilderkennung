"""Verschlüsseltes Speichern und Eintragen der Anmeldung: python -m pytest tests/test_anmeldung.py"""

import http.server
import threading
from pathlib import Path

import pytest

from steuerakte import anmeldung

FORM = b"<form method=post action=/fertig><input name=username><input type=password name=pw><button type=button>Abbrechen</button><button>Anmelden</button></form>"


def test_verschluesselt(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    z = anmeldung.Zugang("kanzlei", "Geheim-ä1", ["portal.example"])
    anmeldung.speichern(z)
    assert anmeldung.laden() == z and "Geheim" not in repr(z)
    roh = anmeldung.datei().read_bytes()
    assert b"Geheim" not in roh and b"kanzlei" not in roh
    anmeldung.datei().write_bytes(roh[:-3] + b"xxx")
    assert anmeldung.laden() is None
    anmeldung.loeschen()
    assert anmeldung.laden() is None


def test_eintragen(tmp_path, monkeypatch):
    pytest.importorskip("playwright")
    from steuerakte import portal

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    empfangen = []

    class Server(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header("content-type", "text/html")
            self.end_headers()
            self.wfile.write(FORM)

        def do_POST(self):
            empfangen.append(self.rfile.read(int(self.headers["content-length"])).decode())
            self.do_GET()  # wie nach einem falschen Passwort: das Formular kommt noch einmal

    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Server)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    p = portal.Portal(f"http://127.0.0.1:{s.server_port}/", sichtbar=False)
    try:
        assert not p.anmelden(anmeldung.Zugang("a", "b", ["portal.example"]), lambda seite: False, 5) and not empfangen
        assert p.anmelden(anmeldung.Zugang("a", "b", ["127.0.0.1"]), lambda seite: False, 5)
        p.pause(1)
        assert empfangen == ["username=a&pw=b"]
    finally:
        p.schliessen()
        s.shutdown()


def test_tresor_ist_aktuell():
    """tresor.py ist eine Kopie, damit sich der Ordner „steuerakte“ allein weitergeben lässt."""
    projekt = Path(__file__).resolve().parents[2]
    original = projekt / "dokument_auslesen" / "rechnungsassistent" / "tresor.py"
    if not original.is_file():
        pytest.skip("nur im Entwicklungsordner")
    assert original.read_text("utf-8") == (projekt / "steuerakte" / "steuerakte" / "tresor.py").read_text("utf-8")
