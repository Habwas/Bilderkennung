"""Bietet beim Start eine neuere Programmfassung aus dem Projektordner an.

Gelesen werden dort nur die Programmdateien. Das Aktualisieren selbst macht
installation\\installieren.ps1, nachdem dieses Programm beendet ist.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

PROGRAMM = Path(__file__).resolve().parents[1]
INFO = "installation.json"  # liegt nur in der installierten Fassung, nicht im Projektordner
_JA = 6


DEV = "Dev"


def quelle(projekt: Path, zweig: str) -> Path:
    """Woher installiert wird: installation\\Official (eingecheckt) oder installation\\Dev (Zwischenstand zum
    Ausprobieren), nie der Arbeitsstand. Nur ohne diese Ordner (zweig leer) der Projektordner selbst."""
    return projekt / "installation" / zweig if zweig else projekt


def stand(projekt: Path) -> str:
    """Fingerabdruck aller Dateien in diesem Ordner, die zur Installation gehören."""
    paket = [Path(ordner) / n for ordner, _, namen in os.walk(projekt / "rechnungsassistent")
             if "__pycache__" not in Path(ordner).parts for n in namen]
    dateien = {p.relative_to(projekt).as_posix(): p for p in
               [*paket, projekt / "requirements.txt", projekt / "installation" / "installieren.ps1"]}
    summe, namen = hashlib.sha256(), sorted(dateien)
    with ThreadPoolExecutor(8) as faeden:  # von der NAS nacheinander dauert es bis zu 2 Sekunden
        einzeln = list(faeden.map(lambda n: hashlib.sha256(dateien[n].read_bytes()).hexdigest(), namen))
    for name, wert in zip(namen, einzeln):
        summe.update(f"{name}\0{wert}\n".encode("utf-8"))
    return summe.hexdigest()


def neue_fassung(programm: Path = PROGRAMM) -> Path | None:
    """Der Ordner, aus dem installiert wurde, wenn dort jetzt etwas anderes liegt. Ohne NAS: None."""
    try:
        info = json.loads((programm / INFO).read_text("utf-8"))
        ordner = quelle(Path(info["projekt"]), info["zweig"])
        return ordner if stand(ordner) != info["stand"] else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _fragen(dev: bool) -> bool:
    text = (("Es gibt einen neuen Zwischenstand (Dev) des Rechnungs-Assistenten." if dev else
             "Es gibt eine neue Version des Rechnungs-Assistenten.")
            + "\n\nJetzt aktualisieren? Das Programm startet danach von selbst.\n\nBei „Nein“ startet die bisherige "
              "Version. Wähle „Nein“, wenn du keine Änderung erwartest.")
    # Ja/Nein, Fragezeichen, im Vordergrund
    return ctypes.windll.user32.MessageBoxW(None, text, "Rechnungs-Assistent", 0x4 | 0x20 | 0x10000) == _JA


def anbieten(programm: Path = PROGRAMM) -> bool:
    """True, wenn jetzt aktualisiert wird. Dann muss sich das Programm sofort beenden."""
    if os.environ.get("RECHNUNGSASSISTENT_OHNE_UPDATE"):
        return False
    ordner = neue_fassung(programm)
    if not ordner or not _fragen(ordner.name == DEV):
        return False
    powershell = Path(os.environ["SYSTEMROOT"]) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    subprocess.Popen(
        [str(powershell), "-NoProfile", "-ExecutionPolicy", "Bypass",
         "-File", str(ordner / "installation" / "installieren.ps1"),
         "-Ziel", str(programm.parent), "-Neustart", str(os.getpid())],
        creationflags=subprocess.CREATE_NEW_CONSOLE)
    return True


if __name__ == "__main__":  # Aufruf durch installieren.ps1: Projektordner, Zieldatei, Official oder Dev
    ordner, zweig = Path(sys.argv[1]), sys.argv[3] if len(sys.argv) > 3 else ""
    Path(sys.argv[2]).write_text(
        json.dumps({"projekt": str(ordner), "zweig": zweig, "stand": stand(quelle(ordner, zweig))}, ensure_ascii=False), "utf-8")
