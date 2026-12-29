"""Verbindung zu einem nachgebauten ADDISON: python -m pytest tests   (im Ordner anbindung, nur Windows)"""

import json
import os
import re
import subprocess
from pathlib import Path

import pytest

HIER = Path(__file__).resolve().parent
PS = Path(os.environ["SystemRoot"]) / "SysWOW64/WindowsPowerShell/v1.0/powershell.exe"


def lauf(*mehr, nachbau=True):
    wahl = ["-Nachbau", f"{HIER / 'nachbau.wsc'}#Manager"] if nachbau else []
    return subprocess.run([str(PS), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(HIER.parent / "addison.ps1"), *mehr, *wahl],
                          capture_output=True, encoding="utf-8", errors="replace", timeout=60)


def test_json():
    r = lauf("-Mandant", "10023")
    assert r.returncode == 0, r.stderr
    d = json.loads(r.stdout)
    assert d["name"] == "Mustermann, Max" and d["ehegatte"][:2] == ["Mustermann", "Jürgen-Erika"] and d["firma"] == []
    assert d["kinder"] == ["Paul Mustermann", "Lena Mustermann"]
    assert [(k["bank"], k["ende"]) for k in d["konten"]] == [("Sparkasse Zwickau", "7890"), ("DKB", "7766")]


def test_bericht_ohne_namen(tmp_path):
    ziel = tmp_path / "t.txt"
    r = lauf("-Mandant", "10023", "-Test", "-Ziel", str(ziel))
    text = ziel.read_text("utf-8-sig")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "FEHLER" not in text and "FERTIG: Verbindung steht" in text
    assert not re.search(r"(?i)muster|max|jürgen|erika|paul|lena|zwickau|dkb|10023|7890|7766", text)
    assert 'm_Name ... OK  "W1, W2"' in text and 'ehegatte m_Name1 ... OK  "W1"' in text  # gleicher Name, gleiche Nummer


def test_unbekannter_mandant(tmp_path):
    assert lauf("-Mandant", "5").returncode == 1
    ziel = tmp_path / "t.txt"
    assert lauf("-Mandant", "77777", "-Test", "-Ziel", str(ziel)).returncode == 1
    text = ziel.read_text("utf-8-sig")
    assert "FEHLER" in text and "Close ... OK" in text and "kanzleisrv" not in text and "77777" not in text


def test_ohne_addison(tmp_path):
    ziel = tmp_path / "t.txt"
    r = lauf("-Mandant", "5", "-Test", "-Ziel", str(ziel), nachbau=False)
    assert r.returncode == 1 and "Connect ... FEHLER" in ziel.read_text("utf-8-sig")


def rconnect_bauen(tmp_path):
    (tmp_path / "zmis/assemblies").mkdir(parents=True)
    csc = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework/v4.0.30319/csc.exe"
    subprocess.run([str(csc), "/nologo", "/target:library", f"/out:{tmp_path / 'zmis/assemblies/rconnect.definitions.dll'}", str(HIER / "rconnect.cs")],
                   check=True, capture_output=True)


@pytest.mark.parametrize("weg", ["direkt", "bestehend"])
def test_rconnect(tmp_path, monkeypatch, weg):
    if weg == "bestehend":
        monkeypatch.setenv("NUR_BESTEHEND", "1")
    rconnect_bauen(tmp_path)
    ziel = tmp_path / "t.txt"
    r = lauf("-Mandant", "10023", "-Voll", "-Zmis", str(tmp_path / "zmis"), "-Ziel", str(ziel))
    text = ziel.read_text("utf-8-sig")
    assert r.returncode == 0 and text.count("FEHLER") == (weg == "bestehend"), r.stdout + r.stderr
    assert ("Exception: innen" in text) == (weg == "bestehend") and "Close ... OK" in text
    assert "Kinder gesamt: 2" in text and "Mandant Konten gesamt: 2" in text and "Ehegatte Konten gesamt: 1" in text
    assert "Kontoinhaber ... OK  Beide" in text
    assert not re.search(r"(?i)muster|paul|lena|zwickau|dkb|10023|DE\d", text)


@pytest.mark.parametrize("kaputt", [False, True])
def test_eingaenge(tmp_path, monkeypatch, kaputt):
    rconnect_bauen(tmp_path)
    if kaputt:
        monkeypatch.setenv("KAPUTT", "1")
    ziel, liste = tmp_path / "t.txt", tmp_path / "l.txt"
    r = lauf("-Eingaenge", "-Zmis", str(tmp_path / "zmis"), "-Ziel", str(ziel), "-Liste", str(liste))
    bericht, nummern = ziel.read_text("utf-8-sig"), liste.read_text("utf-8-sig")
    assert r.returncode == kaputt, r.stdout + r.stderr
    assert ("ACHTUNG" in nummern) == kaputt == ("FEHLER" in bericht)
    if not kaputt:
        assert "offenen Eingängen: 2\n10023, 10044\n" in nummern and "--- Documents (2) ---\n10023: 2, neuester vom 28.12.2026" in nummern
        assert "offen: 3, schon bearbeitet: 1" in bericht and 'Art "Documents": 2' in bericht
    assert not re.search(r"(?i)muster|erika|100(23|44|50)", bericht)


def test_nur_lesebefehle():
    quelle = (HIER.parent / "addison.ps1").read_text("utf-8-sig")
    assert re.findall(r"(\S+)\.SetValue", quelle) == ["$t.GetProperty('CurrentConnectionType')"] and "DisabledAuthentication" not in quelle
    assert not re.search(r"\.(Update|Save|SendFile|ExtractToFileSystem|CreateEntry)\(|'Datei'", quelle)
    assert "SetProperty" not in quelle and quelle.count("InvokeMember") == 1
    erlaubt = re.findall(r"'(\w+)'", quelle.split("$script:Erlaubt =")[1].split("function")[0])
    assert not [b for b in erlaubt if re.match(r"(?i)set|import|begin|end|lock|create|append|delete|execute|start|add", b)]
